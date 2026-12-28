"""
Saving cleaned dynamic spectra: the part shown or the whole file (page by
page), locally or on the server; the spectrum shown as a figure; comparing
with the original.
"""

import contextlib
import gzip
import logging
import os
import posixpath
import re

import numpy as np
import numpy.ma as ma
from astropy.io import fits
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QFileDialog, QHBoxLayout, QInputDialog, QMessageBox, QWidget
from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg
from matplotlib.figure import Figure

from ..processing.temp_files import session_folder
from ..ui.busy import busy
from ..ui.errors import show_error
from ..ui.geometry import fit_to_screen
from ..ui.plot_theme import figure_toolbar, follow_theme
from ..ui.recent_files import recent_spectra
from ..ui.widgets import button_bar, dialog_layout
from .spectra_common import file_stem, rebin, utc, write_replacing

logger = logging.getLogger(__name__)

# Header cards not carried over to a cleaned file: its structure, its axes
# (it has its own) and what holds for the original's values alone (NODATA
# would blank the zeros of a subtracted background; gaps are NaN here)
_NOT_COPIED = re.compile(
    r"^(SIMPLE|BITPIX|NAXIS\d*|EXTEND|BSCALE|BZERO|BLANK|NODATA|DATAMIN|DATAMAX|CHECKSUM|DATASUM|EXTNAME|"
    r"WCSAXES|CTYPE\d|CRVAL\d|CDELT\d|CRPIX\d|CUNIT\d|CROTA\d|PC\d_\d|CD\d_\d|"
    r"PCOUNT|GCOUNT|XTENSION)$"
)
# When the original begins, ends or was half done: not a part's times
_ITS_TIMES = re.compile(r"^(DATE|TIME|MJD)-(OBS|BEG|END|AVG|STA|STP)$")


def _even_step(axis):
    """(first value, step) of an axis whose samples are evenly spaced, each
    within a tenth of a step of where that puts it; else None."""
    axis = np.asarray(axis, np.float64)
    if len(axis) < 2:
        return None
    step = (axis[-1] - axis[0]) / (len(axis) - 1)
    off = np.abs(axis - (axis[0] + step * np.arange(len(axis))))
    return (float(axis[0]), float(step)) if off.max() <= 0.1 * abs(step) else None


def _fits_time(seconds):
    """MJD ``seconds`` as FITS writes a date and time."""
    return utc(seconds, 3).isoformat(timespec="milliseconds")


class SpectraSavingMixin:
    """Saves cleaned data and compares or reverts it.

    Mixed into :class:`MainWindow`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_apply_keeps``, ``_apply_masks``, ``_apply_set``, ``_bandpass_method``,
    ``_bandpass_scope``, ``_bin``, ``_binned``, ``_binned_axes``,
    ``_calculate_window_samples``, ``_channel_count``, ``_folder_here``,
    ``_freq_axis``,
    ``_full_freq_axis``, ``_full_time_axis``,
    ``_global_masked_freq_indices``, ``_header_of``,
    ``_image``, ``_image_index``, ``_image_label``, ``_image_name``,
    ``_is_bandpass_enabled``, ``_keeps``, ``_mark_cleaning_saved``,
    ``_masked``, ``_masks``, ``_nav_mode``, ``_noise_image``, ``_noise_rows``,
    ``_only_preview``, ``_original_data``, ``_page_origin``, ``_range``,
    ``_remote``, ``_rfi_enabled``, ``_rfi_options``, ``_rfi_page_flags``,
    ``_rfi_settings``, ``_server``, ``_server_work``, ``_shown_raw``,
    ``_time_axis``, ``_time_dim``, ``_total_pages``, ``_without_background``,
    ``canvas``, ``current_filename``, ``hdul``, ``logger``
    """

    _saved_to = ""  # the folder last saved to, where the next save starts

    # --------------------------- Where to save ----------------------------------
    def _save_folder(self):
        """Where a save dialog starts: the folder last saved to, else the
        spectrum's own (for one on a server, that of the last local one)."""
        if self._saved_to and os.path.isdir(self._saved_to):
            return self._saved_to
        return self._folder_here() or next((os.path.dirname(path) for path in recent_spectra()), "")

    def _shown_stem(self):
        """What files made from what is shown are named after: the spectrum,
        and the image of the file if it is another ("sun_STDDEV")."""
        stem = file_stem(self.current_filename) or "spectrum"
        image = re.sub(r"\W+", "_", self._image_name())
        return f"{stem}_{image}" if image else stem

    def _ask_save_path(self, parent, title, ending, filters, endings=(), stem=None):
        """The file to save to, or "" if none: suggested beside the spectrum,
        named after what is shown (or ``stem``) with ``ending``
        ("_cleaned.fits"). A name typed without one of ``endings`` (that of
        ``ending`` by default) gets the chosen filter's. Never the file that
        is open."""
        own = os.path.splitext(ending)[1]
        path, chosen = QFileDialog.getSaveFileName(
            parent, title, os.path.join(self._save_folder(), (stem or self._shown_stem()) + ending), filters
        )
        if not path:
            return ""
        if not path.lower().endswith(tuple(endings) or (own,)):
            found = re.search(r"\*(\.\w+)", chosen or "")
            path += found.group(1) if found else own
            # (the dialog asked about the name as typed)
            if os.path.exists(path) and QMessageBox.question(
                parent, "Replace the file?", f"{os.path.basename(path)} is already there. Replace it?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            ) != QMessageBox.Yes:
                return ""
        if self._remote is None and self.current_filename and (
            os.path.realpath(path) == os.path.realpath(self.current_filename)
        ):
            QMessageBox.warning(parent, title, "That is the file that is open. Choose another name.")
            return ""
        self._saved_to = os.path.dirname(path)
        return path

    # --------------------------- The cleaned file -------------------------------
    def _ask_save_extent(self):
        """"file" (the whole file, cleaned page by page) or "shown" (the
        data shown), as the user chooses; None if cancelled, or if that is
        only the preview of a page yet. Without pages (Full Spectrum) what
        is shown is the whole file."""
        if self._nav_mode == "Full" or (self._nav_mode == "Windowed" and self._total_pages <= 1):
            return None if self._only_preview("save it") else "shown"
        part = "range" if self._nav_mode == "Range" else "page"
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle("Save cleaned FITS")
        box.setText(f"Save the whole file, or only this {part}?")
        box.setInformativeText(
            "The whole file is cleaned page by page, each as it shows: masks, "
            "RFI flags, averaging and background."
            if part == "page"
            else "In the whole file, the range is saved as it shows, and the rest is "
            "cleaned with the same settings."
        )
        if self._averaged_beside():
            box.setInformativeText(
                f"{box.informativeText()} Averaging starts at the file's first sample there, "
                "so the averaged samples can lie up to half a step beside those shown."
            )
        # (their roles put them in this order, Cancel first)
        shown = box.addButton(f"This {part}", QMessageBox.AcceptRole)
        whole = box.addButton("Whole file", QMessageBox.YesRole)
        box.addButton(QMessageBox.Cancel)
        box.setDefaultButton(whole)
        box.exec_()
        extent = {whole: "file", shown: "shown"}.get(box.clickedButton())
        return None if extent == "shown" and self._only_preview("save it") else extent

    def _save_to(self, fileName, extent):
        """Write the cleaned data (``extent`` "file" or "shown") to
        ``fileName``; raises Cancelled if the user stops it."""
        # (the widgets and what is shown, read here: the writing is off the GUI thread)
        settings = self._rfi_settings() if self._rfi_enabled else None
        if extent == "shown":
            # With the automatic flags, from the page as read: what is shown
            # may not have them yet (or as a tint), and a saved file has them
            shown = (self._original_data, self._time_axis, self._freq_axis)
            raw, times = self._shown_raw[:2]
            flags = self._rfi_page_flags
            part = len(times) < len(self._full_time_axis)

            def write(_, cancelled):
                data, time_axis, freq_axis = shown
                if settings is not None:
                    start = int(np.searchsorted(self._full_time_axis, times[0]))
                    noise = self._noise_image() if settings.noise else None
                    data = self._clean_rows(
                        raw.copy(), times, start, settings, noise, cancelled, flags
                    )
                self._write_cleaned(fileName, data, time_axis, freq_axis, settings, cancelled, part)

            self._server_work(f"Saving {os.path.basename(fileName)}…", write)
            return
        self._server_work(
            "Saving the whole file…",
            lambda progress, cancelled: self._write_whole(fileName, settings, progress, cancelled),
        )

    def saveCleanedData(self):
        if self._original_data is None:
            return
        self._apply_set()
        extent = self._ask_save_extent()
        if extent is None:
            return
        fileName = self._ask_save_path(
            self, "Save cleaned FITS", "_cleaned.fits", "FITS files (*.fits)",
            (".fits", ".fits.gz", ".fts", ".fit"),
        )
        if not fileName:
            return
        try:
            self._save_to(fileName, extent)
        except Exception as e:
            self._say_not_saved(e, "Could not save the file", f"Nothing was written to {fileName}.")
            return
        self._mark_cleaning_saved()
        self.statusBar().showMessage(f"Saved cleaned data to {fileName}", 8000)

    def _say_not_saved(self, error, title, message):
        """A save that failed (or that the user stopped) ends here."""
        if type(error).__name__ == "Cancelled":
            self.statusBar().showMessage("Saving cancelled", 5000)
        else:
            self.logger.error(f"{title}: {error}")
            show_error(self, title, message, error)

    def saveCleanedToServer(self):
        """Save the data shown to a folder on the server (the opened file's
        folder by default)."""
        if self._original_data is None:
            return
        self._apply_set()
        extent = self._ask_save_extent()
        if extent is None:
            return
        files = self._server()
        if files is None:
            return
        from ..remote import RemoteFileBrowser

        if self._remote is not None:
            RemoteFileBrowser._last_paths[files.host] = posixpath.dirname(self._remote.path)
        picked = []
        browser = RemoteFileBrowser(files.connection, cache=files.cache, parent=self, pick="folder")
        browser.pathPicked.connect(picked.append)
        browser.exec_()
        if not picked:
            return
        name, ok = QInputDialog.getText(
            self, "Save to server", f"File name in {picked[0]}", text=f"{self._shown_stem()}_cleaned.fits"
        )
        name = name.strip()
        if not ok or not name:
            return
        if not name.lower().endswith((".fits", ".fits.gz", ".fts", ".fit")):
            name += ".fits"
        path = posixpath.join(picked[0], name)
        if self._remote is not None and path == self._remote.path:
            QMessageBox.warning(self, "Save to server", "That is the file that is open. Choose another name.")
            return
        failed = ("Could not save to the server", f"{path} was not written.")
        try:
            exists = self._server_work("Checking the server…", lambda *_: files.exists(path))
        except Exception as e:
            self._say_not_saved(e, *failed)
            return
        if exists:
            reply = QMessageBox.question(
                self, "Replace the file?", f"{path} is already on the server. Replace it?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                return
        try:
            with session_folder("upload") as folder:
                local = os.path.join(folder, name)
                self._save_to(local, extent)
                self._server_work(
                    f"Uploading {name}…",
                    lambda progress, cancelled: files.upload(local, path, progress, cancelled),
                )
        except Exception as e:
            self._say_not_saved(e, *failed)
            return
        self._mark_cleaning_saved()
        self.statusBar().showMessage(f"Saved cleaned data to {files.host}:{path}", 8000)

    def _cleaned_header(self, shape, time_axis, freq_axis, settings, part=False):
        """Header of a cleaned file of ``shape`` (time, freq): the original's
        cards, a linear WCS of each axis that is evenly spaced (the tables
        hold them all), and what was done (``settings``: of the automatic RFI
        flags, None without them). ``part``: of the file's times only some,
        so it begins and ends when they do."""
        header = fits.Header()
        header["SIMPLE"] = True
        header["BITPIX"] = -32
        header["NAXIS"] = 2
        header["NAXIS1"] = shape[1]
        header["NAXIS2"] = shape[0]
        header["EXTEND"] = True
        uneven = []
        for number, values, name, unit, scale, table in (
            (1, freq_axis, "FREQ", "MHz", 1.0, "FREQ_AXIS"),
            (2, time_axis, "TIME", "d", 86400.0, "TIME_AXIS"),  # (MJD)
        ):
            if values is None:
                continue
            even = _even_step(values)
            if even is None and len(values) > 1:
                uneven.append(f"Axis {number} ({name}) is not evenly spaced: see the {table} table")
                continue
            start, step = even or (float(values[0]), scale)
            header[f"CTYPE{number}"] = name
            header[f"CUNIT{number}"] = unit
            header[f"CRPIX{number}"] = 1.0
            header[f"CRVAL{number}"] = start / scale
            header[f"CDELT{number}"] = step / scale
        if part and time_axis is not None and len(time_axis):
            header["DATE-OBS"] = _fits_time(time_axis[0])
            header["DATE-END"] = _fits_time(time_axis[-1])
        divided = self._is_bandpass_enabled and self._bandpass_method == "divide"
        source = self._header_of(self._image_index) if self.hdul else fits.Header()
        for card in source.cards:
            if card.keyword in ("COMMENT", "HISTORY", ""):
                header.append(card)
            elif (
                not _NOT_COPIED.match(card.keyword)
                and not (part and _ITS_TIMES.match(card.keyword))
                and not (divided and card.keyword == "BUNIT")  # (ratios have no unit)
                and card.keyword not in header
            ):
                header.append(card)
        for text in uneven:
            header.add_comment(text)
        header.add_history("Cleaned with the dynamic spectrum viewer of SolarViewer:")
        if self._image_name():
            header.add_history(f"  image: {self._image_name()}")
        if self._masks or self._global_masked_freq_indices:
            header.add_history(
                f"  {len(self._masks)} masked regions, "
                f"{len(self._global_masked_freq_indices)} channels masked at all times"
            )
        if settings is not None:
            st = settings
            used = [
                name for name, on in (
                    ("ConvRFI (Zhang et al. 2023)" + ("" if st.edges else ", without sharp edges"), st.convrfi),
                    ("SumThreshold (Offringa et al. 2010)", st.sumthreshold),
                    ("noise ratio", st.noise and self._noise_image() is not None),
                ) if on
            ]
            header.add_history("  RFI flagged automatically, by")
            for name in used or ["no detector"]:  # (a line of its own each: 72 characters fit)
                header.add_history(f"    {name}")
            header.add_history("  (pages with values below zero are not flagged)")
            def limit(share):
                return f"> {share:.0%}" if share < 1 else "off"

            header.add_history(f"  sensitivity {st.sensitivity:.2f}, fill gaps {st.fill_gaps or 'off'}")
            if self._rfi_options["fill"] != "blank":
                how = {"median": "median of good neighbours", "gaussian": "Gaussian-weighted mean"}
                header.add_history(
                    f"  flagged pixels filled: {how[self._rfi_options['fill']]}, "
                    f"reach {self._rfi_options['reach']} px"
                )
            header.add_history(
                f"  whole channels {limit(st.channel_limit)}, whole times {limit(st.time_limit)}"
                + (f", {len(self._keeps)} Keep box{'es' * (len(self._keeps) != 1)}" if self._keeps else "")
            )
        if self._bin != (1, 1):
            header.add_history(f"  averaged {self._bin[0]} time samples x {self._bin[1]} channels")
        if self._is_bandpass_enabled:
            whole = self._bandpass_scope == "file" or self._nav_mode == "Full"
            header.add_history(
                f"  {'divided by' if self._bandpass_method == 'divide' else 'minus'} the median of each channel "
                f"over {'the file' if whole else 'the part saved' if part else 'each part saved'}"
            )
            if divided:
                header.add_history("  (blank where that median is zero or below)")
            unit = str(source.get("BUNIT", "")).strip()
            if divided and unit:
                header.add_history(f"  (the values were in {unit})")
        return header

    def _axis_tables(self, time_axis, freq_axis):
        """TIME_AXIS (TIME_MJD, UTC) and FREQ_AXIS (FREQ_MHz) tables."""
        tables = []
        if time_axis is not None:
            mjd = np.asarray(time_axis, np.float64) / 86400.0
            try:
                from astropy.time import Time as AstroTime

                utc = AstroTime(mjd, format="mjd", scale="utc").iso
            except Exception:
                utc = np.array([""] * len(mjd))
            tables.append(
                fits.BinTableHDU.from_columns(
                    [
                        fits.Column(name="TIME_MJD", format="D", array=mjd),
                        fits.Column(name="UTC", format="23A", array=np.asarray(utc)),
                    ],
                    name="TIME_AXIS",
                )
            )
        if freq_axis is not None:
            tables.append(
                fits.BinTableHDU.from_columns(
                    [fits.Column(name="FREQ_MHz", format="D", array=np.asarray(freq_axis, np.float64))],
                    name="FREQ_AXIS",
                )
            )
        return tables

    def _write_cleaned(self, fileName, data, time_axis, freq_axis, settings, cancelled, part=False):
        """Write ``data`` (and its axes) to FITS file ``fileName``, whole or
        (if ``cancelled`` meanwhile) not at all; off the GUI thread."""
        data = np.asarray(data, np.float32)
        header = self._cleaned_header(data.shape, time_axis, freq_axis, settings, part)
        hdul = fits.HDUList(
            [fits.PrimaryHDU(data, header)] + self._axis_tables(time_axis, freq_axis)
        )
        # (its name's end stays: astropy compresses by it)
        write_replacing(fileName, lambda partial: hdul.writeto(partial, overwrite=True), cancelled)

    def _cleaning_chunks(self):
        """(start, stop) rows of the file cleaned together when saving it, so
        that it is saved as it shows: the pages; or the range shown, and the
        rest in blocks of ~16 million values. They begin where an averaged
        sample does, so that all of these average as many."""
        total, time_bin = len(self._full_time_axis), self._bin[0]
        if self._nav_mode == "Windowed":
            starts = range(self._page_origin, total, self._calculate_window_samples())
        else:
            block = max(time_bin, 16_000_000 // max(self._channel_count(), 1))
            first, last = self._range if self._nav_mode == "Range" and self._range else (0, 0)
            starts = [*range(0, first, block), first, *range(last, total, block)]
        edges = {min(max(round(s / time_bin) * time_bin, 0), total) for s in starts} | {0, total}
        edges = sorted(edges)
        return list(zip(edges, edges[1:]))

    def _averaged_beside(self):
        """Whether the pages or the range do not begin and end where an
        averaged sample of the whole file does (see _cleaning_chunks)."""
        if self._nav_mode == "Windowed":
            edges = (self._page_origin, self._calculate_window_samples())
        else:
            edges = [edge for edge in self._range if edge < len(self._full_time_axis)]
        return any(edge % self._bin[0] for edge in edges)

    def _write_whole(self, fileName, settings, progress, cancelled):
        """Write the whole file, cleaned as shown, to ``fileName``: read,
        cleaned and written page by page (runs in a background thread). If
        ``cancelled`` meanwhile, not at all: ``fileName`` stays as it was."""
        from ..remote.remote_fits import Cancelled

        progress(stage="Preparing to save the whole file…")
        image = self._image()
        full_time = self._full_time_axis
        total = len(full_time)
        time_major = self._time_dim == 0
        chunks = self._cleaning_chunks()
        time_bin, freq_bin = self._bin
        time_out = np.concatenate([rebin(full_time[s:e].astype(np.float64), time_bin, 0) for s, e in chunks])
        _, freq_out = self._binned_axes(None, self._full_freq_axis)
        nf = image.shape[1] if time_major else image.shape[0]
        nf_out = -(-nf // freq_bin)
        header = self._cleaned_header((len(time_out), nf_out), time_out, freq_out, settings)

        partial = f"{fileName}.part"
        if os.path.exists(partial):
            os.remove(partial)
        try:
            stream = fits.StreamingHDU(partial, header)
            progress(stage="Saving the whole file…")
            try:
                self._stream_chunks(stream, image, chunks, time_major, nf, total, settings, progress, cancelled)
            finally:
                stream.close()
            if cancelled():
                raise Cancelled()
            progress(stage="Finishing the file…")
            with fits.open(partial, mode="append") as hdul:
                for table in self._axis_tables(time_out, freq_out):
                    hdul.append(table)
            if fileName.lower().endswith(".gz"):
                self._compress(partial, cancelled)
            if cancelled():
                raise Cancelled()
            os.replace(partial, fileName)
        except BaseException:
            with contextlib.suppress(OSError):
                os.remove(partial)
            raise

    @staticmethod
    def _compress(path, cancelled):
        """The file ``path`` compressed (gzip), in its place."""
        packed = f"{path}.gz"
        try:
            with open(path, "rb") as source, gzip.open(packed, "wb", compresslevel=6) as out:
                while block := source.read(4_000_000):
                    if cancelled():
                        return
                    out.write(block)
            os.replace(packed, path)
        finally:
            with contextlib.suppress(OSError):
                os.remove(packed)

    def _stream_chunks(self, stream, image, chunks, time_major, nf, total, settings, progress, cancelled):
        """Clean the file's rows ``chunks`` and write them to ``stream``."""
        from ..remote.remote_fits import Cancelled, reporting

        full_time = self._full_time_axis
        noise = self._noise_image() if settings is not None and settings.noise else None
        done = 0
        for s, e in chunks:
            if cancelled():
                raise Cancelled()
            key = np.s_[s:e, :] if time_major else np.s_[:, s:e]
            # (inner reads only stop when cancelled: progress is by page)
            with reporting(None, cancelled):
                raw = image.read(key, cache=False) if hasattr(image, "read") else image[key]
            data = np.array(raw if time_major else raw.T, dtype=np.float32)
            data[np.isinf(data)] = np.nan
            data = self._clean_rows(data, full_time[s:e], s, settings, noise, cancelled)
            stream.write(np.ascontiguousarray(data, dtype=">f4"))
            done += e - s
            progress(done * nf * 4, total * nf * 4)

    def _clean_rows(self, data, times, start, settings, noise, cancelled, flags=None):
        """``data`` (the file's rows from ``start``, at ``times``; changed)
        cleaned as set: flagged (``flags``, if already known), masked, filled,
        averaged and normalised."""
        from ..remote.remote_fits import reporting

        fill_mode = self._rfi_options["fill"]
        if settings is not None:
            from .rfi_flagging import flag_page

            finite = data[np.isfinite(data)]
            if not finite.size or float(finite.min()) >= 0:
                if flags is None:
                    with reporting(None, cancelled):
                        stddev = None
                        if noise is not None:
                            stddev = self._noise_rows(noise, start, start + len(data), cache=False)
                    flags = flag_page(data, settings, stddev)
                flags = self._apply_keeps(flags, times)
                data[flags] = np.nan
        data = self._apply_masks(data, times)
        if settings is not None and fill_mode != "blank" and flags is not None and flags.any():
            from .rfi_flagging import fill_flagged

            fill = flags & ~self._masked(data.shape, times)
            data = fill_flagged(data, fill, fill_mode, self._rfi_options["reach"], alone=settings.alone)
        data = self._binned(data)
        if self._is_bandpass_enabled:
            data, _ = self._without_background(data)
        return data

    # ------------------------ As a figure, and compared -------------------------
    def _picture(self):
        """The spectrum as the canvas shows it, for a Matplotlib figure."""
        from .spectra_figures import SpectrumPicture

        canvas = self.canvas
        return SpectrumPicture(
            layouts=canvas._layouts, timed=self._time_axis is not None,
            freq_unit=canvas._freq_unit, log_freq=canvas._log_freq,
            view=tuple(tuple(side) for side in canvas.plot_item.vb.viewRange()),
            cmap=canvas._cmap, mode=canvas._scale_mode, gamma=canvas._gamma,
        )

    def _unit(self):
        """What the file says its values are in, "" if it does not."""
        return str(self._header_of(self._image_index).get("BUNIT", "")).strip()

    def _values_name(self, original=False):
        """What the values shown (or the file's own, ``original``) are, for
        a figure's colorbar."""
        name, unit = "Intensity", self._unit()
        if unit.lower() in ("amplitude", "intensity", "power", "flux", "flux density"):
            # (what is measured, not its unit: "Amplitude" in this package's own spectra)
            name, unit = unit.capitalize(), ""
        if self._image_name():
            name = self._image_label(self._image_index, self._image_name())
        if self._is_bandpass_enabled and not original:
            if self._bandpass_method == "divide":
                return f"{name} / background"
            name += " above background"
        return f"{name} ({unit})" if unit else name

    def exportFigure(self):
        """The part of the spectrum in view, as it shows, as a picture or a
        PDF for a paper."""
        if self._original_data is None:
            return
        self._apply_set()
        if self._only_preview("export it"):
            return
        path = self._ask_save_path(
            self, "Export figure", "_spectrum.png",
            "PNG (*.png);;PDF (*.pdf);;SVG (*.svg);;JPEG (*.jpg)", (".png", ".pdf", ".svg", ".jpg", ".jpeg"),
        )
        if not path:
            return
        from .spectra_figures import write_figure

        canvas = self.canvas
        picture, data, label = self._picture(), self._original_data, self._values_name()
        limits = (canvas._vmin, canvas._vmax)
        drift = tuple(canvas._drift_points) if len(canvas._drift_points) == 2 else None
        tint, source = canvas._overlay, os.path.basename(self.current_filename)
        name = os.path.basename(path)
        try:
            self._server_work(
                f"Saving {name}…",
                lambda _, cancelled: write_replacing(
                    path,
                    lambda part: write_figure(part, picture, data, limits, label, drift, tint, source),
                    cancelled,
                ),
            )
        except Exception as e:
            self._say_not_saved(e, "Could not save the figure", f"Nothing was written to {path}.")
            return
        self.statusBar().showMessage(f"Saved {path}", 8000)

    def compareOriginalCleaned(self):
        """The part shown as the file has it, beside it as it would be saved,
        in the same colours (with the background taken out, each in its own:
        the values are of another size)."""
        if self._shown_raw is None or self._original_data is None:
            return
        self._apply_set()
        if self._only_preview("compare it"):
            return
        from .spectra_figures import limits_of

        raw, times = self._shown_raw[:2]
        cleaned, picture = self._original_data, self._picture()
        scale, limits = self.canvas._smart_scale, (self.canvas._vmin, self.canvas._vmax)
        same = not self._is_bandpass_enabled
        settings = self._rfi_settings() if self._rfi_enabled else None
        flags = self._rfi_page_flags

        def work(_, cancelled):
            original = self._binned(raw)
            result = cleaned
            if settings is not None:
                # (what is shown may have its flags as a tint, or not yet)
                start = int(np.searchsorted(self._full_time_axis, times[0]))
                noise = self._noise_image() if settings.noise else None
                result = self._clean_rows(raw.copy(), times, start, settings, noise, cancelled, flags)
            return original, result, limits if same else limits_of(original, scale)

        try:
            original, cleaned, own = self._server_work("Comparing with the original…", work)
        except Exception as e:
            if type(e).__name__ == "Cancelled":
                self.statusBar().showMessage("Cancelled", 5000)
            else:
                show_error(self, "Could not compare", "The original could not be compared with what is shown.", e)
            return
        with busy("Drawing the comparison…", self):
            fig = Figure(figsize=(12, 5), layout="constrained")
            axes = fig.subplots(1, 2, sharex=True, sharey=True)
            averaged = ", averaged as set" if self._bin != (1, 1) else ""
            for ax, title, data, (low, high), name in (
                (axes[0], f"Original{averaged}", original, own, self._values_name(original=True)),
                (axes[1], "Cleaned", cleaned, limits, self._values_name()),
            ):
                ax.set_title(title)
                image = picture.draw(ax, ma.masked_invalid(data), picture.norm(low, high))
                picture.colorbar(fig, image, ax, name)
            picture.label(axes)

            win = QWidget()
            win.setWindowTitle(f"{os.path.basename(self.current_filename)} — Original and cleaned")
            fit_to_screen(win, 1100, 520)
            layout = dialog_layout(win)
            canvas = FigureCanvasQTAgg(fig)
            layout.addWidget(canvas, 1)
            foot = QHBoxLayout()
            foot.addWidget(figure_toolbar(canvas, win), 1, Qt.AlignVCenter)
            box, _ = button_bar(secondary=("Close", win.close))
            foot.addWidget(box)
            layout.addLayout(foot)
            follow_theme(win, fig, canvas)
            self.canvas.show_popup(win)
