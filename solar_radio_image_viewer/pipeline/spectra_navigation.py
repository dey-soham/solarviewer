"""
Moving through a dynamic spectrum: pages, ranges and the full file,
reading each part when it is shown, and going to a time.
"""

import logging
import re

import numpy as np
from PyQt5.QtCore import QTimer

from ..ui.errors import ask
from ..ui.messages import THE_PAGE, clear_fault
from ..ui.styles import set_tone
from ..utils.sizes import size_text
from ..utils.typed_times import TYPE_A_TIME, typed_time
from .spectra_common import clock, read_rows, set_usable, utc

logger = logging.getLogger(__name__)

_NO_YEAR = re.compile(r"^\s*(\d\d?)([-/])(?=\d\d?(?:[T\s]|$))")  # "02-28 07:45", as the times of several days are written here


class SpectraNavigationMixin:
    """Pages, ranges and going to a time; reads the part shown.

    Mixed into :class:`MainWindow`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_bin``, ``_cache_limit``, ``_could_not``, ``_current_page``,
    ``_data_cache``, ``_display_data``, ``_end_page_wait``, ``_full_freq_axis``,
    ``_full_lowres_data``, ``_full_time_axis``, ``_goto_time``, ``_image``,
    ``_is_large_file``, ``_load``, ``_lowres_skip``, ``_modeButtons``,
    ``_nav_mode``, ``_page_origin``, ``_part``, ``_pending_page``,
    ``_previewing``, ``_range``, ``_range_agreed``, ``_read_page``,
    ``_redisplay``, ``_remote``, ``_remote_reads``, ``_server_work``,
    ``_set_page_label``, ``_show_image_positions``, ``_shown_raw``,
    ``_stop_remote_reads``, ``_strip_times``, ``_time_dim``, ``_total_pages``,
    ``_update_status_summary``, ``_wait_for_page``,
    ``_window_duration_min``, ``canvas``, ``firstBtn``, ``gotoEdit``, ``hdul``,
    ``lastBtn``, ``logger``, ``minimap``, ``navDurationSpin``, ``navModeCombo``,
    ``nextBtn``, ``pagesWidget``, ``prevBtn``, ``rangeFromEdit``,
    ``rangeToEdit``, ``rangeWidget``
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
        """The typical spacing of the time axis, in seconds (not just that of
        the first two samples: cadences can be uneven, with gaps); 1 for a
        sample alone. (A microsecond at least: the times tell no less.)"""
        sample = self._full_time_axis[:100_001]
        return max(1e-6, float(np.median(np.diff(sample)))) if len(sample) > 1 else 1.0

    def _calculate_window_samples(self):
        """How many samples a page of the length set holds."""
        return max(1, int(self._window_duration_min * 60.0 / self._sample_dt()))

    # -------------------------- Paging & Navigation -----------------------------
    def _show_nav_mode(self):
        """The mode switch, and only the mode's controls."""
        self._light_mode()
        for widget, mode in ((self.pagesWidget, "Windowed"), (self.rangeWidget, "Range")):
            if self._nav_mode != mode and widget.isAncestorOf(self.focusWidget() or self):
                self.canvas.graphics_widget.setFocus()  # (not to the next box, which would take the letter keys)
            widget.setVisible(self._nav_mode == mode)

    def _light_mode(self):
        """The part shown is lit in the time bar; "Whole file" not while the plot is zoomed
        in, and a press on it shows all again."""
        shown = {"Full": "Full Spectrum", "Windowed": "Windowed", "Range": "Time Range"}[self._nav_mode]
        lit = self._nav_mode != "Full" or self.canvas.in_view() is None
        group = self._modeButtons[shown].group()
        group.setExclusive(False)  # (else one of them is always on)
        for value, button in self._modeButtons.items():
            button.setChecked(lit and value == shown)
        group.setExclusive(True)

    def _show_whole_file(self):
        if self._nav_mode == "Full":
            self.canvas.view.show_whole()

    def _updateNavigationStats(self):
        """Calculate total pages and update UI labels."""
        self._show_image_positions()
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

        # The strip: the file's length, and the part shown outlined
        times = self._full_time_axis
        self.minimap.set_span(float(times[-1] - times[0]) if len(times) > 1 else None)
        self._outline_shown()
        self._update_status_summary()

    def _outline_shown(self):
        """The strip's outline round the page or the range or, with the
        whole file shown, round the times in view."""
        places = self._strip_times()
        if self._nav_mode == "Full" and self.canvas._data is not None:
            shown = (places.place(when) for when in self.canvas.plot_item.vb.viewRange()[0])
        else:
            shown = places.span(*self._page_bounds(self._current_page))
        self.minimap.update_view_percent(*shown)

    def _on_view_moved(self):
        """The plot was moved or zoomed in time."""
        if self._full_time_axis is not None and self._nav_mode == "Full":
            self._outline_shown()

    def _get_slice_data(self, page_idx, downsample=1):
        """(data, times, frequencies) of page ``page_idx`` as the file has
        them, every ``downsample``-th sample: read in blocks (a long time
        range reports how far it got, and stops), off the GUI thread."""
        start, stop = self._page_bounds(page_idx)
        data = read_rows(self._image(), self._time_dim, start, stop, downsample)
        return data, self._full_time_axis[start:stop:downsample], self._full_freq_axis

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
            logger.error(f"Fast slice error: {e}")
            return None, None, None

    def loadSlice(self):
        """Extract and load the current data slice into the canvas with progressive rendering."""
        if not self.hdul:
            return

        self._end_page_wait()  # (until the page's read, if it needs one)
        clear_fault(self, THE_PAGE)
        page_to_load = self._current_page
        last = getattr(self, "_last_page_loaded", page_to_load)
        if page_to_load != last:
            self._page_step = 1 if page_to_load > last else -1  # (the way the view is moving)
        self._last_page_loaded = page_to_load
        self._pending_page = page_to_load
        load = self._load = object()  # (once there is a later one, this one does nothing more)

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
            logger.info(f"Loaded page {page_to_load} from cache")
            # Schedule the high-res update to allow the fast-preview to be drawn first
            QTimer.singleShot(
                10, lambda: load is self._load and self._completeLoad(page_to_load, data, time_axis, freq_axis)
            )
            return

        # 3. Schedule Full-res Data (Async Load from file)
        QTimer.singleShot(10, lambda: load is self._load and self._loadFullRes(page_to_load))

    def _only_preview(self, then):
        """Whether the page (or the range) shows as its preview only, saying
        so: what is wanted (``then``: "draw on it") has to wait for it."""
        if not self._previewing():
            return False
        why = "is still loading" if self._pending_page >= 0 else "has not been read"
        self.statusBar().showMessage(f"The {self._part()} {why}: {then} once it shows in full", 5000)
        return True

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

    def _keep_mode(self, mode, waiting):
        """Stay in ``mode`` (another was chosen, then given up): the switch
        says so, and what was stopped for the other is done after all: the
        read of the page ``waiting`` to be shown, or the flagging."""
        names = {"Full": "Full Spectrum", "Windowed": "Windowed", "Range": "Time Range"}
        self.navModeCombo.blockSignals(True)
        self.navModeCombo.setCurrentText(names[mode])
        self.navModeCombo.blockSignals(False)
        self._nav_mode = mode
        self._show_nav_mode()
        if waiting or self._previewing():
            self.loadSlice()
        else:
            self._redisplay()

    def onNavModeChanged(self, mode):
        if not self.hdul:
            return
        waiting = self._pending_page >= 0  # (for a page: see _keep_mode)
        self._stop_remote_reads()  # (reads of the previous mode's pages)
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
                self._keep_mode(mode_before, waiting)
                self._updateNavigationStats()
                return
            self._reveal_range_controls()
            return

        if self._nav_mode == "Full":
            if not self._may_show(len(self._full_time_axis), "The whole file"):
                self._keep_mode(mode_before, waiting)
                return

            # Load full data into RAM (subject to memory limits)
            raw_data, time_dim = self._image(), self._time_dim
            where = " from the server" if self._remote else ""
            try:
                data = self._server_work(
                    f"Reading the whole spectrum{where}…", lambda *_: read_rows(raw_data, time_dim)
                )
            except Exception as e:
                self._could_not(
                    "The whole file could not be read", e, lambda: self.navModeCombo.setCurrentText("Full Spectrum")
                )
                self._keep_mode(mode_before, waiting)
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
        return ask(
            self, f"Show {what[:1].lower()}{what[1:]}?",
            f"{values / 1e6:.0f} million values take {size_text(values * 4)} of memory while they are shown.",
            "Show it", loses=False,
        )

    def showRangeControls(self):
        """What is between two times, which are there to be typed."""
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
        if np.abs(sample - np.round(sample)).max() < 5e-4:
            return 0
        return int(np.clip(np.ceil(1 - np.log10(self._sample_dt())), 2, 6))

    def _runs_on(self):
        """Whether the file runs into another day: its times need a date."""
        times = self._full_time_axis
        return times[0] // 86400 != times[-1] // 86400

    def _time_text(self, index, digits=None):
        """UTC of the file's sample ``index`` as shown, and as typed in the
        range boxes (which read back give that sample again)."""
        digits = self._time_digits() if digits is None else digits
        return clock(self._full_time_axis[index], digits, self._runs_on())

    def _span_text(self, first, last):
        """The times of two samples, to the second unless they are close:
        "13:00:00 – 13:14:59"; the date said once when it is one."""
        close = self._full_time_axis[last] - self._full_time_axis[first] < 10
        start, end = (self._time_text(i, None if close else 0) for i in (first, last))
        if self._runs_on() and start.split()[0] == end.split()[0]:
            end = end.split()[1]
        return f"{start} – {end}"

    def _typed_time(self, text):
        """What ``text`` says (typed_times.Typed, or None), a day without its year being
        that of the file: over New Year's Eve the one of the next year, if that is in it."""
        first, last = (utc(self._full_time_axis[at]) for at in (0, -1))
        for year in sorted({first.year, last.year}, reverse=True):
            typed = typed_time(_NO_YEAR.sub(rf"{year}\2\1\2", text, count=1))
            if typed is None or typed.day is None or typed.day <= last.date():
                break
        return typed

    def _parse_time(self, text, near=None):
        """MJD seconds of ``text``, a time in UTC with or without a date. A
        time alone is taken on the day of the data it falls on, that nearest
        ``near`` (the middle of the view) in a file of several. ValueError,
        for the user, when it is no time."""
        start, end = float(self._full_time_axis[0]), float(self._full_time_axis[-1])
        typed = self._typed_time(text)
        if typed is None:
            raise ValueError(TYPE_A_TIME)
        if typed.day is not None:
            when = typed.on()
            if when is None:
                raise ValueError(TYPE_A_TIME)
            return (when - utc(0)).total_seconds()
        of_day = typed.clock.total_seconds()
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

    def _refuse_times(self, why, *fields):
        """What was typed into the ``fields`` cannot be shown, and ``why``: they are
        outlined until they have something else (_time_field)."""
        for field in fields:
            set_tone(field, "error")
        self.statusBar().showMessage(why, 8000)

    def onShowRange(self):
        """Show the data between the times typed (Time Range)."""
        if self._full_time_axis is None:
            return
        times = self._full_time_axis
        field = self.rangeFromEdit
        try:
            t0 = self._parse_time(field.text())
            field = self.rangeToEdit
            t1 = self._parse_time(field.text(), near=t0)
        except ValueError as e:
            self._refuse_times(str(e), field)
            return
        if t1 < t0 and t1 + 86400 <= times[-1] and self._typed_time(self.rangeToEdit.text()).day is None:
            t1 += 86400  # (from 23:00 to 01:00: of the next day)
        t0, t1 = sorted((t0, t1))
        slack = 0.1 * self._sample_dt()  # (the boxes' times are rounded)
        start = int(np.searchsorted(times, t0 - slack, "left"))
        stop = int(np.searchsorted(times, t1 + slack, "right"))
        if stop <= start:
            self._refuse_times(
                f"There is no data between those times: the file {self._file_span()}", self.rangeFromEdit, self.rangeToEdit
            )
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
        if the user would rather not (what is shown stays). A range no longer
        than one agreed to is not asked about again."""
        if stop - start > self._range_agreed:
            if not self._may_show(stop - start, "This range"):
                self._updateNavigationStats()  # (the overview's outline, if dragged)
                return False
            self._range_agreed = stop - start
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

    def onMinimapResize(self, begin, end):
        """The outline on the overview was resized, to between two places: the
        range shown becomes what it covers (Time Range), or the pages become as
        long as it is (Windowed), the first of them beginning where it does."""
        if self._full_time_axis is None:
            return
        total, places = len(self._full_time_axis), self._strip_times()
        start = max(0, min(total - 1, places.edge(begin)))
        stop = max(start + 1, min(total, places.edge(end)))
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

    def onMinimapSeek(self, place):
        """Show the part of the file at ``place`` of the overview (a click or
        drag on it)."""
        if self._full_time_axis is None:
            return

        total_samples = len(self._full_time_axis)
        target_idx = self._strip_times().sample(place)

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
            self._refuse_times(str(e), self.gotoEdit)
            return
        times = self._full_time_axis
        if not times[0] <= target <= times[-1]:
            self._refuse_times(f"That time is outside the file, which {self._file_span()}", self.gotoEdit)
            return
        self._go_to(target)

    def _go_to(self, target, mark=True):
        """Bring ``target``, a time in the file, into view: its page, or the
        range moved to it, centred on it and marked. Without ``mark`` only
        what is needed to see it: another page is shown whole, and the keys
        stay where they are."""
        times = self._full_time_axis
        index = int(np.searchsorted(times, target))
        self._goto_time = None
        if self._nav_mode == "Range" and self._range is not None:
            if not self._range[0] <= index < self._range[1]:
                # The range moves there, as long as it is
                length = self._range[1] - self._range[0]
                start = max(0, min(len(times) - length, index - length // 2))
                self._goto_time = target if mark else None
                self._show_range(start, start + length)
                return
        page = (
            max(0, (index - getattr(self, "_page_origin", 0)) // self._calculate_window_samples())
            if self._nav_mode == "Windowed"
            else 0
        )
        page = min(page, self._total_pages - 1)
        if page != self._current_page:
            self._goto_time = target if mark else None  # centered once shown (_draw_data)
            self._current_page = page
            self.loadSlice()
        else:
            self._center_on_time(target, mark)

    def _center_on_time(self, target, mark=True):
        self.canvas.center_on(target)
        if mark:
            self.canvas.mark_time(target)
            self.canvas.graphics_widget.setFocus()  # (for the keys: the time is typed)
