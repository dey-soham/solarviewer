"""
Opening dynamic spectra in the viewer: local and server files, their
images, time and frequency axes, and the metadata window.
"""

import contextlib
import logging
import os
import gc
import json
import posixpath
import re
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
from typing import NamedTuple
import numpy as np
from astropy.io import fits
from PyQt5.QtWidgets import QActionGroup, QDialog
from PyQt5.QtCore import QSettings

from ..processing.fits_io import COMING, mend_header, what_is_wrong
from ..processing.workers import DAMAGED
from ..ui.activity import begin_activity, track_thread
from ..ui.background import Cancelled, on_thread, wait_for
from ..ui.busy import busy
from ..ui.errors import ask
from ..ui.geometry import bring_forward
from ..ui.messages import THE_PAGE, fault
from ..ui.open_image import choose_image
from ..ui.recent_files import (
    forget_spectrum,
    in_own_cache,
    keep_picture,
    last_image_folder,
    recent_spectra,
    remember_spectrum,
)
from ..utils.own_process import own_environment
from ..utils.reasons import because, capital, clause, ended, together, why_failed
from ..utils.sizes import progress_text, size_text
from ..utils.words import told_path
from .spectra_common import _RemoteRead, _local_block_stats, read_view

logger = logging.getLogger(__name__)

STOPS_WITHIN_S = 5  # as the window closes, all that is being read for it


class _NoDataImage:
    """An image whose NODATA samples (the header's value for a missing
    sample, as e-CALLISTO and Yamagawa files mark their gaps) read as NaN.
    Reads are float32 copies of the array (memory-mapped or not)."""

    def __init__(self, data, nodata):
        self._data = data
        self._nodata = float(nodata)
        self.shape, self.ndim, self.size = data.shape, data.ndim, data.size
        self.dtype = np.dtype(np.float32)

    def __getitem__(self, key):
        x = np.array(self._data[key], dtype=np.float32)
        x[x == self._nodata] = np.nan
        return x


class _InOrder:
    """An image whose rows or columns the file does not list in the order of
    their times or frequencies (a band after a higher one, pieces put
    together that overlap), read in that order. ``rows`` and ``columns``:
    the file's, as they follow each other; None where they do already."""

    def __init__(self, data, rows, columns):
        self._data, self._orders = data, (rows, columns)
        self.shape, self.ndim, self.size, self.dtype = data.shape, data.ndim, data.size, data.dtype

    def __getitem__(self, key):
        rows, columns = (part if order is None else order[part] for part, order in zip(key, self._orders))
        if isinstance(rows, np.ndarray) and isinstance(columns, np.ndarray):
            return self._data[np.ix_(rows, columns)]
        return self._data[rows, columns]


def in_order(image, time_dim, orders):
    """``image`` with its time samples and its channels in the ``orders``
    (of the one, of the other) that ``order_of`` gave."""
    if orders[0] is None and orders[1] is None:
        return image
    return _InOrder(image, *(orders if time_dim == 0 else orders[::-1]))


def order_of(values, either_way=False):
    """The order in which ``values`` rise; None when the file has them so
    (or falling, if ``either_way`` will do)."""
    steps = np.diff(values)
    if (steps >= 0).all() or (either_way and (steps <= 0).all()):
        return None
    return np.argsort(values, kind="stable")


def times_of_each(times):
    """``times`` (seconds) with one of its own for each sample: one that has
    none (NaN), or that of the sample before (a file may give them to the
    second only), follows that by as much as samples do here, or by less
    where the next is nearer. None if they tell one instant at the most."""
    times = np.asarray(times, dtype=np.float64)
    given = np.flatnonzero(np.isfinite(times))
    given = given[np.r_[True, np.diff(times[given]) != 0][: len(given)]]
    if len(given) == len(times):
        return times
    if len(given) < 2:
        return None
    steps = np.diff(times[given]) / np.diff(given)
    usual = np.median(np.abs(steps))
    step = np.sign(np.median(steps)) * np.r_[np.minimum(np.abs(steps), usual), usual]
    rows = np.arange(len(times))
    before = np.maximum(np.searchsorted(given, rows, "right") - 1, 0)  # the time given that each follows
    return times[given[before]] + (rows - given[before]) * step[before]


class Plane(NamedTuple):
    """One plane of an image cube in the file, e.g. a Stokes parameter."""

    hdu: int
    number: int


_STOKES = {
    1: "I", 2: "Q", 3: "U", 4: "V", -1: "RR", -2: "LL", -3: "RL", -4: "LR", -5: "XX", -6: "YY", -7: "XY", -8: "YX",
}


def plane_name(header, axis, number):
    """What plane ``number`` along FITS axis ``axis`` of a cube is: the
    Stokes parameter the axis gives, else its number, from 1."""
    if "STOKES" in str(header.get(f"CTYPE{axis}", "")).upper():
        first, step = header.get(f"CRVAL{axis}", 1), header.get(f"CDELT{axis}", 1)
        code = first + (number + 1 - header.get(f"CRPIX{axis}", 1)) * step
        if code in _STOKES:
            return f"Stokes {_STOKES[code]}"
    return f"Plane {number + 1}"


# The axes of the sky and of the Sun, by their names: RA---SIN, HPLN-TAN, SOLAR_X...
_OF_THE_SKY = re.compile(r"RA(-|$)|DEC|[A-Z](LON|LAT)|(HP|HG|HE|HC|CR)L[NT]|SOLAR", re.IGNORECASE)


def is_of_the_sky(path):
    """Whether the image that the FITS file ``path`` begins with has axes on the
    sky. (A spectrum may tell its axes in tables, or not at all.)"""
    with fits.open(path, memmap=True, lazy_load_hdus=True) as hdul:
        for hdu in hdul:
            if hdu.is_image and hdu.header.get("NAXIS", 0) >= 2:
                return all(_OF_THE_SKY.match(str(hdu.header.get(f"CTYPE{number}", "")).strip()) for number in (1, 2))
    return False


def open_local_spectrum(path):
    """The HDUs of the FITS file ``path``, memory-mapped (only what is
    shown is read), unless an image of its is scaled (BSCALE, BZERO or
    BLANK, as 16-bit e-CALLISTO and Yamagawa files are): astropy cannot
    map those, so the file is read whole."""
    hdul = fits.open(path, memmap=True)
    for hdu in hdul:
        header = hdu.header
        if getattr(hdu, "is_image", False) and (
            header.get("BSCALE", 1) != 1
            or header.get("BZERO", 0) != 0
            or "BLANK" in header
        ):
            hdul.close()
            return fits.open(path, memmap=False)
    return hdul


_SECONDS_PER = {
    "d": 86400.0, "day": 86400.0, "days": 86400.0, "h": 3600.0, "hr": 3600.0, "hour": 3600.0, "hours": 3600.0,
    "min": 60.0, "minute": 60.0, "minutes": 60.0, "ms": 1e-3, "msec": 1e-3, "us": 1e-6, "ns": 1e-9,
}
_SECOND_NAMES = ("s", "sec", "second", "seconds")


_MHZ_PER = {"hz": 1e-6, "khz": 1e-3, "mhz": 1.0, "ghz": 1e3}

# A table's column of frequencies, its unit in its name or not: FREQ_MHz,
# FREQ, FREQUENCY, "Frequency [MHz]"
_FREQUENCY_COLUMN = re.compile(r"^FREQ(S|UENCY|UENCIES)?[ _]*[\[(]?([KMG]?HZ)?[\])]?$", re.IGNORECASE)


def frequencies_in_mhz(values, *said):
    """(``values`` in MHz, the unit assumed). ``said``: where the file may
    give their unit, the first that does counts: a unit (CUNIT, TUNIT) or a
    name that holds it ("Frequency [MHz]", "FREQ_MHz"). When none does,
    FITS means Hz, but e-CALLISTO and others write MHz: values that would be
    100 GHz and more in MHz are taken as Hz, the rest as MHz, and the unit
    taken is returned (None when the file gives it)."""
    values = np.asarray(values, dtype=np.float64)
    for text in said:
        found = re.search(r"(?<![A-Z])[KMG]?HZ(?![A-Z])", str(text or "").upper())
        if found:
            return values * _MHZ_PER[found.group().lower()], None
    known = np.abs(values[np.isfinite(values)])
    unit = "Hz" if known.size and known.max() >= 1e5 else "MHz"
    return values * _MHZ_PER[unit.lower()], unit


def observation_start(header):
    """DATE-OBS as an astropy Time, completed by TIME-OBS when DATE-OBS is
    the date alone (as e-CALLISTO and Yamagawa files write them), or None.
    Returns (time, whether it is a date only)."""
    from astropy.time import Time as AstroTime

    date_obs = header.get("DATE-OBS")
    if not date_obs:
        return None, True
    text = str(date_obs).strip().replace("/", "-")
    date_only = "T" not in text and " " not in text
    if date_only and header.get("TIME-OBS"):
        text += "T" + str(header["TIME-OBS"]).strip()
        date_only = False
    try:
        return AstroTime(text, scale="utc"), date_only
    except Exception:
        return None, True


def axes_from_header(header, naxis1, naxis2):
    """(time axis in MJD seconds, frequency axis in MHz, the frequencies'
    unit if it had to be assumed) of a spectrum described by its header's
    CTYPE, CRVAL, CDELT, CRPIX and CUNIT (either axis None if the header
    does not describe it).

    A CRPIX of 0 is taken as 0-based (pixel 0 at CRVAL: e-CALLISTO and
    Yamagawa files). A time CRVAL is Unix seconds, a JD or an MJD in days,
    or seconds: of the day of DATE-OBS (the instant TIME-OBS or DATE-OBS
    itself names, when it equals it) or from DATE-OBS.
    """
    time_axis = freq_axis = assumed = None
    for ax_idx, naxis in ((1, naxis1), (2, naxis2)):
        ctype = str(header.get(f"CTYPE{ax_idx}", "")).upper()
        cunit = str(header.get(f"CUNIT{ax_idx}", "")).strip().lower()
        crval = float(header.get(f"CRVAL{ax_idx}", 0))
        cdelt = float(header.get(f"CDELT{ax_idx}", 1))
        crpix = float(header.get(f"CRPIX{ax_idx}", 1))
        offsets = np.arange(naxis) - (crpix - 1 if crpix != 0 else 0)
        if "FREQ" in ctype:
            freq_axis, assumed = frequencies_in_mhz(crval + offsets * cdelt, cunit, ctype)
        elif "TIME" in ctype:
            per_second = _SECONDS_PER.get(cunit, 1.0)
            in_seconds = cunit in _SECOND_NAMES
            start, date_only = observation_start(header)
            if crval > 1000000000:
                from astropy.time import Time as AstroTime

                ref_s = AstroTime(crval, format="unix").mjd * 86400.0
            elif crval > 2400000.5 and not in_seconds:
                ref_s = (crval - 2400000.5) * 86400.0
            elif (
                30000 < crval < 100000
                and not in_seconds
                and (start is None or abs(crval - start.mjd) < 1.5)
            ):
                ref_s = crval * 86400.0
            elif start is None:
                ref_s = crval * per_second
            else:
                start_s = start.mjd * 86400.0
                day_s = np.floor(start.mjd) * 86400.0
                crval_s = crval * per_second
                if abs(day_s + crval_s - start_s) <= max(1.0, abs(cdelt) * per_second):
                    ref_s = start_s  # the seconds of the day DATE-OBS/TIME-OBS name
                else:
                    ref_s = (day_s if date_only else start_s) + crval_s
            time_axis = ref_s + offsets * cdelt * per_second
    return time_axis, freq_axis, assumed


class NotASpectrum(ValueError):
    """Why a readable file cannot be shown as a dynamic spectrum, in words
    for the user."""


def why_not_opened(name, error, wrong=("", "")):
    """What to tell the user when the file ``name`` could not be opened. ``wrong`` is what
    its bytes tell of that, and what to do about it (what_is_wrong)."""
    why, advice = wrong
    if why:
        return together(ended(because(f"{name} could not be opened", clause(why))), advice)
    if isinstance(error, NotASpectrum):
        return f"{name} cannot be shown as a dynamic spectrum: {error}."
    if isinstance(error, IsADirectoryError):
        return f"{name} is a folder. Choose a FITS file in it."
    if isinstance(error, OSError) and ("SIMPLE" in str(error) or "corrupt FITS" in str(error)):
        return f"{name} could not be opened: {clause(DAMAGED)}."
    if isinstance(error, OSError) and error.errno:
        return f"{name} could not be opened: {why_failed(error)}."
    return f"{name} could not be opened: it may be damaged, or cut short."


class SpectraFilesMixin:
    """Opens files (local or on a server) and reads their axes and metadata.

    Mixed into :class:`MainWindow`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``LARGE_FILE``, ``TITLE``, ``_NOISE_NAMES``, ``_active_tool``,
    ``_all_headers``, ``_bandpass_scope``, ``_cache_page``,
    ``_cached_bandpass_profile``, ``_channel_count``, ``_choose_pan``,
    ``_completeLoad``, ``_current_page``, ``_data_cache``, ``_display_data``,
    ``_draw_strip``, ``_fill_job``, ``_follow_image``, ``_forget_edits``,
    ``_forget_measurements``, ``_forget_ranges``, ``_full_freq_axis``,
    ``_full_lowres_data``, ``_full_time_axis``, ``_get_slice_data``,
    ``_global_masked_freq_indices``, ``_goto_time``, ``_image_index``,
    ``_images``, ``_is_bandpass_enabled``, ``_is_large_file``, ``_keeps``,
    ``_lowres_skip``, ``_maps_timer``, ``_masks``, ``_metadata_dialog``,
    ``_nav_mode``, ``_orders``, ``_original_data``, ``_overview_job``,
    ``_page_origin``, ``_page_read``, ``_pending_page``, ``_previewing``,
    ``_range``, ``_range_agreed``, ``_redisplay``, ``_remote``,
    ``_remote_files``, ``_remote_reads``, ``_restore_masks``, ``_rfi_job``,
    ``_scale_chosen``, ``_scale_open``, ``_select_region``,
    ``_shown_raw``, ``_spectrum_index``, ``_strip_peaks``, ``_strip_times``,
    ``_time_dim``, ``_total_pages``, ``_updateNavigationStats``,
    ``_update_mask_summary``, ``_update_status_summary``, ``_working``,
    ``canvas``, ``current_filename``, ``emptyCanvas``, ``gotoEdit``, ``hdul``,
    ``imageMenu``, ``levels``, ``link``, ``loadSlice``, ``logger``, ``minimap``,
    ``navModeCombo``, ``openField``, ``overviewAct``, ``toolActs``,
    ``updateHoverInfo``
    """

    @staticmethod
    def _image_data(hdu, index):
        """Image ``index`` of the file as 2-D (axes of length 1 before the
        last two dropped), or None: that of ``hdu``, or a Plane of its cube."""
        if index != 0 and not getattr(hdu, "is_image", True):
            return None  # a table
        data = hdu.data
        if data is None or getattr(data, "ndim", 0) < 2:
            return None
        while data.ndim > 2 and 1 in data.shape[:-2]:
            data = data[(slice(None),) * data.shape.index(1) + (0,)]
        if isinstance(index, Plane) and data.ndim == 3:
            data = data[index.number]
        if data.ndim != 2:
            return None
        nodata = hdu.header.get("NODATA")
        if nodata is not None and isinstance(data, np.ndarray):
            try:
                return _NoDataImage(data, nodata)
            except (TypeError, ValueError):
                pass
        return data

    def _images_in(self, hdul):
        """[(index, name, data)] of the file's 2-D images: an HDU's own
        (index: its number), or the planes of its cube (a Plane each)."""
        images = []
        for i, hdu in enumerate(hdul):
            data = self._image_data(hdu, i)
            if data is not None:
                images.append((i, hdu.name or f"HDU {i}", data))
                continue
            shape = hdu.shape if getattr(hdu, "is_image", False) else ()
            stacked = [axis for axis, n in enumerate(shape[:-2]) if n > 1]
            for number in range(shape[stacked[0]] if len(stacked) == 1 else 0):
                plane = Plane(i, number)
                name = plane_name(hdu.header, len(shape) - stacked[0], number)
                images.append((plane, name, self._image_data(hdu, plane)))
        return images

    def _header_of(self, index, hdul=None):
        """The header of image ``index`` (of the open file, or of ``hdul``),
        with the primary header's cards it lacks (e.g. DATE-OBS, when the
        image is in an extension)."""
        hdul = self.hdul if hdul is None else hdul
        if isinstance(index, Plane):
            index = index.hdu
        header = hdul[index].header
        if index == 0:
            return header
        header = header.copy()
        for card in hdul[0].header.cards:
            if card.keyword and card.keyword not in header and card.keyword not in (
                "SIMPLE", "BITPIX", "NAXIS", "EXTEND", "COMMENT", "HISTORY",
            ):
                header.append(card)
        return header

    def _image(self, index=None, time_dim=None):
        """The image shown: the spectrum, or another of the file's images of
        the same shape (View > Data shown), e.g. a noise image; or ``index``.
        Its time samples (along ``time_dim``) and channels in order."""
        index = self._image_index if index is None else index
        image = self._image_data(self.hdul[index.hdu if isinstance(index, Plane) else index], index)
        return in_order(image, self._time_dim if time_dim is None else time_dim, self._orders)

    def _fill_image_menu(self):
        """View > Data shown: the file's images that can be shown in place of
        the spectrum (``_images``: those of its shape)."""
        self.imageMenu.clear()
        group = QActionGroup(self.imageMenu)
        for i, name in self._images:
            act = self.imageMenu.addAction(self._image_label(i, name))
            act.setCheckable(True)
            act.setChecked(i == self._image_index)
            act.triggered.connect(lambda _=False, i=i: self.showImage(i))
            group.addAction(act)

    def _check_shown_image(self):
        """View > Data shown ticks the image shown (not one that failed)."""
        for act, (i, _) in zip(self.imageMenu.actions(), self._images):
            act.setChecked(i == self._image_index)

    def _image_name(self):
        """The name in the file of the image shown, when it is one of several
        and not the spectrum itself ("STDDEV", "Stokes V"); else ""."""
        index = self._image_index
        if index == self._spectrum_index and not isinstance(index, Plane):
            return ""
        return str(dict(self._images).get(index, ""))

    def _image_label(self, index, name):
        """How View > Data shown names the file's image ``index``."""
        if index == self._spectrum_index and not isinstance(index, Plane):
            return "Dynamic spectrum"
        if str(name).upper() in self._NOISE_NAMES:
            return f"Noise per pixel ({name})"
        return str(name)

    def showImage(self, index):
        """Show the file's image of HDU ``index`` instead (same page)."""
        if index == self._image_index or not self.hdul:
            return
        name = dict(self._images).get(index, "")
        shown = self._image_label(index, name)
        try:
            view = self._read_view(f"Reading {shown}…", self._image(index))
            self._image_index = index
            self._stop_remote_reads()
            self._data_cache.clear()
            self._cached_bandpass_profile = None
            with busy(f"Showing {shown}…", self):
                self._show_view(view)
        except Exception as e:
            self._check_shown_image()
            self._could_not(f"The file's image {name} could not be read", e, lambda: self.showImage(index))
            return
        self.statusBar().showMessage(f"{shown} is shown", 5000)

    def _read_view(self, label, image, time_dim=None):
        """``read_view`` of ``image`` (all of it in Full Spectrum mode) off
        the GUI thread; nothing on show changes."""
        time_dim = self._time_dim if time_dim is None else time_dim
        total, whole = len(self._full_time_axis), self._nav_mode == "Full"
        if self._remote:
            label = label.replace("…", " from the server…")
        return self._server_work(label, lambda *_: read_view(image, time_dim, total, whole))

    def _show_view(self, view, choose_mode=False):
        """Show what ``read_view`` read of the image shown (_image): the
        current page, or all of it; on opening (``choose_mode``) Windowed
        or Full by the file's size, from the first page."""
        skip, overview, whole = view
        self._show_overview(skip, overview)

        # Initialize Navigation
        if choose_mode:
            self._nav_mode = "Windowed" if self._is_large_file else "Full"
            self.navModeCombo.blockSignals(True)
            self.navModeCombo.setCurrentText(
                "Windowed" if self._is_large_file else "Full Spectrum"
            )
            self.navModeCombo.blockSignals(False)
            self._current_page = 0
            self._page_origin = 0
        self._updateNavigationStats()

        if self._nav_mode != "Full":
            self.loadSlice()  # Initial load (a page, or the time range)
        else:
            # Use centralized display logic to honor persistent toggles (Bandpass, etc.)
            self._display_data(whole, self._full_time_axis, self._full_freq_axis)

    def _every_sample_wanted(self):
        """Whether the overview is also built from every sample (a burst
        shorter than a block then shows in the strip): always for a local
        file; for one on a server, where it means reading all of it, only
        if that is chosen (View > Strip of the whole file)."""
        return self._remote is None or self.overviewAct.isChecked()

    def _show_overview(self, skip, overview):
        """The whole file at low resolution (every ``skip``-th time sample,
        as read by ``read_view``), for the strip, the preview of a page
        being read and the file's bandpass; then, in the background, from
        every sample."""
        self._lowres_skip = skip
        self._full_lowres_data, self._strip_peaks = overview, None

        self.minimap.set_full_data(self._strip_times().columns(overview, skip).T, self._full_freq_axis)
        # Then, in the background, from every sample (a burst shorter than
        # a block shows in the strip, as its maximum)
        self._overview_exact = False
        if self._every_sample_wanted():
            self._start_overview_stats()

    def onOverviewToggled(self, on):
        """View > Strip of the whole file > Every sample of a server's file:
        remembered; for a file open on a server, started now, or stopped (the
        strip is then of every few-th sample again)."""
        QSettings("SolarViewer", "DynamicSpectrumViewer").setValue("overview_remote", on)
        if not self.hdul or self._remote is None:
            return
        if on:
            self._start_overview_stats()
            return
        self._stop_overview()
        if getattr(self, "_overview_exact", False):
            image, time_dim, total = self._image(), self._time_dim, len(self._full_time_axis)
            try:
                skip, overview, _ = self._server_work(
                    "Reading the strip from the server…",
                    lambda *_: read_view(image, time_dim, total, False),
                )
            except Exception as e:
                self._could_not("The strip of the whole file could not be read", e, lambda: self.onOverviewToggled(False))
                return
            self._show_overview(skip, overview)
            self._draw_strip()
            self._updateNavigationStats()
            if self._is_bandpass_enabled and self._bandpass_scope == "file":
                self._redisplay()

    @staticmethod
    def _guess_time_dim(data, header, nt):
        """Which axis of the image (numpy order) is time: the one as long
        as the time axis (``nt`` samples); for a square image the header's
        (CTYPE), else the rows (View > Swap time and frequency corrects it)."""
        if data.shape[0] != data.shape[1]:
            return 0 if data.shape[0] == nt else 1
        # numpy axis 0 is FITS axis 2, axis 1 is FITS axis 1
        ctype1 = str(header.get("CTYPE1", "")).upper()
        ctype2 = str(header.get("CTYPE2", "")).upper()
        if "TIME" in ctype1 or "FREQ" in ctype2:
            return 1
        return 0

    def swapTimeAndFrequency(self):
        """Take the image's other axis as time (square images the header
        doesn't describe; of others the lengths say it)."""
        time_dim = 1 - self._time_dim
        data = self._image(time_dim=time_dim) if self.hdul else None
        if data is None or data.shape[0] != data.shape[1]:
            return
        try:
            view = self._read_view("Reading the image…", data, time_dim)
            self._time_dim = time_dim
            self._stop_remote_reads()
            self._data_cache.clear()
            self._cached_bandpass_profile = None
            with busy("Showing the image…", self):
                self._show_view(view)
        except Exception as e:
            self._could_not("Time could not be swapped with frequency", e, self.swapTimeAndFrequency)
            return
        self.statusBar().showMessage(
            f"Time is now along the image's {'rows' if self._time_dim == 0 else 'columns'}", 5000
        )

    def _start_overview_stats(self):
        """Compute the overview from every sample in the background: each
        block of _lowres_skip time samples gives its mean (for the quick
        preview and file medians) and maximum (for the overview strip).
        Local files are read here; files on a server, on the server."""
        self._stop_overview()
        skip = self._lowres_skip
        if skip <= 1:
            return  # the overview has every sample already
        image, time_dim, remote = self._image(), self._time_dim, self._remote is not None

        def work():
            if remote:
                return image.block_stats(time_dim, skip)
            return _local_block_stats(image, time_dim, skip)

        job = _RemoteRead(work)
        job.task = track_thread(job, "Reading every sample for the strip…", self, stop=self._stop_strip)
        self._overview_job = job
        hdul, index = self.hdul, self._image_index

        def current():
            return job is self._overview_job and hdul is self.hdul and index == self._image_index

        def progress(done, total):
            if current() and total:
                job.task.update(done=100 * done // total, total=100)

        def done(result):
            if not current():
                return
            self._overview_job = None
            self._overview_exact = True
            mean, peak = result
            if mean.shape != self._full_lowres_data.shape:
                return
            self._full_lowres_data = np.ascontiguousarray(mean, dtype=np.float32)
            self._strip_peaks = np.ascontiguousarray(peak, dtype=np.float32)
            self._cached_bandpass_profile = None
            self.minimap.set_full_data(self._strip_times().columns(self._strip_peaks, skip).T, self._full_freq_axis)
            self._draw_strip()
            self._updateNavigationStats()
            if self._is_bandpass_enabled and self._bandpass_scope == "file":
                self._redisplay()

        def failed(message):
            if current():
                self._overview_job = None
                logger.info(f"Overview from every k-th sample only: {message}")
                self.statusBar().showMessage(
                    f"{ended(because('Not every sample could be read for the strip', message))} "
                    f"It has one in {skip:,}, so short bursts may be missing", 8000
                )

        job.progress.connect(progress)
        job.done.connect(done)
        job.failed.connect(failed)
        job.finished.connect(job.deleteLater)
        job.start()

    def _table_time_axis(self, hdu):
        """MJD seconds from a TIME_AXIS table (TIME_MJD, and UTC strings).

        Older files from make_dynamic_spectra stored TIME_MJD in single
        precision (values ~5.6 minutes apart) and UTC to the second: their
        times come from the UTC column, fitted to a straight line when the
        samples are evenly spaced (sub-second cadences).
        """
        mjd = np.asarray(hdu.data["TIME_MJD"])
        names = [n.upper() for n in hdu.columns.names]
        if mjd.dtype.itemsize >= 8 or "UTC" not in names:
            return mjd.astype(np.float64) * 86400.0
        try:
            from astropy.time import Time as AstroTime

            utc = np.char.rstrip(np.char.strip(np.asarray(hdu.data["UTC"]).astype(str)), ".")
            seconds = AstroTime(utc, format="iso", scale="utc").mjd * 86400.0
            if max(len(u) for u in utc) <= 19:
                # Cut to whole seconds (not rounded): 0.5 s early on average
                seconds += 0.5
        except Exception as e:
            logger.warning(f"UTC column not read ({e}); times are single precision")
            return mjd.astype(np.float64) * 86400.0
        if len(seconds) > 2:
            index = np.arange(len(seconds))
            fit = np.polyval(np.polyfit(index, seconds - seconds[0], 1), index) + seconds[0]
            if np.max(np.abs(fit - seconds)) < 1.0:  # even spacing
                seconds = fit
        logger.info("Times read from the UTC column (TIME_MJD is single precision)")
        return seconds

    def _interpret_time_column(self, t_raw, header, unit=None):
        """Interpret a raw TIME column from a FITS binary table (None if it
        holds no time), in the ``unit`` it gives (TUNIT)."""
        if t_raw.dtype.kind in "SU":  # (written out: 2023-02-25T13:00:00)
            from astropy.time import Time as AstroTime

            try:
                return AstroTime(np.char.strip(t_raw), scale="utc").mjd * 86400.0
            except ValueError:
                raise NotASpectrum(f"its first time, {t_raw[0]}, is not written as a date and time") from None
        if not np.isfinite(t_raw).any():
            return None
        per_second = _SECONDS_PER.get(str(unit or "").strip().lower(), 1.0)
        if per_second < 86400.0:  # (days may be a date, below)
            t_raw, per_second = t_raw * per_second, 1.0
        t_first = float(t_raw[np.isfinite(t_raw)][0])

        # Each candidate: (label, conversion_func producing MJD-seconds)
        candidates = [
            ("MJD",
             lambda t: t * 86400.0),
            ("Unix epoch days",
             lambda t: (t + 40587.0) * 86400.0),
            ("Unix seconds",
             lambda t: (t / 86400.0 + 40587.0) * 86400.0),
            ("Proleptic Gregorian day",
             lambda t: (t - 678576.0) * 86400.0),
        ]

        # --- Try to validate against DATE-OBS ---
        date_obs_str = header.get("DATE-OBS", None)
        if date_obs_str:
            try:
                from astropy.time import Time as AstroTime

                ref = AstroTime(date_obs_str.replace("/", "-"))
                ref_mjd = ref.mjd  # e.g. 59764.0 for 2022-07-04

                best = None
                best_diff = float("inf")
                for label, func in candidates:
                    try:
                        mjd_sec = func(t_first)
                        candidate_mjd = mjd_sec / 86400.0
                        diff = abs(candidate_mjd - ref_mjd)
                        if diff < best_diff:
                            best_diff = diff
                            best = (label, func)
                    except Exception:
                        continue

                if best is not None and best_diff < 1.5:
                    logger.info(
                        f"TIME column interpreted as '{best[0]}' "
                        f"(delta={best_diff:.4f}d from DATE-OBS)"
                    )
                    return best[1](t_raw)

                logger.warning(
                    f"No TIME interpretation matched DATE-OBS "
                    f"(best delta={best_diff:.1f}d); using range fallback"
                )
            except Exception as e:
                logger.warning(f"DATE-OBS validation failed ({e}); using range fallback")

        # Not a date, with a date to go by: seconds of that day, or from that
        # start (e-CALLISTO's TIME column)
        start, date_only = observation_start(header)
        seconds, first_s = t_raw * per_second, t_first * per_second
        if start is not None and 0 <= first_s < 1.5 * 86400:
            start_s = start.mjd * 86400.0
            day_s = np.floor(start.mjd) * 86400.0
            if abs(day_s + first_s - start_s) <= 1.0:
                return day_s + seconds
            return (day_s if date_only else start_s) + seconds

        # --- Fallback: range-based heuristic ---
        if 600000 < t_first < 800000:
            return (t_raw - 678576.0) * 86400.0
        elif t_first > 1000000000:
            return (t_raw / 86400.0 + 40587.0) * 86400.0
        elif 30000 < t_first < 100000:
            return t_raw * 86400.0
        elif 10000 < t_first < 30000:
            return (t_raw + 40587.0) * 86400.0
        else:
            return seconds

    def openFile(self, fileName=None, remote=None):
        """Open a FITS file; asks which if no path is given (False, as a command
        of a menu gives, is none). With ``remote`` (a RemoteFits), the file is on
        a server and ``fileName`` names it."""
        if not fileName:
            fileName = choose_image(self, "Open dynamic spectrum", self._open_folder(), "Open")
        if not fileName:
            return
        if remote is None and self._is_an_image(fileName):
            return

        # (a read is waited for in a local event loop: _on_link_message waits)
        self._working += 1
        try:
            self._open(fileName, remote)
        finally:
            self._working -= 1

    def _is_an_image(self, path):
        """Whether ``path`` is an image of the Sun: that belongs in SolarViewer,
        which shows it in a tab; run without it, this window offers to start it."""
        from ..processing.fits_io import IMAGE, fits_kind, is_casa_image

        if not (is_casa_image(path) if os.path.isdir(path) else fits_kind(path) == IMAGE and is_of_the_sky(path)):
            return False
        name = os.path.basename(path.rstrip("/"))
        if self.link.send({"open_image": path}):
            self.statusBar().showMessage(f"{name} is an image, so SolarViewer shows it", 8000)
        else:
            self.banner.say(
                f"{name} is an image of the Sun, not a dynamic spectrum. SolarViewer's main window shows it.", "info",
                ("Open it there", lambda: self._start_solarviewer(path)),
            )
        return True

    def _start_solarviewer(self, path):
        """The main window, with the image ``path``."""
        try:
            subprocess.Popen(
                [sys.executable, "-m", "solar_radio_image_viewer.main", path],
                start_new_session=True, env=own_environment(), cwd=os.path.expanduser("~"),
            )
        except OSError as e:
            self._could_not("SolarViewer could not be started", e, lambda: self._start_solarviewer(path))
            return
        self.statusBar().showMessage("SolarViewer is starting", 8000)

    def _could_not(self, what, error, again=None):
        """Say over the spectrum ``what`` ("The strip could not be read"), and why,
        until it is closed; ``again`` tries it once more. (Stopped by the user: the
        status line says so.)"""
        if type(error).__name__ == "Cancelled":
            self.statusBar().showMessage(f"Stopped: {clause(what).replace('could not be', 'was not')}", 5000)
            return
        logger.error(f"{what}: {error}")
        fault(self, what, error, ("Try again", again) if again else None)

    def _folder_here(self):
        """The folder of the spectrum shown, "" for one on a server: also of
        a whole copy of that, which is in the application's own cache."""
        path = self.current_filename
        here = path and self._remote is None and not in_own_cache(path)
        return os.path.dirname(os.path.abspath(path)) if here else ""

    def _open_folder(self):
        """Where the Open dialog starts: the folder of the spectrum shown,
        else of the last one opened, else of the last image."""
        lately = recent_spectra()
        return self._folder_here() or (os.path.dirname(lately[0]) if lately else last_image_folder())

    def _open(self, fileName, remote):
        """Read the file off the GUI thread (a file that can't be read, or
        Stop, leaves the one shown, its masks and its undo history as they
        are), then show it. Raises NotSliceable for one on a server that
        only a whole copy will show."""
        from ..remote.remote_fits import NotSliceable

        shown = os.path.basename(fileName.rstrip("/"))
        opened, wrong = [], ["", ""]

        def read(progress, cancelled):
            try:
                hdul = remote.hdul if remote else open_local_spectrum(fileName)
                opened.append(hdul)
                result = self._read_file(hdul, progress)
                if cancelled():
                    raise Cancelled()
            except BaseException as e:
                for one in opened:
                    one.close()
                if remote is None and not isinstance(e, Cancelled):
                    wrong[:] = what_is_wrong(fileName)
                raise
            return hdul, result

        label = f"Reading {shown} from the server…" if remote else f"Opening {shown}…"
        try:
            hdul, file = self._server_work(label, read)
        except NotSliceable:
            raise
        except Exception as e:
            self._name_window()  # (the path of what is shown again)
            if type(e).__name__ == "Cancelled":
                self.statusBar().showMessage(f"Stopped: {shown} was not opened", 5000)
                return
            logger.error(f"Could not open {fileName}: {e}")
            if not opened and remote is None:
                forget_spectrum(fileName)
                self.emptyCanvas.refresh()
            gone = remote is None and isinstance(e, FileNotFoundError)
            again = "Try again", lambda: self.openFile(fileName)
            self.banner.say(
                f"There is no {told_path(fileName)}" if gone else why_not_opened(shown, e, wrong), "error",
                again if COMING in wrong[0] else ("Open another…", self.openFile),
            )
            return

        try:
            with busy(f"Showing {shown}…", self):
                self._show_file(fileName, remote, hdul, file)
        except Exception as e:
            logger.exception(f"Could not show {fileName}")
            # (part shown: nothing of it, or of the file before, is kept)
            self._close_file()
            fault(self, f"{shown} was read, but it could not be shown", e, ("Open another…", self.openFile))

    def _read_file(self, hdul, progress):
        """All that showing the file ``hdul`` takes from it. Runs off the GUI
        thread, so it sets nothing on the window and touches no widget;
        ``progress(stage=...)`` says what it is reading. (Memory-mapped or
        not, an image's data is read or mapped once, here.)"""
        for hdu in hdul:
            mend_header(hdu.header)
        progress(stage="Finding the spectrum…")
        # The spectrum: the first 2-D image, primary or extension, or the
        # first plane of a cube; those of its shape can be shown in its place
        images = self._images_in(hdul)
        if not images:
            raise NotASpectrum("it has no 2-D image")
        spectrum, _, data_ref = images[0]
        images = [(i, name) for i, name, data in images if data.shape == data_ref.shape]
        header = self._header_of(spectrum, hdul)

        # (by the values it holds: a long file of few channels is small)
        is_large = data_ref.size > self.LARGE_FILE

        progress(stage="Reading the time and frequency axes…")
        time_axis, freq_axis, assumed_unit = self._read_axes(hdul, header, data_ref)
        times_given = time_axis
        time_axis = None if times_given is None else times_of_each(times_given)
        if time_axis is None:
            raise NotASpectrum(
                "it does not give its times (a TIME_AXIS table, a TIME column or a time axis in the header)"
            )
        nt = len(time_axis)
        if nt not in data_ref.shape:
            raise NotASpectrum(
                f"it gives {nt:,} times, but its image has {data_ref.shape[0]:,} × {data_ref.shape[1]:,} samples"
            )
        time_dim = self._guess_time_dim(data_ref, header, nt)
        nf = data_ref.shape[1 - time_dim]
        notes = []  # what the user should know of how it was read
        without = np.count_nonzero(time_axis != times_given)
        if without:
            notes.append(f"{without:,} of its {nt:,} samples have no time of their own: spread between the others")
        if freq_axis is None:
            notes.append("it gives no frequencies, so its channels are numbered")
        elif len(freq_axis) != nf or not np.isfinite(freq_axis).all() or (nf > 1 and np.ptp(freq_axis) == 0):
            notes.append(f"its frequencies do not fit its {nf:,} channels, so these are numbered")
            freq_axis = None
        elif assumed_unit:
            notes.append(f"its frequencies have no unit: taken as {assumed_unit}")

        # Whatever is looked up by its time or its frequency (the rows of a
        # mask, of a page) relies on the samples being in their order
        orders = order_of(time_axis), None if freq_axis is None else order_of(freq_axis, either_way=True)
        if any(order is not None for order in orders):
            if hasattr(data_ref, "min_step"):  # (on a server, where only slices of it can be read)
                from ..remote.remote_fits import NotSliceable

                raise NotSliceable("its samples are not in the order of their times and frequencies")
            data_ref = in_order(data_ref, time_dim, orders)
            if orders[0] is not None:
                time_axis = times_of_each(time_axis[orders[0]])
            if orders[1] is not None:
                freq_axis = freq_axis[orders[1]]

        progress(stage="Reading the spectrum…")
        return SimpleNamespace(
            spectrum=spectrum,
            images=images,
            headers=[(hdu.name if hdu.name else f"HDU {i}", hdu.header) for i, hdu in enumerate(hdul)],
            is_large=is_large,
            time_axis=time_axis,
            freq_axis=freq_axis,
            orders=orders,
            notes=notes,
            time_dim=time_dim,
            view=read_view(data_ref, time_dim, nt, not is_large),
        )

    def _read_axes(self, hdul, header, data_ref):
        """(time axis, frequency axis, the frequencies' unit if it had to be
        assumed) of the file: from its tables (TIME_AXIS and FREQ_AXIS
        first), else from its header; either axis None if neither has it."""
        time_axis = freq_axis = assumed = None
        ctypes = [str(header.get(f"CTYPE{i}", "")) for i in (1, 2)]
        named = next((c for c in ctypes if "FREQ" in c.upper()), "")  # ("Frequency [MHz]")

        tables = [hdu for hdu in hdul if getattr(hdu, "columns", None) is not None]
        for hdu in sorted(tables, key=lambda hdu: hdu.name.upper() not in ("TIME_AXIS", "FREQ_AXIS")):
            columns = {c.name.upper(): c for c in hdu.columns}
            if time_axis is None:
                if "TIME_MJD" in columns:
                    time_axis = self._table_time_axis(hdu)
                elif "TIME" in columns:
                    t_raw = np.array(hdu.data["TIME"].tolist()).flatten()
                    if len(t_raw) > 0:
                        time_axis = self._interpret_time_column(t_raw, header, columns["TIME"].unit)
            column = next((c for c in columns.values() if _FREQUENCY_COLUMN.match(c.name)), None)
            if column is not None and freq_axis is None:
                f_raw = np.array(hdu.data[column.name].tolist()).flatten()
                if len(f_raw) > 0:
                    freq_axis, assumed = frequencies_in_mhz(f_raw, column.unit, column.name, named)

        if time_axis is None or freq_axis is None:
            try:
                naxis1 = header.get(
                    "NAXIS1",
                    data_ref.shape[1] if len(data_ref.shape) > 1 else 0,
                )
                naxis2 = header.get("NAXIS2", data_ref.shape[0])
                header_time, header_freq, unit = axes_from_header(header, int(naxis1), int(naxis2))
                if time_axis is None:
                    time_axis = header_time
                if freq_axis is None:
                    freq_axis, assumed = header_freq, unit
            except Exception as wcs_err:
                logger.warning(f"Axis extraction error: {wcs_err}")
        return time_axis, freq_axis, assumed

    def _show_file(self, fileName, remote, hdul, file):
        """The file read by ``_read_file`` replaces the one shown."""
        self._stop_remote_reads()
        self._stop_overview()
        before, self.hdul = self.hdul, hdul
        logger.info(f"Opening FITS file: {fileName}")
        self.banner.hide()
        self.faults.hide()
        self.current_filename = fileName
        self._remote = remote
        self._spectrum_index = self._image_index = file.spectrum
        self._images = file.images
        self._all_headers = file.headers
        self._is_large_file = file.is_large
        self._full_time_axis = file.time_axis
        self._full_freq_axis = file.freq_axis
        self._time_dim = file.time_dim
        self._orders = file.orders
        if before is not None:
            before.close()

        # Nothing of the one before: what was read, marked, masked or
        # measured, nor its page (this file may be shorter) or its range
        self._data_cache.clear()
        self._cached_bandpass_profile = None
        self._goto_time = None
        self.gotoEdit.clear()
        self._range, self._range_agreed = None, 0
        self._current_page = self._page_origin = 0
        self._masks = []
        self._keeps = []
        self._global_masked_freq_indices.clear()
        self._forget_edits()
        self._select_region(None)
        self._forget_measurements()
        self._forget_ranges()
        self._update_mask_summary()
        gc.collect()  # Force memory release

        self._name_window()
        self._fill_image_menu()
        restored = self._restore_masks()
        self._scale_open = not self._scale_chosen
        self._show_view(file.view, choose_mode=True)
        self._follow_image()
        if self.canvas.hovered is None:
            self.updateHoverInfo("", "", None)
        self.canvas.graphics_widget.setFocus()  # (for the arrow keys and the letters)
        if not self.toolActs[self._active_tool].isEnabled():
            self._choose_pan()  # (a drift is not to be measured in it)
        if self._channel_count() == 1 < len(self._full_time_axis):
            self.banner.say(
                "This file has one channel, so its colours are a single strip. A curve shows more of it.",
                "info", ("Show the light curve", self._show_light_curve),
            )

        self._forget_edits()  # (the masks kept for the file are no change of it)
        gc.collect()  # Force memory release
        notes = [*file.notes, *([restored] if restored else [])]
        if notes:  # (that it is open is seen)
            self.statusBar().showMessage(" · ".join([f"{os.path.basename(fileName)} is open", *notes]), 12000)
        else:
            self.statusBar().clearMessage()
        if remote is None:
            remember_spectrum(fileName)
            keep_picture(fileName, self.minimap.drawer())
        self._maps_timer.start()

    def _show_light_curve(self):
        """The profile through the brightest sample shown, which for a file of one
        channel is its light curve."""
        shown = self.canvas._data
        if shown is not None and np.isfinite(shown).any():
            self.canvas.show_profiles(*np.unravel_index(np.nanargmax(shown), shown.shape))

    def _name_window(self):
        """The window's title and its header name the file shown; the window
        Spectrum information, if open, shows that file's (none left: it closes)."""
        name = os.path.basename(self.current_filename)
        self.setWindowTitle(f"{name} — {self.TITLE}" if name else self.TITLE)
        self.openField.setText(self.current_filename)
        if self._metadata_dialog is not None and self._metadata_dialog.isVisible():
            if name:
                self._inform()
            else:
                self._metadata_dialog.close()

    # -------------------------- Files on a server -------------------------------
    def openRemote(self):
        """Open a FITS file on an SSH server, reading only what is shown."""
        files = self._server()
        if files is None:
            return
        from ..remote import RemoteFileBrowser

        picked = []
        browser = RemoteFileBrowser(files.connection, cache=files.cache, parent=self, pick="file")
        browser.pathPicked.connect(picked.append)
        browser.exec_()
        if picked:
            self._open_remote_path(picked[0])

    def _server(self):
        """The server's RemoteFiles, connecting first if need be (None if
        not connected). Launched from SolarViewer while it is connected, the
        connection dialog tries the same server straight away (keys or
        agent; no password is passed)."""
        files = self._remote_files
        if files is not None and files.connection.is_connected():
            return files
        try:
            from ..remote import ConnectionDialog, RemoteFileCache
            from ..remote.remote_files import RemoteFiles
        except ImportError as e:
            fault(self, "Files on a server cannot be opened", e)
            return None

        dialog = ConnectionDialog(self)
        saved = os.environ.get("SOLARVIEWER_SSH")
        if saved and files is None:
            try:
                dialog.connect_to(json.loads(saved))
            except (ValueError, TypeError, AttributeError) as e:
                logger.info(f"Could not reuse SolarViewer's server: {e}")
        if dialog.exec_() != QDialog.Accepted:
            return None
        connection = dialog.get_connection()
        if connection is None:
            return None
        if files is not None:
            files.close()
        self._remote_files = RemoteFiles(connection, RemoteFileCache())
        return self._remote_files

    def _open_remote_path(self, path):
        from ..remote.remote_fits import NotSliceable, RemoteFits

        files = self._remote_files
        name, shown = f"{files.host}:{path}", f"{posixpath.basename(path)} on {files.host}"
        try:
            remote = self._server_work(
                f"Reading {posixpath.basename(path)} from the server…",
                lambda *_: RemoteFits(files, path),
            )
            self.openFile(name, remote=remote)
        except NotSliceable as e:
            # Only a whole copy will do
            try:
                size = self._server_work(
                    f"Checking {posixpath.basename(path)}…", lambda *_: files._stat(path)[1]
                )
            except Exception as error:
                self._could_not(f"{shown} could not be opened", error, lambda: self._open_remote_path(path))
                return
            if not ask(
                self, "Download all of it?",
                f"{posixpath.basename(path)} cannot be read in parts: {e}. The whole file is {size_text(size)}.",
                "Download it", harmless=True,
            ):
                return
            try:
                local = self._server_work(
                    f"Downloading {posixpath.basename(path)}…",
                    lambda progress, cancelled: files.fetch(
                        [path],
                        progress=lambda done, total, *_: progress(done, total),
                        cancelled=cancelled,
                    )[path],
                )
            except Exception as e:
                self._could_not(f"{shown} could not be fetched", e, lambda: self._open_remote_path(path))
                return
            self.openFile(local)
        except Exception as e:
            self._could_not(f"{shown} could not be opened", e, lambda: self._open_remote_path(path))

    def _server_work(self, label, work, parent=None):
        """``work(progress, cancelled)`` on a thread, the window drawing and
        its input held back meanwhile, as ``ui.background``; returns what it
        returns (raises Cancelled if stopped, once it has ended: then no
        file it writes is left half done). No Qt or changing of the window's
        state in ``work``.

        ``progress(done, total)`` (bytes), and reads made in ``work``, show
        how far it got, ``progress(stage=...)`` what it is at. The pill and
        any dialog are ``parent``'s (another window of this one) if given."""
        from ..remote.remote_fits import reporting

        parent = parent or self
        stop = threading.Event()
        told = [(label, 0, 0, "")]

        def progress(done=0, total=0, stage=None):
            far = (int(1000 * done / total), 1000, progress_text(done, total)) if total else (0, 0, "")
            told[0] = (stage or told[0][0], *far)  # (thousandths: a bar cannot count more than 2 GB)

        def run():
            with reporting(progress, stop.is_set):
                return work(progress, stop.is_set)

        self._working += 1
        future = on_thread(run)
        try:
            return wait_for(parent, label, future, so_far=lambda: told[0])
        except Cancelled:
            stop.set()
            with contextlib.suppress(Exception):  # (nor is a stalled read waited for, if that is stopped too)
                wait_for(parent, "Stopping…", future)
            raise
        finally:
            self._working -= 1

    def _read_page(self, page_idx):
        """Read page ``page_idx`` (from the file or the server) in the
        background; shown when read if it is still the current page, else
        kept for later."""
        if page_idx in self._remote_reads:
            return
        hdul = self.hdul
        read = _RemoteRead(lambda: self._get_slice_data(page_idx, downsample=1))
        read.waited = None  # the Activity, while the view waits for this read
        self._remote_reads[page_idx] = read

        def finished():
            if self._remote_reads.get(page_idx) is read:
                del self._remote_reads[page_idx]
            if self._page_read is read:
                self._end_page_wait()
            read.deleteLater()

        def done(result):
            # (stopped: it came as the pages, or the range, became others)
            if read.stopped or hdul is not self.hdul:
                return
            self._cache_page(page_idx, *result)
            if page_idx == self._current_page:
                self._completeLoad(page_idx, *result)
                # The pages either side, ready for paging
                # (from a server only the one ahead: the other is rarely
                # wanted, and reading it takes the link from what is)
                ahead = page_idx + (1 if getattr(self, "_page_step", 1) >= 0 else -1)
                for near in (ahead,) if self._remote else (page_idx + 1, page_idx - 1):
                    if 0 <= near < self._total_pages and near not in self._data_cache:
                        self._read_page(near)

        def failed(message):
            if read.stopped or hdul is not self.hdul:
                return
            if page_idx == self._current_page:
                self._go_without(page_idx, "could not be read", message)

        def progress(done_bytes, total):
            if read is self._page_read and total:
                read.task.update(label=f"{read.waited}  {progress_text(done_bytes, total)}")

        read.done.connect(done)
        read.failed.connect(failed)
        read.progress.connect(progress)
        read.finished.connect(finished)
        read.start()

    def _page_name(self, page_idx):
        return {"Range": "the time range", "Full": "the whole file"}.get(self._nav_mode, f"page {page_idx + 1:,}")

    def _go_without(self, page_idx, what, why=""):
        """The page shown does not come ("could not be read", and ``why``; or "was not
        read", as its Stop was pressed): its preview stays, and the banner says so."""
        self._pending_page = -1  # (nothing more comes)
        self._update_status_summary()
        what = f"{capital(self._page_name(page_idx))} {what}"
        advice = "This is only its preview." if self._previewing() else ""
        if why:
            fault(self, what, why, ("Try again", self.loadSlice), advice, about=THE_PAGE)
        else:
            self.faults.say(" ".join(filter(None, (f"{what}.", advice))), "info", ("Read it", self.loadSlice), about=THE_PAGE)

    def _stop_page(self, page_idx):
        """The Stop of the page that is waited for was pressed."""
        read = self._remote_reads.pop(page_idx, None)
        if read is not None:
            read.stop()
        self._end_page_wait()
        self._go_without(page_idx, "was not read")

    def _wait_for_page(self, page_idx):
        """The pill says the view is waiting for page ``page_idx``, being
        read (read-ahead, which nobody waits for, says nothing)."""
        self._end_page_wait()
        read = self._remote_reads.get(page_idx)
        if read is None:
            return
        read.waited = f"Reading {self._page_name(page_idx)}{' from the server' if self._remote else ''}…"
        read.task = begin_activity(read.waited, self, blocking=False, stop=lambda: self._stop_page(page_idx))
        self._page_read = read

    def _end_page_wait(self):
        read, self._page_read = self._page_read, None
        if read is not None:
            read.task.finish()

    def _stop_strip(self):
        """The Stop of its pill was pressed: the strip stays as its preview."""
        self._stop_overview()
        self.statusBar().showMessage(f"Stopped: the strip has one sample in {self._lowres_skip:,}", 5000)

    def _stop_overview(self):
        if self._overview_job is not None:
            self._overview_job.stop()
            self._overview_job = None

    def _stop_remote_reads(self, wait=False):
        """Stop the background work on what is shown; with ``wait`` (closing), until
        it has stopped, STOPS_WITHIN_S at most in all: what a disk that does not
        answer holds longer goes on without the window."""
        self._end_page_wait()
        jobs = [job for job in (self._fill_job, self._rfi_job, *self._remote_reads.values()) if job is not None]
        for job in jobs:
            job.stop()
        self._fill_job = self._rfi_job = None
        self._remote_reads.clear()
        self._pending_page = -1  # (nor is one read that was about to be)
        deadline = time.monotonic() + STOPS_WITHIN_S
        for job in jobs if wait else ():
            job.wait(max(0, int(1000 * (deadline - time.monotonic()))))

    def _close_file(self):
        """Forget the open file (e.g. when showing it failed)."""
        self._stop_remote_reads()
        self._stop_overview()
        if self.hdul:
            self.hdul.close()
        self.hdul = None
        self._remote = None
        self._data_cache.clear()
        self.current_filename = ""
        self._shown_raw = None
        self._original_data = None
        self._full_time_axis = None
        self._full_freq_axis = None
        self._all_headers = []
        self._name_window()
        self.canvas.clear_plot()
        self.levels.set_data(None)
        self.minimap.set_full_data(None)
        self._select_region(None)
        self._masks = []
        self._keeps = []
        self._global_masked_freq_indices = set()
        self._forget_edits()
        self._update_mask_summary()
        self._update_status_summary()  # (the empty canvas again)

    # -------------------------- Spectrum information ----------------------------
    def viewMetadata(self):
        """What the file shown says of itself, in a window that stays beside the
        viewer and follows it to the next file."""
        if not self._all_headers:
            return
        window = self._metadata_dialog
        if window is not None and window.isVisible():
            bring_forward(window)
            return
        with busy("Opening Spectrum information…", self):
            if window is None:
                from .spectra_metadata import SpectrumInfo

                window = self._metadata_dialog = SpectrumInfo(self)
            window.search.clear()
            self._inform()
            bring_forward(window)

    def _inform(self):
        """The window Spectrum information says what the file shown does."""
        from .spectra_metadata import in_words

        words = in_words(
            self._header_of(self._spectrum_index), self._full_time_axis, self._full_freq_axis, self._channel_count()
        )
        self._metadata_dialog.show_spectrum(self.current_filename, self._all_headers, words)
