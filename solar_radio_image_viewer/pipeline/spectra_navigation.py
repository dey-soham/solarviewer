"""
Moving through a dynamic spectrum: pages, ranges and the full file,
reading each part when it is shown, and going to a time.
"""

import logging
import re

import numpy as np
from PyQt5.QtWidgets import (
    QMessageBox,
)
from PyQt5.QtCore import QTimer

from ..ui.errors import show_error
from .spectra_common import _size_text, read_rows, set_usable, utc
logger = logging.getLogger(__name__)

# A time as typed: "07:45", "07:45:30.5", "2024-02-28 07:45", "02-28 07:45",
# "2024-02-28T07:45:30Z", "2024-02-28"
_TYPED_TIME = re.compile(
    r"^(?:(?:(?P<year>\d{4})[-/])?(?P<month>\d{1,2})[-/](?P<day>\d{1,2}))?[T\s]*"
    r"(?:(?P<hour>\d{1,2}):(?P<minute>\d{2})(?::(?P<second>\d{2}(?:\.\d*)?))?)?\s*(?:UTC?|Z)?$",
    re.IGNORECASE,
)
TIME_FORMATS = "HH:MM[:SS] or YYYY-MM-DD HH:MM[:SS], in UTC"


class SpectraNavigationMixin:
    """Pages, ranges and going to a time; reads the part shown.

    Mixed into :class:`MainWindow`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_bin``, ``_cache_limit``, ``_data_cache``, ``_display_data``,
    ``_end_page_wait``, ``_full_freq_axis``, ``_full_lowres_data``,
    ``_full_time_axis``, ``_image``, ``_is_large_file``, ``_lowres_skip``,
    ``_modeButtons``, ``_previewing``, ``_read_page``, ``_remote``,
    ``_remote_reads``, ``_server_work``, ``_set_page_label``, ``_shown_raw``,
    ``_stop_remote_reads``, ``_time_dim``, ``_update_status_summary``,
    ``_wait_for_page``, ``canvas``, ``firstBtn``, ``gotoEdit``, ``hdul``,
    ``lastBtn``, ``logger``, ``minimap``, ``navDurationSpin``,
    ``navModeCombo``, ``nextBtn``, ``pagesWidget``, ``prevBtn``,
    ``rangeFromEdit``, ``rangeToEdit``, ``rangeWidget``
    """

    def _page_bounds(self, page_idx):
        """(start, stop) rows of the file shown as page ``page_idx``: a
        window (Windowed), the time range (Time Range) or all (Full)."""
        total = len(self._full_time_axis)
        if self._nav_mode == "Range" and self._range is not None:
            return self._range
        if self._nav_mode != "Windowed":
            return 0, total
        window = self._calculate_window_samples()
        origin = getattr(self, "_page_origin", 0)  # (<= 0: where the first page begins)
        start = origin + page_idx * window
        return max(0, start), min(start + window, total)

    def _sample_dt(self):
        """The typical spacing of the time axis, in seconds."""
        sample = self._full_time_axis[:100_001]
        return float(np.median(np.abs(np.diff(sample))))

    def _calculate_window_samples(self):
        """Safely calculate window samples from time axis and duration."""
        if self._full_time_axis is None or len(self._full_time_axis) < 2:
            return 1

        # The typical spacing (not just the first two samples': cadences
        # can be uneven, with gaps)
        dt = self._sample_dt()
        if dt == 0:
            self.logger.warning(
                "Zero time delta detected in time axis. Using total samples as window."
            )
            # Return total samples to avoid infinite pages/invalid windowing
            return len(self._full_time_axis)

        try:
            val = (self._window_duration_min * 60.0) / dt
            if np.isinf(val) or np.isnan(val):
                return len(self._full_time_axis)
            return max(1, int(val))
        except (ZeroDivisionError, OverflowError, ValueError):
            return len(self._full_time_axis)

    # -------------------------- Paging & Navigation -----------------------------
    def _show_nav_mode(self):
        """The mode switch, and only the mode's controls."""
        value = {"Full": "Full Spectrum", "Windowed": "Windowed", "Range": "Time Range"}[self._nav_mode]
        self._modeButtons[value].setChecked(True)
        for widget, mode in ((self.pagesWidget, "Windowed"), (self.rangeWidget, "Range")):
            if self._nav_mode != mode and widget.isAncestorOf(self.focusWidget() or self):
                self.canvas.graphics_widget.setFocus()  # (not to the next box, which would take the letter keys)
            widget.setVisible(self._nav_mode == mode)

    def _updateNavigationStats(self):
        """Calculate total pages and update UI labels."""
        if self._full_time_axis is None:
            self._total_pages, self._current_page = 1, 0
            self._set_page_label(1, 1)
            self._show_nav_mode()
            self.minimap.set_span(None)
            self._update_status_summary()
            return

        total_samples = len(self._full_time_axis)
        window_samples = self._calculate_window_samples()

        if self._nav_mode != "Windowed":
            self._total_pages = 1
        else:
            origin = getattr(self, "_page_origin", 0)
            self._total_pages = max(1, int(np.ceil((total_samples - origin) / window_samples)))

        if self._current_page >= self._total_pages:
            self._current_page = self._total_pages - 1

        self._set_page_label(self._current_page + 1, self._total_pages)

        first = "" if self._current_page > 0 else "This is the first page"
        last = "" if self._current_page < self._total_pages - 1 else "This is the last page"
        for button, reason in (
            (self.firstBtn, first), (self.prevBtn, first), (self.nextBtn, last), (self.lastBtn, last),
        ):
            set_usable(button, reason)

        self._show_nav_mode()

        # The overview: the file's length, and the part shown outlined
        times = self._full_time_axis
        self.minimap.set_span(float(times[-1] - times[0]) if len(times) > 1 else None)
        self._outline_shown()
        self._update_status_summary()

    def _outline_shown(self):
        """The strip's outline round the page or the range or, with the
        whole file shown, round the times in view."""
        times = self._full_time_axis
        start, stop = self._page_bounds(self._current_page)
        if self._nav_mode == "Full" and self.canvas._data is not None:
            low, high = self.canvas.plot_item.vb.viewRange()[0]
            start, stop = np.searchsorted(times, (low, high))
        self.minimap.update_view_percent(start / len(times), stop / len(times))

    def _on_view_moved(self):
        """The plot was moved or zoomed in time."""
        if self._full_time_axis is not None and self._nav_mode == "Full":
            self._outline_shown()

    def _get_slice_data(self, page_idx, downsample=1):
        """Helper to extract a data slice from the FITS handle."""
        if not self.hdul or self._full_time_axis is None:
            return None, None, None

        total_samples = len(self._full_time_axis)
        start_idx, end_idx = self._page_bounds(page_idx)

        if start_idx >= total_samples or start_idx < 0:
            return None, None, None

        raw_data = self._image()

        # Apply downsampling for fast preview if requested
        step = max(1, downsample)

        try:
            # In RAM as (time, freq), in blocks (a long time range reports
            # how far it got, and stops)
            data = read_rows(raw_data, self._time_dim, start_idx, end_idx, step)
            time_slice = self._full_time_axis[start_idx:end_idx:step]
            return data, time_slice, self._full_freq_axis

        except Exception as e:
            if type(e).__name__ == "Cancelled":
                raise  # (a background read stopped)
            self.logger.error(f"Error extracting slice at page {page_idx}: {e}")
            return None, None, None

    def _get_fast_slice_data(self, page_idx):
        """Ultra-fast extraction of low-res data from RAM-cached overview."""
        if self._full_lowres_data is None or self._full_time_axis is None:
            return None, None, None

        start_idx, end_idx = self._page_bounds(page_idx)

        # The overview's rows (blocks of _lowres_skip samples) on the page,
        # each at its block's middle sample: a time for every row
        skip = self._lowres_skip
        total = len(self._full_time_axis)
        low_start = start_idx // skip
        low_end = min(-(-end_idx // skip), self._full_lowres_data.shape[0])

        # Robust slicing: _full_lowres_data is now guaranteed to be (time, freq)
        try:
            data_slice = self._full_lowres_data[low_start:low_end, :]
            middle = np.minimum(np.arange(low_start, low_end) * skip + skip // 2, total - 1)
            time_slice = self._full_time_axis[middle]
            return data_slice.copy(), time_slice, self._full_freq_axis

        except Exception as e:
            self.logger.error(f"Fast slice error: {e}")
            return None, None, None

    def loadSlice(self):
        """Extract and load the current data slice into the canvas with progressive rendering."""
        if not self.hdul:
            return

        self._end_page_wait()  # (until the page's read, if it needs one)
        page_to_load = self._current_page
        last = getattr(self, "_last_page_loaded", page_to_load)
        if page_to_load != last:
            self._page_step = 1 if page_to_load > last else -1  # (the way the view is moving)
        self._last_page_loaded = page_to_load

        # 1. Instant Preview from RAM (Feature 5 Optimized)
        # We do this FIRST even if cached, to provide instantaneous visual feedback of the button press.
        if self._is_large_file and self._full_lowres_data is not None:
            data_fast, time_fast, freq_fast = self._get_fast_slice_data(page_to_load)
            if data_fast is not None:
                self._display_data(data_fast, time_fast, freq_fast, fast=True)
                # Force Qt to repaint the fast preview BEFORE we schedule the high-res update
                # QtWidgets.QApplication.processEvents()

        # 2. Check Cache
        if page_to_load in self._data_cache:
            data, time_axis, freq_axis = self._data_cache[page_to_load]
            self.logger.info(f"Loaded page {page_to_load} from cache")
            # Schedule the high-res update to allow the fast-preview to be drawn first
            self._pending_page = page_to_load
            QTimer.singleShot(
                10, lambda: self._completeLoad(page_to_load, data, time_axis, freq_axis)
            )
            return

        # 3. Schedule Full-res Data (Async Load from file)
        self._pending_page = page_to_load
        QTimer.singleShot(10, lambda: self._loadFullRes(page_to_load))

    def _completeLoad(self, page_idx, data, time_axis, freq_axis):
        """Final display of high-res data for both cache hits and file loads."""
        if (
            not self.hdul
            or page_idx != self._current_page
            or page_idx != self._pending_page
        ):
            return
        self._display_data(data, time_axis, freq_axis)
        self._pending_page = -1  # Completed

    def _loadFullRes(self, page_idx):
        """Perform the actual high-resolution load scheduled by loadSlice."""
        # Ensure we are still on the same page and not cleared
        if (
            not self.hdul
            or page_idx != self._current_page
            or page_idx != self._pending_page
        ):
            return

        # In the background (the preview shows meanwhile; the window stays
        # responsive however slow the disk or the server). Reads of other
        # pages (ahead, or left behind) stop: the link is for this page, and
        # what they had read stays in the cache.
        for other, read in list(self._remote_reads.items()):
            if other != page_idx:
                read.stop()
                del self._remote_reads[other]
        self._read_page(page_idx)
        self._wait_for_page(page_idx)

    def _cache_page(self, page_idx, data, time_axis, freq_axis):
        self._data_cache[page_idx] = (data, time_axis, freq_axis)
        if len(self._data_cache) > self._cache_limit:
            keys = sorted(self._data_cache.keys())
            furthest = (
                keys[0]
                if abs(keys[0] - page_idx) > abs(keys[-1] - page_idx)
                else keys[-1]
            )
            del self._data_cache[furthest]

    def _file_ranges(self, ixmin, ixmax, iymin, iymax):
        """The file's (t0, t1, f0, f1) under samples ixmin..ixmax (time) and
        iymin..iymax (frequency) of the data shown (averaged or not)."""
        raw_time = self._shown_raw[1]
        time_bin, freq_bin = self._bin
        r0 = ixmin * time_bin
        r1 = min((ixmax + 1) * time_bin, len(raw_time))
        full = self._full_time_axis
        t0 = int(np.searchsorted(full, raw_time[r0], "left"))
        t1 = int(np.searchsorted(full, raw_time[r1 - 1], "right"))
        nf = self._shown_raw[0].shape[1]
        return t0, max(t1, t0 + 1), iymin * freq_bin, min((iymax + 1) * freq_bin, nf)

    def _keep_mode(self, mode):
        """Stay in ``mode`` (another was chosen, then given up): the switch
        says so, and a page whose read was stopped is read after all."""
        names = {"Full": "Full Spectrum", "Windowed": "Windowed", "Range": "Time Range"}
        self.navModeCombo.blockSignals(True)
        self.navModeCombo.setCurrentText(names[mode])
        self.navModeCombo.blockSignals(False)
        self._nav_mode = mode
        self._show_nav_mode()
        if self._previewing():
            self.loadSlice()

    def onNavModeChanged(self, mode):
        if not self.hdul:
            return
        self._stop_remote_reads()  # (reads of the previous mode's pages)
        self._pending_page = -1  # (and those about to start)
        mode_before = self._nav_mode
        previous = self._page_bounds(self._current_page) if self._full_time_axis is not None else None
        self._nav_mode = "Windowed" if "Windowed" in mode else "Range" if "Range" in mode else "Full"

        if self._nav_mode == "Range":
            # From the page shown (the first window on the first visit)
            range_before = self._range
            if self._range is None:
                self._range = previous if previous and previous != (0, len(self._full_time_axis)) else (
                    0, min(self._calculate_window_samples(), len(self._full_time_axis))
                )
            self._set_range_edits(*self._range)
            if not self._show_range(*self._range):
                self._range = range_before
                self._keep_mode(mode_before)
                self._updateNavigationStats()
                return
            self._reveal_range_controls()
            return

        if self._nav_mode == "Full":
            if not self._may_show(len(self._full_time_axis), "The whole file"):
                self._keep_mode(mode_before)
                return

            # Load full data into RAM (subject to memory limits)
            raw_data, time_dim = self._image(), self._time_dim
            where = " from the server" if self._remote else ""
            try:
                data = self._server_work(
                    f"Reading the whole spectrum{where}…", lambda *_: read_rows(raw_data, time_dim)
                )
            except Exception as e:
                if type(e).__name__ == "Cancelled":
                    self.statusBar().showMessage("Cancelled", 5000)
                else:
                    show_error(self, "Could not show the whole file", "It could not be read.", e)
                self._keep_mode(mode_before)
                return
            self._display_data(data, self._full_time_axis, self._full_freq_axis)
            return

        # Pages: the one with what was in view (its start, if that was more
        # than a page holds)
        self._data_cache.clear()
        self._current_page = 0
        if self.canvas._data is not None:
            first, last = np.searchsorted(self._full_time_axis, self.canvas.plot_item.vb.viewRange()[0])
            window = self._calculate_window_samples()
            index = first if last - first > window else (first + last) // 2
            pages = -(-(len(self._full_time_axis) - self._page_origin) // window)
            self._current_page = int(np.clip((index - self._page_origin) // window, 0, pages - 1))
        self.loadSlice()

    MANY_VALUES = 50_000_000  # from here the user is asked before they are read into memory

    def _channel_count(self):
        """How many channels the spectrum has."""
        if self._full_freq_axis is not None:
            return len(self._full_freq_axis)
        return self._image().shape[1 - self._time_dim]

    def _may_show(self, rows, what):
        """Whether to hold ``rows`` time samples of the file in memory
        (``what``: "This range"); the user is asked when that is a lot."""
        values = rows * self._channel_count()
        if values <= self.MANY_VALUES:
            return True
        reply = QMessageBox.warning(
            self,
            "Show all of it?",
            f"{what} holds {values / 1e6:.0f} million values, "
            f"{_size_text(values * 4)} in memory while it is shown. Show it?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        return reply == QMessageBox.Yes

    def showRangeControls(self):
        """Time Range mode, with its two times in view and focused."""
        if self._full_time_axis is None:
            return
        if self._nav_mode != "Range":
            self.navModeCombo.setCurrentText("Time Range")
        self._reveal_range_controls()

    def showGoTo(self):
        self.gotoEdit.setFocus()
        self.gotoEdit.selectAll()

    def _reveal_range_controls(self):
        self.rangeFromEdit.setFocus()
        self.rangeFromEdit.selectAll()

    # ------------------------------- Times --------------------------------------
    def _time_digits(self):
        """How many decimals of a second tell the file's samples apart (0
        when they come at whole seconds)."""
        sample = self._full_time_axis[:1000]
        if np.abs(sample - np.round(sample)).max() < 1e-3:
            return 0
        dt = self._sample_dt() if len(sample) > 1 else 1.0
        return int(np.clip(np.ceil(1 - np.log10(dt)), 2, 6)) if dt > 0 else 6

    def _runs_on(self):
        """Whether the file runs into another day: its times need a date."""
        times = self._full_time_axis
        return times[0] // 86400 != times[-1] // 86400

    def _time_text(self, index, digits=None):
        """UTC of the file's sample ``index`` as shown, and as typed in the
        range boxes (which read back give that sample again)."""
        digits = self._time_digits() if digits is None else digits
        when = utc(np.round(self._full_time_axis[index], digits))
        text = f"{when:%H:%M:%S.%f}"[: 8 + (digits + 1 if digits else 0)]
        return f"{when:%m-%d} {text}" if self._runs_on() else text

    def _span_text(self, first, last):
        """The times of two samples, to the second: "13:00:00 – 13:14:59";
        the date said once when it is one."""
        start, end = self._time_text(first, 0), self._time_text(last, 0)
        if self._runs_on() and start.split()[0] == end.split()[0]:
            end = end.split()[1]
        return f"{start} – {end}"

    def _parse_time(self, text, near=None):
        """MJD seconds of ``text``, a time in UTC with or without a date. A
        time alone is taken on the day of the data it falls on, that nearest
        ``near`` (the middle of the view) in a file of several. ValueError,
        for the user, when it is no time."""
        found = _TYPED_TIME.match(text.strip())
        parts = found.groupdict() if found else {}
        hour, minute, second = int(parts.get("hour") or 0), int(parts.get("minute") or 0), float(parts.get("second") or 0)
        if not found or not (parts["day"] or parts["hour"]) or hour > 23 or minute > 59 or second >= 61:
            raise ValueError(f"Type a time as {TIME_FORMATS}")
        start, end = float(self._full_time_axis[0]), float(self._full_time_axis[-1])
        of_day = hour * 3600 + minute * 60 + second
        if parts["day"]:
            year = int(parts["year"] or utc(start).year)
            try:
                day = np.datetime64(f"{year:04d}-{int(parts['month']):02d}-{int(parts['day']):02d}")
            except ValueError:
                raise ValueError(f"There is no such date: {text.strip()}") from None
            return float((day - np.datetime64("1858-11-17")) / np.timedelta64(1, "s")) + of_day
        days = np.arange(start // 86400, end // 86400 + 1) * 86400.0 + of_day
        inside = days[(days >= start - self._sample_dt()) & (days <= end + self._sample_dt())]
        if near is None:
            (low, high), _ = self.canvas.plot_item.vb.viewRange()
            near = (low + high) / 2
        choices = inside if len(inside) else days[:1]
        return float(choices[np.argmin(np.abs(choices - near))])

    def _set_range_edits(self, start, stop):
        """The range boxes, as wide as the file's times are long."""
        for edit, index in ((self.rangeFromEdit, start), (self.rangeToEdit, stop - 1)):
            text = self._time_text(index)
            edit.setText(text)
            edit.ensurePolished()
            edit.setFixedWidth(edit.fontMetrics().horizontalAdvance(text) + 26)

    def onShowRange(self):
        """Show the data between the times typed (Time Range)."""
        if self._full_time_axis is None:
            return
        times = self._full_time_axis
        try:
            t0 = self._parse_time(self.rangeFromEdit.text())
            t1 = self._parse_time(self.rangeToEdit.text(), near=t0)
        except ValueError as e:
            self.statusBar().showMessage(str(e), 8000)
            return
        if t1 < t0 and t1 + 86400 <= times[-1] and "-" not in self.rangeToEdit.text():
            t1 += 86400  # (from 23:00 to 01:00: of the next day)
        t0, t1 = sorted((t0, t1))
        slack = 0.1 * self._sample_dt() if len(times) > 1 else 0.0  # (the boxes' times are rounded)
        start = int(np.searchsorted(times, t0 - slack, "left"))
        stop = int(np.searchsorted(times, t1 + slack, "right"))
        if stop <= start:
            self.statusBar().showMessage(f"There is no data between those times: the file {self._file_span()}", 8000)
            return
        if self._nav_mode != "Range":
            self._range = (start, stop)
            self.navModeCombo.setCurrentText("Time Range")  # (shows it)
        else:
            self._show_range(start, stop)
        self.canvas.graphics_widget.setFocus()  # (for the keys: the times are typed)

    def _file_span(self):
        """"runs from 13:00:00 to 13:14:59", for a message."""
        last = len(self._full_time_axis) - 1
        return f"runs from {self._time_text(0, 0)} to {self._time_text(last, 0)}"

    def _show_range(self, start, stop):
        """Show rows ``start``..``stop`` of the file (Time Range mode); False
        if the user would rather not (what is shown stays)."""
        if not self._may_show(stop - start, "This range"):
            self._updateNavigationStats()  # (the overview's outline, if dragged)
            return False
        self._range = (start, stop)
        self._set_range_edits(start, stop)
        self._stop_remote_reads()
        self._data_cache.clear()
        self._current_page = 0
        self._updateNavigationStats()
        self.loadSlice()
        return True

    def onNavDurationChanged(self, val):
        """Pages of a new length: the page shown keeps its start, so the
        view stays where it was (pages before it are the new length too)."""
        if not self.hdul:
            return
        anchor = 0
        if self._full_time_axis is not None:
            anchor = self._page_bounds(self._current_page)[0]
        self._window_duration_min = val

        self._stop_remote_reads()  # (reads of pages of the old length)
        self._data_cache.clear()
        if self._full_time_axis is not None:
            window = self._calculate_window_samples()
            self._current_page = -(-anchor // window)  # ceil: the grid passes through anchor
            self._page_origin = anchor - self._current_page * window
        else:
            self._page_origin = 0
            self._current_page = 0
        self._updateNavigationStats()  # (the page count, buttons, outline)
        self.loadSlice()
        self._updateNavigationStats()

    def onPrevPage(self):
        if self._current_page > 0:
            self._current_page -= 1
            self.loadSlice()

    def onNextPage(self):
        if self._current_page < self._total_pages - 1:
            self._current_page += 1
            self.loadSlice()

    def onFirstPage(self):
        if self._current_page != 0:
            self._current_page = 0
            self.loadSlice()

    def onLastPage(self):
        if self._current_page != self._total_pages - 1:
            self._current_page = self._total_pages - 1
            self.loadSlice()

    def onMinimapResize(self, start_frac, end_frac):
        """The outline on the overview was resized: the range shown becomes
        what it covers (Time Range), or the pages become as long as it is
        (Windowed), the first of them beginning where it does."""
        if self._full_time_axis is None:
            return
        total = len(self._full_time_axis)
        start = max(0, min(total - 1, int(round(start_frac * total))))
        stop = max(start + 1, min(total, int(round(end_frac * total))))
        if self._nav_mode == "Range":
            self._show_range(start, stop)
        elif self._nav_mode == "Windowed":
            dt = self._sample_dt()
            low, high = self.navDurationSpin.minimum(), self.navDurationSpin.maximum()
            minutes = round(min(high, max(low, (stop - start) * dt / 60.0)), 1)
            self.navDurationSpin.blockSignals(True)
            self.navDurationSpin.setValue(minutes)
            self.navDurationSpin.blockSignals(False)
            self._window_duration_min = minutes
            window = self._calculate_window_samples()
            # The page grid passes through the outline's start
            page = -(-start // window)  # ceil
            self._page_origin = start - page * window
            self._current_page = page
            self._stop_remote_reads()
            self._data_cache.clear()
            self._updateNavigationStats()
            self.loadSlice()
        else:  # (the times in view)
            times = self._full_time_axis
            self.canvas.plot_item.vb.setXRange(float(times[start]), float(times[stop - 1]), padding=0)

    def onMinimapSeek(self, fraction):
        """Show the part of the file at ``fraction`` of it (a click or drag
        on the overview)."""
        if self._full_time_axis is None:
            return

        total_samples = len(self._full_time_axis)
        pct = max(0, min(0.999, fraction))

        # Map percentage directly to sample index
        target_idx = int(pct * total_samples)

        if self._nav_mode == "Range" and self._range is not None:
            # The same range length, centered on the click
            length = self._range[1] - self._range[0]
            start = max(0, min(total_samples - length, target_idx - length // 2))
            self._show_range(start, start + length)
            return

        if self._nav_mode == "Full":
            self.canvas.center_on(float(self._full_time_axis[target_idx]))
            self._outline_shown()  # (back where the view is, if it did not move)
            return

        # Determine which page contains this sample
        window_samples = self._calculate_window_samples()

        new_page = max(0, (target_idx - getattr(self, "_page_origin", 0)) // window_samples)
        if new_page >= self._total_pages:
            new_page = self._total_pages - 1

        if new_page != self._current_page:
            self._current_page = new_page
            self.loadSlice()
        else:
            self._outline_shown()  # (back on the page shown)

    def onGoToTime(self):
        """Show the page holding the time typed, centered on it and marked."""
        if self._full_time_axis is None:
            return
        if not self.gotoEdit.text().strip():
            return
        try:
            target = self._parse_time(self.gotoEdit.text())
        except ValueError as e:
            self.statusBar().showMessage(str(e), 8000)
            return
        times = self._full_time_axis
        if not times[0] <= target <= times[-1]:
            self.statusBar().showMessage(f"That time is outside the file, which {self._file_span()}", 8000)
            return
        index = int(np.searchsorted(times, target))
        if self._nav_mode == "Range" and self._range is not None:
            if not self._range[0] <= index < self._range[1]:
                # The range moves there, as long as it is
                length = self._range[1] - self._range[0]
                start = max(0, min(len(times) - length, index - length // 2))
                self._goto_time = target
                self._show_range(start, start + length)
                return
        page = (
            max(0, (index - getattr(self, "_page_origin", 0)) // self._calculate_window_samples())
            if self._nav_mode == "Windowed"
            else 0
        )
        page = min(page, self._total_pages - 1)
        if page != self._current_page:
            self._goto_time = target  # centered once shown (_display_data)
            self._current_page = page
            self.loadSlice()
        else:
            self._center_on_time(target)

    def _center_on_time(self, target):
        self.canvas.center_on(target)
        self.canvas.mark_time(target)
        self.canvas.graphics_widget.setFocus()  # (for the keys: the time is typed)
