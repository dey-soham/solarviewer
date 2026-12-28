"""
Masks and interference in the dynamic spectrum viewer: masks drawn, extended and
kept with the file, the Keep boxes, and what is found by itself (rfi_flagging.py).
"""

import contextlib
import logging
import os
import json
import numpy as np
from PyQt5 import sip
from PyQt5.QtCore import QSettings, Qt
from PyQt5.QtWidgets import QFileDialog

from ..ui.activity import track_thread
from ..ui.messages import fault, not_saved, toast
from ..ui.saving import save_folder
from .rfi_flagging import FILL_METHODS, channels_alone, of_a_front, why_no_edges
from .spectra_common import _RemoteRead, file_stem, listed, set_tip, set_usable, write_replacing
from .spectra_interference import RFI_DEFAULTS, InterferenceCard
from .spectra_side import WHAT_IT_REMOVES

logger = logging.getLogger(__name__)



def _first_upper(text):
    return text[:1].upper() + text[1:]


def _counted(count, thing):
    """"1 channel", "1,200 channels"."""
    return f"{count:,} {thing}{'s' * (count != 1)}"


class SpectraMasksMixin:
    """Masks, Keep boxes and the interference that is found by itself.

    Mixed into :class:`MainWindow`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_NOISE_NAMES``, ``_ask_save_path``, ``_binned``, ``_channel_count``,
    ``_cleaning``, ``_could_not``, ``_current_page``, ``_do``, ``_file_ranges``,
    ``_fill_cache``, ``_fill_job``, ``_folder``, ``_full_freq_axis``,
    ``_full_time_axis``, ``_global_masked_freq_indices``, ``_image``,
    ``_image_index``, ``_images``, ``_keeps``, ``_mask_version``, ``_masks``,
    ``_offer_undo``, ``_only_preview``, ``_page_bounds``, ``_part``,
    ``_previewing``, ``_redisplay``, ``_remote``, ``_rfi_cache``,
    ``_rfi_enabled``, ``_rfi_front``, ``_rfi_job``, ``_rfi_options``,
    ``_rfi_page_flags``, ``_rfi_refused``, ``_rfi_share``, ``_rfi_timer``,
    ``_sample_dt``, ``_selected_region``, ``_show_steps``, ``_shown_raw``,
    ``_spectrum_index``, ``_time_dim``, ``_update_status_summary``, ``canvas``,
    ``cleanSwitch``, ``current_filename``, ``edgesBtn``, ``extendMaskBtn``,
    ``extendSelectedAct``, ``keepBtn``, ``logger``, ``maskSummary``,
    ``rfiNote``, ``rfiSettingsBtn``, ``rfiSlider``, ``roiButton``
    """

    MOST_FLAGGED = 0.5  # a page's share flagged above which the message says how to flag less

    def _masks_file(self):
        """Where the open file's masks are kept between sessions (by the
        file: path, size and time; on a server, its host too)."""
        import hashlib

        if self._remote is not None:
            key = os.path.basename(self._remote._dir)
        else:
            try:
                st = os.stat(self.current_filename)
            except OSError:
                return None
            key = hashlib.sha1(
                f"{os.path.realpath(self.current_filename)}\0{st.st_size}\0{st.st_mtime}".encode()
            ).hexdigest()
        folder = os.path.join(os.path.expanduser("~"), ".cache", "solarviewer", "dynspec_masks")
        return os.path.join(folder, f"{key}.json")

    def _autosave_masks(self):
        """Keep the masks for when the file is opened again."""
        path = self._masks_file()
        if path is None:
            return
        try:
            if not self._masks and not self._global_masked_freq_indices and not self._keeps:
                if os.path.exists(path):
                    os.remove(path)
                return
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path + ".part", "w") as f:
                json.dump(
                    {
                        "masks": [list(map(int, m)) for m in self._masks],
                        "channels": sorted(int(c) for c in self._global_masked_freq_indices),
                        "keeps": [list(map(int, k)) for k in self._keeps],
                    },
                    f,
                )
            os.replace(path + ".part", path)
        except OSError as e:
            logger.warning(f"Masks not kept: {e}")

    def _restore_masks(self):
        """The masks kept from the last time this file was open; what to
        say of them ("" without any)."""
        path = self._masks_file()
        if path is None or not os.path.exists(path):
            return ""
        try:
            with open(path) as f:
                saved = json.load(f)
        except (OSError, ValueError):
            return ""
        nt = len(self._full_time_axis)
        nf = self._image().shape[1 - self._time_dim]
        masks = [
            tuple(m) for m in saved.get("masks", [])
            if len(m) == 4 and 0 <= m[0] < m[1] <= nt and 0 <= m[2] < m[3] <= nf
        ]
        channels = {c for c in saved.get("channels", []) if 0 <= c < nf}
        keeps = [
            tuple(k) for k in saved.get("keeps", [])
            if len(k) == 4 and 0 <= k[0] < k[1] <= nt and 0 <= k[2] < k[3] <= nf
        ]
        if not masks and not channels and not keeps:
            return ""
        self._keeps = keeps
        self._masks = masks
        self._global_masked_freq_indices = channels
        self._mask_version += 1
        self._update_mask_summary()
        return f"with what was masked the last time ({listed(self._mask_words())})"

    def _region_saved(self, region):
        """A region of the file as times and frequencies, for a masks file."""
        times, freqs = self._full_time_axis, self._full_freq_axis
        t0, t1, f0, f1 = region
        saved = {"from_mjd": times[t0] / 86400.0, "to_mjd": times[t1 - 1] / 86400.0}
        if freqs is not None:
            band = freqs[f0:f1]
            saved.update(from_mhz=float(np.min(band)), to_mhz=float(np.max(band)))
        else:
            saved.update(from_channel=int(f0), to_channel=int(f1 - 1))
        return saved

    def _region_here(self, saved):
        """The part of the open file a region of a masks file falls on
        (None: none of it)."""
        times, freqs = self._full_time_axis, self._full_freq_axis
        nf = self._channel_count()
        slack = min(1e-3, 0.1 * self._sample_dt())  # (seconds: their days are rounded)
        t0 = int(np.searchsorted(times, saved["from_mjd"] * 86400.0 - slack, "left"))
        t1 = int(np.searchsorted(times, saved["to_mjd"] * 86400.0 + slack, "right"))
        if "from_mhz" in saved:
            if freqs is None:
                return None  # (the channels are only numbered: those at its frequencies are not known)
            inside = np.flatnonzero((freqs >= saved["from_mhz"] - 1e-6) & (freqs <= saved["to_mhz"] + 1e-6))
            f0, f1 = (int(inside[0]), int(inside[-1]) + 1) if len(inside) else (0, 0)
        else:
            f0, f1 = saved.get("from_channel", 0), saved.get("to_channel", nf - 1) + 1
        return (t0, t1, f0, f1) if t0 < t1 and 0 <= f0 < f1 <= nf else None

    def saveMasks(self):
        """Save the masks and Keep boxes as times and frequencies (for this
        file or others)."""
        if not self._masks and not self._global_masked_freq_indices and not self._keeps:
            return
        fileName = self._ask_save_path(
            self, "Save masks", "_masks.json", "Masks (*.json)", stem=file_stem(self.current_filename)
        )
        if not fileName:
            return
        freqs = self._full_freq_axis
        channels = sorted(self._global_masked_freq_indices)
        saved = {
            "source": self.current_filename,
            "regions": [self._region_saved(mask) for mask in self._masks],
            "keeps": [self._region_saved(keep) for keep in self._keeps],
            "channels_mhz": [float(freqs[c]) for c in channels] if freqs is not None else [],
            "channels": [int(c) for c in channels] if freqs is None else [],
        }

        def write(name):
            with open(name, "w") as f:
                json.dump(saved, f, indent=1)

        try:
            write_replacing(fileName, write, lambda: False)
        except OSError as e:
            not_saved(self, fileName, e, self.saveMasks)
            return
        toast(self, f"{_first_upper(listed(self._mask_words()))} saved", path=fileName)

    def loadMasks(self):
        """Add the masks and Keep boxes of a file saved with Save masks
        (matched by time and frequency)."""
        if self._full_time_axis is None:
            return
        fileName, _ = QFileDialog.getOpenFileName(self, "Load masks", save_folder(self._folder()), "Masks (*.json)")
        if not fileName:
            return
        name = os.path.basename(fileName)
        freqs, nf = self._full_freq_axis, self._channel_count()
        try:
            with open(fileName) as f:
                saved = json.load(f)
            if not saved.keys() & {"regions", "keeps", "channels", "channels_mhz"}:
                raise ValueError("it holds no masks")
            masks, keeps = (
                [region for region in map(self._region_here, saved.get(kind, [])) if region is not None]
                for kind in ("regions", "keeps")
            )
            channels = {c for c in saved.get("channels", []) if 0 <= c < nf}
            if freqs is not None:
                # Within half a channel of a channel here
                tolerance = 1e-3 + (0.5 * np.median(np.abs(np.diff(freqs))) if nf > 1 else np.inf)
                for mhz in saved.get("channels_mhz", []):
                    c = int(np.argmin(np.abs(freqs - mhz)))
                    if abs(freqs[c] - mhz) <= tolerance:
                        channels.add(c)
        except OSError as e:
            fault(self, f"{name} could not be read", e, ("Load others…", self.loadMasks))
            return
        except (AttributeError, KeyError, TypeError, ValueError) as e:
            logger.warning("%s has no masks: %r", fileName, e)
            fault(self, f"{name} is not a file made with Save masks", link=("Load others…", self.loadMasks))
            return
        if not masks and not channels and not keeps:
            self.statusBar().showMessage(
                f"Nothing in {name} falls on this file: its times or frequencies are others", 8000
            )
            return
        before = (list(self._masks), set(self._global_masked_freq_indices), list(self._keeps))
        after = tuple(
            [*old, *(region for region in new if region not in old)]
            for old, new in ((before[0], masks), (before[2], keeps))
        )
        self._do(("set", (before, (after[0], before[1] | channels, after[1]))))
        loaded = listed(self._mask_words(masks, channels, keeps))
        self.statusBar().showMessage(f"Loaded {loaded} from {name}", 8000)

    def _mask_words(self, *kinds):
        """How many there are of each: ["2 masks", "5 channels", "1 Keep
        box"]; of the open file, or of the masks, channels and Keep boxes
        given."""
        masks, channels, keeps = kinds or (self._masks, self._global_masked_freq_indices, self._keeps)
        return [
            f"{len(some)} {one if len(some) == 1 else many}"
            for some, one, many in (
                (masks, "mask", "masks"), (channels, "channel", "channels"), (keeps, "Keep box", "Keep boxes"),
            )
            if some
        ]

    def _update_mask_summary(self):
        self.maskSummary.setFullText(" · ".join(self._mask_words()) or "none yet")
        self._update_status_summary()

    # ----------------------------------------------------- the interference
    @staticmethod
    def _kept_rfi_options():
        """The choices of its card, as they were left."""
        kept = {}
        with contextlib.suppress(TypeError, ValueError):
            kept = json.loads(QSettings("SolarViewer", "DynamicSpectrumViewer").value("rfi_options", "{}"))
        options = dict(RFI_DEFAULTS)
        for name, default in options.items():
            value = kept.get(name, default) if isinstance(kept, dict) else default
            if name == "fill":
                fits = value in ("blank", *FILL_METHODS)
            elif name == "edges" or isinstance(default, bool):
                fits = isinstance(value, bool)
            else:
                fits = isinstance(value, (int, float)) and value >= 0
            if fits:
                options[name] = value
        return options

    def _why_no_edges(self):
        """Why the open file is flagged without looking for sharp edges
        ("" when it is not, or by the user's choice)."""
        if self._rfi_options["edges"] is not None or self._full_time_axis is None:
            return ""
        return why_no_edges(self._full_freq_axis, self._channel_count())

    def _with_edges(self):
        """Whether sharp edges are looked for: as the user chose, else as
        suits the file's channels."""
        chosen = self._rfi_options["edges"]
        return not self._why_no_edges() if chosen is None else chosen

    def _spares_fronts(self):
        """Whether sharp edges are left in where a burst may rise as steeply as they
        do: unless they were chosen."""
        return self._rfi_options["edges"] is None

    def _flags_of(self, found, without_edges, patches, time_axis):
        """(the flags of a page as they hold, out of what rfi_flagging.search has for it,
        whether part of a burst's front may be among those ``found``): not where the front
        is in a Keep box, which says already that it is a burst."""
        front = patches is not None and (not self._keeps or of_a_front(self._apply_keeps(patches, time_axis)))
        return self._apply_keeps(without_edges if front and self._spares_fronts() else found, time_axis), front

    def _why_edges_stay(self):
        """Why sharp edges are left in what is shown as long as nobody chooses, for
        their switch; "" when they are looked for."""
        why = why_no_edges(self._full_freq_axis, self._channel_count()) if self._full_time_axis is not None else ""
        if why:
            return f"Off for this file: with {why}, bursts have them too"
        return "Off here: a burst rises as steeply" if self._rfi_front else ""

    def _rfi_settings(self):
        """The automatic flagging's settings (rfi_flagging.RfiSettings)."""
        from .rfi_flagging import RfiSettings

        o = self._rfi_options
        return RfiSettings(
            sensitivity=self.rfiSlider.value() / 100.0,
            convrfi=o["convrfi"], edges=self._with_edges(), sumthreshold=o["sumthreshold"],
            noise=o["noise"], fill_gaps=o["fill_gaps"],
            channel_limit=o["channel_limit"], time_limit=o["time_limit"],
            alone=channels_alone(self._full_freq_axis),
        )

    def _noise_image(self):
        """The file's image of each pixel's standard deviation (e.g. LOFAR's
        STDDEV), when the spectrum is shown: for the noise-ratio detector."""
        if self._image_index != self._spectrum_index:
            return None
        for i, name in self._images:
            if i != self._spectrum_index and str(name).upper() in self._NOISE_NAMES:
                return self._image(i)
        return None

    def _noise_rows(self, noise, start, stop, cache=True):
        """Rows start..stop of the noise image, as (time, freq) float32."""
        key = np.s_[start:stop, :] if self._time_dim == 0 else np.s_[:, start:stop]
        raw = noise.read(key, cache=cache) if hasattr(noise, "read") else noise[key]
        rows = np.array(raw if self._time_dim == 0 else raw.T, dtype=np.float32)
        rows[~np.isfinite(rows)] = np.nan
        return rows

    def _apply_keeps(self, flags, time_axis):
        """``flags`` with the Keep regions cleared (a copy if any falls on it)."""
        if not self._keeps or time_axis is None or not len(time_axis):
            return flags
        full = self._full_time_axis
        flags = flags.copy()
        for t0, t1, f0, f1 in self._keeps:
            lo = np.searchsorted(time_axis, full[t0], "left")
            hi = np.searchsorted(time_axis, full[t1 - 1], "right")
            if lo < hi:
                flags[lo:hi, f0:f1] = False
        return flags

    def _view_box(self, region):
        """A region of the file (t0, t1, f0, f1) as the canvas takes it: the
        times and frequencies of its first and last samples."""
        t0, t1, f0, f1 = region
        times, freqs = self._full_time_axis, self._full_freq_axis
        x0, x1 = float(times[t0]), float(times[t1 - 1])
        if freqs is None:
            return x0, x1, f0, f1 - 1
        band = freqs[f0:f1]
        return x0, x1, float(np.min(band)), float(np.max(band))

    def _apply_rfi_flags(self, data, time_axis, fast=False):
        """``data`` (a page as read) with its automatic RFI flags set to NaN
        (a copy; with the tint display, as it is: the flags are drawn over
        it), when they are on. Computed in the background the first time
        (the page shows unflagged meanwhile). Not on the quick preview: its
        samples are block means, where bursts look like RFI."""
        self._rfi_page_flags = self._rfi_share = None
        self._rfi_refused = self._rfi_front = False
        if not self._rfi_enabled or fast or data.size == 0:
            return data
        # (the detectors compare values as ratios; no copy of the page, no
        # warning when all of it is NaN)
        if float(np.fmin.reduce(data, axis=None)) < 0:
            self._rfi_refused = True
            return data
        noise = self._noise_image() if self._rfi_options["noise"] else None
        settings = self._rfi_settings()
        key = (id(data), settings, noise is not None)
        cached = self._rfi_cache.get(key)
        # (the cache holds the page too, so its id can't be another's)
        if cached is None or cached[0] is not data:
            self._flag_in_background(data, time_axis, key, settings, noise)
            return data
        flags, self._rfi_front = self._flags_of(*cached[1:], time_axis)
        self._rfi_page_flags, self._rfi_share = flags, float(flags.mean())
        if self._rfi_options["tint"] or not flags.any():
            return data
        data = data.copy()
        data[flags] = np.nan
        return data

    def _note_rfi(self):
        """What stands under the switch: what it does; and once interference is
        looked for how much is found, or why nothing is, and what is not looked for."""
        part, said, other_way = {"file": "the file"}.get(self._part(), f"this {self._part()}"), [], ""
        o = self._rfi_options
        if self._rfi_enabled and self._shown_raw is not None:
            if not (o["convrfi"] or o["sumthreshold"] or (o["noise"] and self._noise_image() is not None)):
                said.append("Nothing flagged: all that is looked for is switched off in Settings")
            elif self._rfi_refused:
                said.append("Nothing flagged: it needs power above zero, and these values go below")
            elif self._rfi_share is None:
                said.append("Looking for interference…")
            else:
                said.append(f"{self._rfi_share:.1%} of {part} flagged as interference")
                if self._rfi_share > self.MOST_FLAGGED:
                    said[-1] += ", most of it. Nearer to gentle, or with other settings, it is less"
                if self._rfi_front and self._spares_fronts():
                    said.append("Sharp edges are left in: a burst rises as steeply as interference")
                    other_way = "Take them out too"
                elif self._rfi_front:
                    said.append("Some of it may be the front of a burst: sharp edges count as interference too")
                    other_way = "Leave them in where a burst rises"
        looked = self._rfi_enabled and o["convrfi"] and not self._rfi_refused
        why, alone = self._why_no_edges() if looked else "", channels_alone(self._full_freq_axis)
        if why and alone and len(alone) == self._channel_count():
            said.append("Narrow lines and sharp edges are not looked for: the channels are too far apart to compare")
        elif why:
            said.append(f"Sharp edges are not looked for: with {why}, bursts have them too")
        self.rfiNote.setText(".\n".join(said) + "." if said and not said[-1].endswith("…") else "\n".join(said) or WHAT_IT_REMOVES)
        self.edgesBtn.setText(other_way)
        self.edgesBtn.setVisible(bool(other_way))
        card = self.rfiSettingsCard
        known = not self._rfi_enabled or self._rfi_refused or self._rfi_share is not None and not self._rfi_timer.isActive()
        if card is not None and not sip.isdeleted(card) and known and o["convrfi"]:  # (till then as it was: it is being used)
            card.edges_stay(self._why_edges_stay())

    def turn_edges(self):
        """Sharp edges the other way from now on: taken out where a burst may rise too, or
        left in there, as at first. Their switch in the card says it as well."""
        before = self._rfi_options["edges"]
        self._set_rfi_options({"edges": None if before else True})
        said = "Sharp edges are left in where a burst rises" if before else "Sharp edges are taken out, those of bursts too"
        toast(self, said, "Clean > Interference settings… has their switch",
              link=("Undo", lambda: self._set_rfi_options({"edges": before})))

    def _masked(self, shape, time_axis):
        """Where the masks are on a page of ``shape`` at times ``time_axis``."""
        return np.isnan(self._apply_masks(np.zeros(shape, np.float32), time_axis))

    def _fill_flags(self, raw, data, time_axis):
        """``data`` (flags blanked, masks applied) with the automatic flags
        filled from the good pixels around them, when chosen (not with the
        tint: it shows the data as is). Computed in the background (blank meanwhile), kept until the
        page, the flags or the masks change."""
        o = self._rfi_options
        flags = self._rfi_page_flags
        if flags is None or o["tint"] or o["fill"] == "blank" or not flags.any():
            return data
        settings = self._rfi_settings()
        key = (id(raw), settings, self._spares_fronts(), o["fill"], o["reach"], self._mask_version)
        if self._fill_cache is not None and self._fill_cache[0] == key and self._fill_cache[1] is raw:
            return self._fill_cache[2]
        if self._fill_job is not None and self._fill_job.key == key:
            return data  # being filled
        if self._fill_job is not None:
            self._fill_job.stop()
        from .rfi_flagging import fill_flagged

        fill = flags & ~self._masked(data.shape, time_axis)
        method, reach = o["fill"], o["reach"]
        job = _RemoteRead(lambda: fill_flagged(data, fill, method, reach, alone=settings.alone), self)
        job.key = key
        job.task = track_thread(job, "Filling the gaps…", self, stop=lambda: self._leave_blank(job, key, raw, data))
        self._fill_job = job

        def done(filled):
            if self._fill_job is job:
                self._fill_job = None
            self._fill_cache = (key, raw, filled)
            if self._shown_raw is not None and self._shown_raw[0] is raw:
                self._redisplay()
                self.statusBar().showMessage("What was flagged is filled from its neighbours", 4000)

        def failed(message):
            if self._fill_job is job:
                self._fill_job = None
            self._could_not("What was flagged could not be filled", message)

        job.done.connect(done)
        job.failed.connect(failed)
        job.finished.connect(job.deleteLater)
        job.start()
        return data

    def _leave_blank(self, job, key, raw, data):
        """The Stop of the filling was pressed: the gaps stay, till others are flagged or
        another page is shown."""
        job.stop()
        if self._fill_job is job:
            self._fill_job = None
            self._fill_cache = (key, raw, data)
        self.statusBar().showMessage("Stopped: what was flagged stays blank", 5000)

    def _stop_looking(self):
        """The Stop of the search was pressed: interference is left in."""
        if self._rfi_job is not None:
            self._rfi_job.stop()
            self._rfi_job = None
        self.onRfiToggled(False)
        self.statusBar().showMessage("Stopped: interference is left in the spectrum", 5000)

    def _show_rfi_extras(self, time_axis, freq_axis):
        """With automatic flags: their tint (if chosen), each channel's
        flagged share beside the spectrum, and the Keep regions' outlines."""
        flags = self._rfi_page_flags
        o = self._rfi_options
        overlay = share = None
        if flags is not None:
            shares = self._binned(flags.astype(np.float32))  # flagged share of each shown sample
            if o["tint"]:
                overlay = shares
            if o["share"]:
                share = np.nanmean(shares, axis=0)
                if freq_axis is None:  # (the channels are where their numbers are)
                    freq_axis = np.arange(len(share))
        self.canvas.set_overlay(overlay)
        self.canvas.set_channel_share(share, freq_axis)
        self._show_keep_boxes(time_axis)

    def _show_keep_boxes(self, time_axis=None):
        """Outline the regions the tool on edits: Keep regions (green) with
        the Keep tool, masks (red) with the Mask tool; none otherwise."""
        if time_axis is None:
            time_axis = self._shown_raw[1] if self._shown_raw is not None else None
        regions, color = [], "#3ddc84"
        if self.keepBtn.isChecked():
            regions = self._keeps
        elif self.roiButton.isChecked():
            regions, color = self._masks, "#ff6b6b"
        boxes = []
        if regions and time_axis is not None and len(time_axis):
            full = self._full_time_axis
            for region in regions:
                if full[region[0]] <= time_axis[-1] and full[region[1] - 1] >= time_axis[0]:
                    boxes.append(self._view_box(region))
        self.canvas.set_boxes(boxes, color)

    def openRfiSettings(self):
        """The card with all that the slider does not say: what is looked for,
        what comes in its place, and how it is shown. It acts at once."""
        noise = next(
            (name for i, name in self._images if i != self._spectrum_index and str(name).upper() in self._NOISE_NAMES), None
        )
        self.rfiSettingsCard = card = InterferenceCard(self, self._rfi_options, noise, self._why_edges_stay())
        card.setAttribute(Qt.WA_DeleteOnClose)
        card.changed.connect(self._set_rfi_options)
        beside = self.rfiSettingsBtn if self.rfiSettingsBtn.isVisible() else self.cleanSwitch
        card.open_at(beside, "left")

    def _set_rfi_options(self, options):
        """Those are another now: kept for the next time, and what is shown follows
        (in a moment: more may come, as a number is typed)."""
        self._rfi_options.update(options)
        QSettings("SolarViewer", "DynamicSpectrumViewer").setValue("rfi_options", json.dumps(self._rfi_options))
        self._rfi_timer.start(150)
        self._note_rfi()

    def _flag_in_background(self, data, time_axis, key, settings, noise):
        if self._rfi_job is not None and self._rfi_job.key == key:
            return  # being flagged
        if self._rfi_job is not None:
            self._rfi_job.stop()
        from .rfi_flagging import search

        start = int(np.searchsorted(self._full_time_axis, time_axis[0])) if noise is not None else 0

        def work():
            stddev = None
            if noise is not None:
                stddev = self._noise_rows(noise, start, start + data.shape[0])
            return search(data, settings, stddev)

        job = _RemoteRead(work, self)
        job.key = key
        job.task = track_thread(job, "Looking for interference…", self, stop=self._stop_looking)
        self._rfi_job = job

        def done(found):
            if self._rfi_job is job:
                self._rfi_job = None
            if len(self._rfi_cache) >= 4:
                self._rfi_cache.pop(next(iter(self._rfi_cache)))
            self._rfi_cache[key] = (data, *found)
            # Show it, if that page is still the one shown
            if self._rfi_enabled and self._shown_raw is not None and self._shown_raw[0] is data:
                self._redisplay()  # (which says how much it is, in the panel and in the status line)

        def failed(message):
            if self._rfi_job is job:
                self._rfi_job = None
            self._could_not("The interference could not be looked for", message)

        job.done.connect(done)
        job.failed.connect(failed)
        job.finished.connect(job.deleteLater)
        job.start()

    def _select_region_at(self, x, y):
        """Select the mask (Mask tool) or Keep region (Keep tool) the click
        at view (x, y) is in (the most recent, if several); Delete removes
        it. A click elsewhere deselects."""
        sample = self.canvas._index_at(x, y) if self.canvas._data is not None else None
        hits = []
        if sample is not None and self._shown_raw is not None and not self._previewing():
            t0, t1, f0, f1 = self._file_ranges(sample[0], sample[0], sample[1], sample[1])
            regions = self._keeps if self.keepBtn.isChecked() else self._masks
            hits = [r for r in regions if r[0] < t1 and t0 < r[1] and r[2] < f1 and f0 < r[3]]
        self._select_region(("keep" if self.keepBtn.isChecked() else "mask", hits[-1]) if hits else None)

    def _select_region(self, selection):
        """Select (kind, region), or nothing (None). (The card over the plot says
        what can be done with it.)"""
        self._selected_region = selection
        self.canvas.set_selected_box(self._view_box(selection[1]) if selection else None)
        self._update_status_summary()

    def _let_go_elsewhere(self):
        """The region selected is let go once none of it is on the page (or in the
        range) that is shown: Delete would remove what nobody sees."""
        if self._selected_region is None:
            return
        first, end = self._selected_region[1][:2]
        start, stop = self._page_bounds(self._current_page)
        if first >= stop or end <= start:
            self._select_region(None)

    def deleteSelectedRegion(self):
        """Remove the selected mask or Keep region (Undo restores it)."""
        selection = getattr(self, "_selected_region", None)
        if selection is None:
            return
        kind, region = selection
        if region not in (self._keeps if kind == "keep" else self._masks):
            self._select_region(None)
            return
        masks = [r for r in self._masks if not (kind == "mask" and r is region)]
        keeps = [r for r in self._keeps if not (kind == "keep" and r is region)]
        before = (list(self._masks), set(self._global_masked_freq_indices), list(self._keeps))
        after = (masks, set(self._global_masked_freq_indices), keeps)
        self._select_region(None)
        self._do(("set", (before, after)))
        self.statusBar().showMessage(
            f"{'Keep box' if kind == 'keep' else 'Mask'} removed. Undo (Ctrl+Z) brings it back", 5000
        )

    def _keep_roi_values(self, ixmin, ixmax, iymin, iymax):
        """A region (samples of the data shown) the automatic flags leave alone."""
        if self._shown_raw is None or ixmax < ixmin or iymax < iymin:
            return
        if self._only_preview("draw on it"):
            return
        region = self._file_ranges(ixmin, ixmax, iymin, iymax)
        self._do(("keep", region))
        self.statusBar().showMessage(
            "Nothing in it is taken for interference" + ("" if self._rfi_enabled else ", once that is removed"), 5000
        )

    def onRfiToggled(self, checked):
        self._rfi_enabled = checked
        self._show_steps()
        self._update_status_summary()
        self._redisplay()
        if not checked:
            self.statusBar().showMessage("Interference is in the spectrum again", 4000)

    def _rfi_settings_changed(self):
        if self._rfi_enabled:
            self._redisplay()

    def _apply_masks(self, data, time_axis):
        """``data`` (rows at times ``time_axis``, all the file's channels)
        with the masks applied: a copy if any falls on it."""
        channels = [c for c in sorted(self._global_masked_freq_indices) if c < data.shape[1]]
        rows = []
        if self._masks and time_axis is not None and len(time_axis):
            full = self._full_time_axis
            for t0, t1, f0, f1 in self._masks:
                lo = np.searchsorted(time_axis, full[t0], "left")
                hi = np.searchsorted(time_axis, full[t1 - 1], "right")
                if lo < hi:
                    rows.append((lo, hi, f0, f1))
        if not channels and not rows:
            return data
        data = data.copy()
        if channels:
            data[:, channels] = np.nan
        for lo, hi, f0, f1 in rows:
            data[lo:hi, f0:f1] = np.nan
        return data

    def _mask_roi_values(self, ixmin, ixmax, iymin, iymax):
        """Mask a region of interest (samples of the data shown): kept for
        the whole file, as a range of its samples and channels."""
        if self._shown_raw is None or ixmax < ixmin or iymax < iymin:
            return
        if self._only_preview("draw on it"):
            return
        mask = self._file_ranges(ixmin, ixmax, iymin, iymax)
        self._do(("add", mask))
        self.statusBar().showMessage(
            f"Hidden: {_counted(mask[1] - mask[0], 'time')} × {_counted(mask[3] - mask[2], 'channel')}", 5000
        )

    def _selected_mask(self):
        selection = getattr(self, "_selected_region", None)
        if selection and selection[0] == "mask" and selection[1] in self._masks:
            return selection[1]
        return None

    def _update_extend_button(self):
        """Its button does it for the mask selected, or for all masks shown."""
        selected = self._selected_mask() is not None
        set_tip(
            self.extendMaskBtn,
            f"Hide the channels of {'the selected mask' if selected else 'all masks shown'} at all times of the file",
        )
        set_usable(self.extendSelectedAct, "" if selected else "With the tool Mask, click a mask first")

    def onExtendDefault(self):
        if self._selected_mask() is not None:
            self.onExtendSelectedMask()
        else:
            self.onExtendMask()

    def onExtendSelectedMask(self):
        """Mask, at all times, the channels of the selected mask."""
        region = self._selected_mask()
        if region is None:
            return
        added = frozenset(set(range(region[2], region[3])) - self._global_masked_freq_indices)
        if not added:
            self.statusBar().showMessage("Those channels are hidden at all times already", 5000)
            return
        self._do(("extend", added))
        self._say_extended(added)

    def _say_extended(self, added):
        self.statusBar().showMessage(
            f"{_counted(len(added), 'channel')} hidden at all times. Undo (Ctrl+Z) brings "
            f"{'them' if len(added) > 1 else 'it'} back", 6000
        )

    def onExtendMask(self):
        """Mask, at all times, the channels of the masks shown."""
        if self._shown_raw is None:
            return
        times = self._shown_raw[1]
        full = self._full_time_axis
        channels = set()
        for t0, t1, f0, f1 in self._masks:
            if times is not None and full[t0] <= times[-1] and full[t1 - 1] >= times[0]:
                channels.update(range(f0, f1))
        added = frozenset(channels - self._global_masked_freq_indices)
        if not added:
            self.statusBar().showMessage(
                "Those channels are hidden at all times already" if channels
                else f"There is no mask on this {self._part()}", 5000
            )
            return
        self._do(("extend", added))
        self._say_extended(added)

    def onClearMasks(self):
        """All masks, drawn and extended, and the Keep boxes away, until Undo."""
        words = listed(self._mask_words())
        if not words:
            return
        self._select_region(None)
        self._do(("clear", (list(self._masks), set(self._global_masked_freq_indices), list(self._keeps))))
        self._offer_undo(f"{_first_upper(words)} removed")

    # ------------------------------------------------- all of the cleaning
    def revertToOriginal(self):
        """The spectrum as the file has it: all cleaning off, in one step that Undo
        takes back."""
        now, original = self._cleaning(), type(self._cleaning())()
        if now == original:
            return
        masks = self._mask_words()
        steps = {
            listed(masks): masks,
            "the search for interference": now.rfi,
            "the background step": now.background,
            "the averaging": now.averaged != original.averaged,
        }
        gone = listed([name for name, on in steps.items() if on])
        self._select_region(None)
        self._do(("cleaning", (now, original)))
        self._offer_undo("The spectrum is as the file has it", f"Taken off: {gone}")
