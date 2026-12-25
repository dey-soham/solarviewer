"""
Masks and RFI flags in the dynamic spectrum viewer: drawing, keeping and
extending masks, saving them with the file, and automatic RFI flagging.
"""

import contextlib
import logging
import os
import json
import numpy as np
from PyQt5.QtCore import QSettings
from PyQt5.QtWidgets import (
    QVBoxLayout,
    QFileDialog,
    QMessageBox,
    QLabel,
    QComboBox,
    QFormLayout,
    QDoubleSpinBox,
    QSpinBox,
    QCheckBox,
    QGroupBox,
    QDialog,
)

from ..ui.activity import track_thread
from ..ui.errors import show_error
from ..ui.styles import SPACE_M, SPACE_XS
from ..ui.widgets import button_bar, dialog_layout
from .rfi_flagging import FILL_METHODS, channels_alone, why_no_edges
from .spectra_common import _RemoteRead, file_stem, listed, set_tip, set_usable, write_replacing
logger = logging.getLogger(__name__)

# What automatic RFI flagging does besides the sensitivity (the Settings
# dialog): rfi_flagging.RfiSettings' fields, and how flags show ("tint": over
# the data, else blanked) and what flagged pixels become: "blank", or filled
# from the good pixels around them ("median" of them, or a "gaussian"-weighted
# mean) within ``reach`` pixels (farther ones stay blank). ``edges``: None as
# suits the file's channels, else as the user chose.
RFI_DEFAULTS = {
    "convrfi": True, "edges": None, "sumthreshold": False, "noise": True,
    "fill_gaps": 0.2, "channel_limit": 0.5, "time_limit": 1.0,
    "tint": False, "share": False,
    "fill": "blank", "reach": 4,
}


class SpectraMasksMixin:
    """Masks, keep regions and RFI flags.

    Mixed into :class:`MainWindow`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_NOISE_NAMES``, ``_ask_save_path``, ``_binned``, ``_channel_count``,
    ``_cleaning``, ``_do``, ``_file_ranges``, ``_full_freq_axis``,
    ``_full_time_axis``, ``_image``, ``_image_index``, ``_images``,
    ``_only_preview``, ``_part``, ``_previewing``, ``_redisplay``,
    ``_remote``, ``_rfi_cache``, ``_rfi_options``, ``_sample_dt``,
    ``_save_folder``, ``_saved_cleaning``, ``_shown_raw``,
    ``_spectrum_index``, ``_time_dim``, ``_update_status_summary``,
    ``canvas``, ``current_filename``, ``extendMaskBtn``,
    ``extendSelectedAct``, ``keepBtn``, ``logger``, ``maskSummary``,
    ``rfiNote``, ``rfiSlider``, ``roiButton``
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
            self.logger.warning(f"Masks not kept: {e}")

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
        return f"with the masks from last time ({listed(self._mask_words())}; Clear removes them)"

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
            show_error(self, "Could not save the masks", f"{fileName} could not be written.", e)
            return
        self.statusBar().showMessage(f"Saved {listed(self._mask_words())} to {fileName}", 8000)

    def loadMasks(self):
        """Add the masks and Keep boxes of a file saved with Save masks
        (matched by time and frequency)."""
        if self._full_time_axis is None:
            return
        fileName, _ = QFileDialog.getOpenFileName(self, "Load masks", self._save_folder(), "Masks (*.json)")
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
            show_error(self, "Could not load the masks", f"{name} could not be read.", e)
            return
        except (AttributeError, KeyError, TypeError, ValueError) as e:
            show_error(self, "Could not load the masks", f"{name} is not a file made with Save masks.", repr(e))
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

    # ------------------------------ RFI flags -----------------------------------
    @staticmethod
    def _kept_rfi_options():
        """The choices of the Settings dialog, as last applied."""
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
        self._rfi_refused = False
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
        flags = self._apply_keeps(cached[1], time_axis)
        self._rfi_page_flags, self._rfi_share = flags, float(flags.mean())
        if self._rfi_options["tint"] or not flags.any():
            return data
        data = data.copy()
        data[flags] = np.nan
        return data

    def _note_rfi(self):
        """The RFI step's note: the share flagged of what is shown, or why
        nothing is, and what is not looked for, and why."""
        part, said = {"file": "the file"}.get(self._part(), f"this {self._part()}"), []
        o = self._rfi_options
        if self._rfi_enabled and self._shown_raw is not None:
            if not (o["convrfi"] or o["sumthreshold"] or (o["noise"] and self._noise_image() is not None)):
                said.append("Nothing flagged: no detector is chosen in Settings")
            elif self._rfi_refused:
                said.append("Nothing flagged: it needs power above zero, and these values go below")
            elif self._rfi_share is None:
                said.append("Flagging…")
            else:
                said.append(f"{self._rfi_share:.1%} of {part} flagged")
                if self._rfi_share > self.MOST_FLAGGED:
                    said[-1] += ", most of it. A gentler sensitivity or other Settings flag less"
        looked = self._rfi_enabled and o["convrfi"] and not self._rfi_refused
        why, alone = self._why_no_edges() if looked else "", channels_alone(self._full_freq_axis)
        if why and alone and len(alone) == self._channel_count():
            said.append("Narrow lines and sharp edges are not looked for: the channels are too far apart to compare")
        elif why:
            said.append(f"Sharp edges are not looked for: with {why}, bursts have them too")
        self.rfiNote.setText("\n".join(said))
        self.rfiNote.setVisible(bool(said))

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
        key = (id(raw), settings, o["fill"], o["reach"], self._mask_version)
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
        job.task = track_thread(job, "Filling the flagged pixels…", self)
        self._fill_job = job

        def done(filled):
            if self._fill_job is job:
                self._fill_job = None
            self._fill_cache = (key, raw, filled)
            if self._shown_raw is not None and self._shown_raw[0] is raw:
                self._redisplay()
                self.statusBar().showMessage("Flagged pixels filled", 4000)

        def failed(message):
            if self._fill_job is job:
                self._fill_job = None
            self.statusBar().showMessage(f"Filling failed: {message}", 8000)

        job.done.connect(done)
        job.failed.connect(failed)
        job.finished.connect(job.deleteLater)
        job.start()
        return data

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
        """What automatic RFI flagging does: detectors, filling, display."""
        dialog = QDialog(self)
        dialog.setWindowTitle("RFI flagging")
        layout = dialog_layout(dialog)
        detectors = QGroupBox("Detectors")
        dl = QVBoxLayout(detectors)
        dl.setContentsMargins(SPACE_M, SPACE_XS, SPACE_M, SPACE_XS)
        convrfi = QCheckBox("Spikes and narrow lines (ConvRFI)")
        convrfi.setToolTip(
            "Brighter than their neighbours for one sample at many channels, or in one channel for many samples"
        )
        edges = QCheckBox("Sharp edges too (ConvRFI)")
        edges.setToolTip("Steps in brightness from one sample or channel to the next few")
        convrfi.toggled.connect(edges.setEnabled)
        # (off by itself for some files: the reason stands beside it until
        # the user chooses)
        edges_note = QLabel()
        edges_note.setObjectName("Hint")
        edges_note.setWordWrap(True)
        edges_note.setContentsMargins(24, 0, 0, 0)
        sumthr = QCheckBox("Faint lasting narrowband RFI (SumThreshold)")
        sumthr.setToolTip("AOFlagger's method. It also flags the fine structure of bursts")
        noise_name = None
        for i, name in self._images:
            if i != self._spectrum_index and str(name).upper() in self._NOISE_NAMES:
                noise_name = name
        noise = QCheckBox(
            f"Noise not proportional to power ({noise_name} image)" if noise_name
            else "Noise not proportional to power"
        )
        # (off while there is nothing for it to read; the choice is kept
        # for a file with a noise image)
        noise.setEnabled(noise_name is not None)
        noise.setToolTip(
            "Each pixel's standard deviation over its mean, against nearby channels'" if noise_name
            else "The file has no image of its noise (STDDEV)"
        )
        for w in (convrfi, edges, edges_note, sumthr, noise):
            dl.addWidget(w)
        layout.addWidget(detectors)

        # The two forms' fields in one column: names as wide as the longest
        names = {
            text: QLabel(text)
            for text in ("Fill gaps between flags", "Whole channel if flagged over",
                         "Whole time if flagged over", "Fill", "Reach")
        }
        for label in names.values():
            label.ensurePolished()  # (in the stylesheet's font, to be measured)
        name_width = max(label.sizeHint().width() for label in names.values())

        def named(text):
            names[text].setMinimumWidth(name_width)
            return names[text]

        after = QGroupBox("Extend the flags")
        al = QFormLayout(after)
        al.setContentsMargins(SPACE_M, SPACE_XS, SPACE_M, SPACE_XS)
        gaps = QDoubleSpinBox()
        gaps.setRange(0.0, 0.5)
        gaps.setSingleStep(0.05)
        gaps.setSpecialValueText("off")
        gaps.setToolTip(
            "Flag what lies between flags too: the share of a stretch that may be "
            "without them (eta of the scale-invariant rank operator; 0 turns it off)"
        )
        al.addRow(named("Fill gaps between flags"), gaps)
        channels = QSpinBox()
        channels.setRange(10, 100)
        channels.setSuffix(" %")
        channels.setToolTip("A channel flagged for more than this share of the time is flagged whole (100: never)")
        al.addRow(named("Whole channel if flagged over"), channels)
        times = QSpinBox()
        times.setRange(10, 100)
        times.setSuffix(" %")
        times.setToolTip(
            "A time flagged in more than this share of the channels is flagged whole "
            "(100: never, as a burst can fill most channels at once)"
        )
        al.addRow(named("Whole time if flagged over"), times)
        layout.addWidget(after)

        pixels = QGroupBox("Flagged pixels")
        pl = QFormLayout(pixels)
        pl.setContentsMargins(SPACE_M, SPACE_XS, SPACE_M, SPACE_XS)
        fillCombo = QComboBox()
        for text, value in (
            ("Blank", "blank"),
            ("Median of good neighbours", "median"),
            ("Gaussian-weighted mean", "gaussian"),
        ):
            fillCombo.addItem(text, value)
        fillCombo.setToolTip("What flagged pixels become: nothing, or a value from the good pixels around them")
        pl.addRow(named("Fill"), fillCombo)
        maxGap = QSpinBox()
        maxGap.setRange(1, 50)
        maxGap.setSuffix(" pixels")
        maxGap.setToolTip("Pixels farther than this from any good one stay blank")
        pl.addRow(named("Reach"), maxGap)
        fillCombo.currentIndexChanged.connect(lambda _: reach_matters())
        mask_note = QLabel("Masks you draw always stay blank")
        mask_note.setObjectName("Hint")
        pl.addRow(mask_note)
        layout.addWidget(pixels)

        show = QGroupBox("Show")
        sl = QVBoxLayout(show)
        sl.setContentsMargins(SPACE_M, SPACE_XS, SPACE_M, SPACE_XS)
        tint = QCheckBox("Flags as a tint over the data")
        tint.setToolTip("See what is flagged. Off, flagged pixels are blank or filled, as they are saved")
        share = QCheckBox("Each channel's flagged share, beside the spectrum")
        share.setToolTip("How much of what is shown is flagged in each channel")
        sl.addWidget(tint)
        sl.addWidget(share)
        note = QLabel("Saved files have no tint: what is flagged is blank or filled")
        note.setObjectName("Hint")
        sl.addWidget(note)
        layout.addWidget(show)

        # The edges' choice (None while the file's channels decide), and the
        # noise's, which its box does not have without a noise image
        chosen = {}

        def reach_matters():
            for part in (names["Reach"], maxGap):
                part.setEnabled(fillCombo.currentData() != "blank")

        def show_options(o):
            convrfi.setChecked(o["convrfi"])
            chosen.update(edges=o["edges"], noise=o["noise"])
            why = why_no_edges(self._full_freq_axis, self._channel_count()) if self._full_time_axis is not None else ""
            edges.setChecked(not why if o["edges"] is None else o["edges"])
            edges_note.setText(f"Off for this file: with {why}, bursts have them too")
            edges_note.setVisible(bool(why) and o["edges"] is None)
            edges.setEnabled(o["convrfi"])
            sumthr.setChecked(o["sumthreshold"])
            noise.setChecked(o["noise"] and noise_name is not None)
            gaps.setValue(o["fill_gaps"])
            channels.setValue(int(round(o["channel_limit"] * 100)))
            times.setValue(int(round(o["time_limit"] * 100)))
            fillCombo.setCurrentIndex(max(0, fillCombo.findData(o["fill"])))
            maxGap.setValue(int(o["reach"]))
            reach_matters()
            tint.setChecked(o["tint"])
            share.setChecked(o["share"])

        def choose_edges(on):
            chosen["edges"] = on
            edges_note.hide()

        show_options(self._rfi_options)
        edges.clicked.connect(choose_edges)
        box, buttons = button_bar(
            primary=("Apply", dialog.accept), secondary=("Cancel", dialog.reject),
            extras=[("Defaults", lambda: show_options(RFI_DEFAULTS))],
        )
        buttons["Defaults"].setToolTip("Every choice here as it was at first")
        layout.addWidget(box)
        if dialog.exec_() != QDialog.Accepted:
            return
        self._rfi_options.update(
            convrfi=convrfi.isChecked(), edges=chosen["edges"],
            sumthreshold=sumthr.isChecked(),
            noise=noise.isChecked() if noise.isEnabled() else chosen["noise"],
            fill_gaps=round(gaps.value(), 2),
            channel_limit=channels.value() / 100.0, time_limit=times.value() / 100.0,
            tint=tint.isChecked(), share=share.isChecked(),
            fill=fillCombo.currentData(), reach=maxGap.value(),
        )
        QSettings("SolarViewer", "DynamicSpectrumViewer").setValue("rfi_options", json.dumps(self._rfi_options))
        self._update_status_summary()
        if self._rfi_enabled:
            self._redisplay()

    def _flag_in_background(self, data, time_axis, key, settings, noise):
        if self._rfi_job is not None and self._rfi_job.key == key:
            return  # being flagged
        if self._rfi_job is not None:
            self._rfi_job.stop()
        from .rfi_flagging import flag_page

        start = int(np.searchsorted(self._full_time_axis, time_axis[0])) if noise is not None else 0

        def work():
            stddev = None
            if noise is not None:
                stddev = self._noise_rows(noise, start, start + data.shape[0])
            return flag_page(data, settings, stddev)

        job = _RemoteRead(work, self)
        job.key = key
        job.task = track_thread(job, "Flagging RFI…", self)
        self._rfi_job = job

        def done(flags):
            if self._rfi_job is job:
                self._rfi_job = None
            if len(self._rfi_cache) >= 4:
                self._rfi_cache.pop(next(iter(self._rfi_cache)))
            self._rfi_cache[key] = (data, flags)
            # Show it, if that page is still the one shown
            if self._rfi_enabled and self._shown_raw is not None and self._shown_raw[0] is data:
                self._redisplay()
                # (the panel's note keeps saying so)
                part = {"file": "the file"}.get(self._part(), f"this {self._part()}")
                self.statusBar().showMessage(f"RFI flagged: {self._rfi_share or 0:.1%} of {part}", 5000)

        def failed(message):
            if self._rfi_job is job:
                self._rfi_job = None
            self.statusBar().showMessage(f"RFI flagging failed: {message}", 8000)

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
        if hits:
            self.statusBar().showMessage("Selected: Delete removes it, Esc lets it go", 5000)

    def _select_region(self, selection):
        """Select (kind, region), or nothing (None)."""
        self._selected_region = selection
        self.canvas.set_selected_box(self._view_box(selection[1]) if selection else None)
        self._update_status_summary()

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
            f"Removed the {'Keep box' if kind == 'keep' else 'mask'} (Undo brings it back)", 4000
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
            "Left alone by the RFI flagging" + ("" if self._rfi_enabled else ", once it is on"), 4000
        )

    def onRfiToggled(self, checked):
        self._rfi_enabled = checked
        self._redisplay()
        self._update_status_summary()
        if not checked:
            self.statusBar().showMessage("RFI flags off", 3000)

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
            f"Masked {mask[1] - mask[0]} time samples × {mask[3] - mask[2]} channels", 5000
        )

    def _selected_mask(self):
        selection = getattr(self, "_selected_region", None)
        if selection and selection[0] == "mask" and selection[1] in self._masks:
            return selection[1]
        return None

    def _update_extend_button(self):
        """The Extend button does the mask selected, or all masks shown."""
        selected = self._selected_mask() is not None
        self.extendMaskBtn.setText("Extend selected" if selected else "Extend to all times")
        set_tip(
            self.extendMaskBtn,
            "Mask the channels of the mask selected at all times of the file" if selected
            else "Mask the channels of every mask shown at all times of the file",
        )
        set_usable(self.extendSelectedAct, "" if selected else "Click a mask with the Mask tool first")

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
            self.statusBar().showMessage("Those channels are masked at all times already", 5000)
            return
        self._do(("extend", added))
        self._say_extended(added)

    def _say_extended(self, added):
        count = len(added)
        self.statusBar().showMessage(
            f"{count} channel{'s' * (count != 1)} masked at all times (Undo brings them back)", 5000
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
                "Those channels are masked at all times already" if channels
                else f"There is no mask on this {self._part()}", 5000
            )
            return
        self._do(("extend", added))
        self._say_extended(added)

    def onClearMasks(self):
        """Clear all masks, drawn and extended, and the Keep boxes (Undo
        brings them back)."""
        if self._agreed(
            "Clear masks", f"Clear {listed(self._mask_words())}?",
            "They are taken off the whole file. Undo brings them back while it is open.", "Clear",
        ):
            self._select_region(None)
            self._do(("clear", (list(self._masks), set(self._global_masked_freq_indices), list(self._keeps))))
            self.statusBar().showMessage("Masks cleared (Undo brings them back)", 5000)

    def _agreed(self, title, question, text, verb):
        """Whether the user answers a question about work that would be taken
        off with ``verb`` (its button), not Cancel."""
        box = QMessageBox(QMessageBox.Question, title, question, parent=self)
        box.setInformativeText(text)
        yes = box.addButton(verb, QMessageBox.AcceptRole)
        box.setDefaultButton(box.addButton(QMessageBox.Cancel))
        box.exec_()
        return box.clickedButton() is yes

    # --------------------------- All of the cleaning ----------------------------
    def revertToOriginal(self):
        """Edit > Revert to original: all cleaning off, in one step that Undo
        takes back; asks first when a file was not saved with it."""
        now, original = self._cleaning(), type(self._cleaning())()
        if now == original:
            return
        masks = self._mask_words()
        steps = {
            f"the masks ({' · '.join(masks)})": masks,
            "the RFI flags": now.rfi,
            "the background step": now.background,
            "the averaging": now.averaged != original.averaged,
        }
        gone = [name for name, on in steps.items() if on]
        if now != self._saved_cleaning and not self._agreed(
            "Revert to original", "Revert to the original?",
            f"This takes off {listed(gone)}. No file was saved with the spectrum as it is now. "
            "Undo brings everything back while this file is open.",
            "Revert",
        ):
            return
        self._select_region(None)
        self._do(("cleaning", (now, original)))
        self.statusBar().showMessage("Shown as the file has it (Undo brings the cleaning back)", 8000)
