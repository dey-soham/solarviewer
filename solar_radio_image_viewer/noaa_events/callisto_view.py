"""
A station's own e-CALLISTO spectrum of a reported burst, for the page Radio
spectra. The burst list names stations; each keeps 15-minute FITS files, so a look
at one burst is one or two small files, fetched on asking and kept in the
day's cache.
"""

import logging
import os
import re
from datetime import datetime, timedelta
from functools import partial

import numpy as np
from PyQt5.QtCore import QRectF, pyqtSignal
from PyQt5.QtGui import QImage
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QWidget

from ..pipeline.spectra_common import clock, value_text
from ..pipeline.spectra_figures import DAY0, name_times
from ..pipeline.spectrum_canvas import frequency_text, sample_labels
from ..processing.figure_colours import colour_figure
from ..ui.download_parts import abandon
from ..ui.styles import SPACE_S, SPACE_XS, theme_manager
from ..ui.widgets import FittedCombo

from ..utils.network import not_reached
from .cache import _noaa_cache
from .day_events import burst_name
from .large_view import LEAST_SPECTRUM, LargeView
from .noaa_events import MANY_STATIONS
from .radio_spectra_tab import DATA_TIP, OPEN_AS_DATA, hhmm
from .spectrum_files import callisto_file
from .workers import Stopped, StoppableThread

logger = logging.getLogger(__name__)

MAX_FILES = 8  # two hours of a station, whatever a list says of a burst
PAD_MINUTES = 2  # around the listed times, which are to the minute
GAP_SECONDS = 5  # without a sample that make a gap in the plot: a sweep takes 0.25 s
PLOT_ROWS = 800  # on a linear frequency axis, finer than the plot
CHANNEL_HOLE = 3  # channel spacings from the nearest channel: more is a band with nothing in it
ALONE = 1.0  # seconds, or MHz: how wide the only sample is, or the only channel, as there is no next one to tell


def burst_stations(text):
    """The stations a list line names, sure ones first: a name in brackets is
    a doubtful detection."""
    names = [name.strip() for name in text.split(",") if name.strip()]
    sure = [name for name in names if not name.startswith("(")]
    doubtful = [name.strip("()") for name in names if name.startswith("(")]
    return sure + doubtful


def own_channels(freqs, data):
    """``(freqs, data)`` with each frequency once, ascending: a receiver can
    sweep one twice, and then it is their mean. Data is time x frequency."""
    unique, which = np.unique(freqs, return_inverse=True)
    if len(unique) == len(freqs):
        return unique, data.astype(float)
    totals = np.zeros((data.shape[0], len(unique)))
    np.add.at(totals, (slice(None), which), data.astype(float))
    return unique, totals / np.bincount(which)


def on_frequency_rows(freqs, shown):
    """``shown`` (channels x time, ``freqs`` ascending) on rows even in
    frequency, top row highest, each from the nearest channel: the channels of
    these receivers are not evenly spaced, and a row per channel puts a burst
    at the wrong frequency. Rows in a hole in the band are blank."""
    if len(freqs) == 1:
        return shown
    step = (freqs[-1] - freqs[0]) / PLOT_ROWS
    rows = freqs[0] + (np.arange(PLOT_ROWS) + 0.5) * step
    nearest = np.clip(np.searchsorted((freqs[:-1] + freqs[1:]) / 2, rows), 0, len(freqs) - 1)
    out = shown[nearest].astype(float)
    out[np.abs(freqs[nearest] - rows) > CHANNEL_HOLE * np.median(np.diff(freqs))] = np.nan
    return out[::-1]


class StationPlot:
    """What a station saw at ``times`` (datetime64) and ``freqs`` (MHz): ``data`` (time x
    frequency), each channel over its median. ``draw`` puts it on a figure for a file, and
    ``picture`` makes the image for the window, which asks ``told_at`` for what is under
    the pointer."""

    def __init__(self, times, freqs, data, title):
        self.title = title
        self.seconds = (times - np.datetime64("1858-11-17", "ms")) / np.timedelta64(1, "s")  # (MJD, as the viewer has them)
        self.freqs, data = own_channels(freqs, data)
        self.levels = data.T - np.median(data, axis=0)[:, None]  # channel x time
        self.span = self._ends(self.seconds)
        self.band = self._ends(self.freqs)
        self._box = QRectF()  # the plot on the picture, in its pixels

    @staticmethod
    def _ends(places):
        """What an axis goes over: from the middle of the first sample to that of the last,
        and with one alone as far as that is wide."""
        first, last = float(places[0]), float(places[-1])
        return (first, last) if last > first else (first - ALONE / 2, first + ALONE / 2)

    def draw(self, figure, title=True):
        axes = figure.add_subplot(111)
        low, high = np.percentile(self.levels, [2, 99.7])
        rows, seconds = on_frequency_rows(self.freqs, self.levels), self.seconds
        # One extent over a missing file would stretch the rest across it, and move a burst
        breaks = np.flatnonzero(np.diff(seconds) > GAP_SECONDS) + 1
        for first, last in zip(np.r_[0, breaks], np.r_[breaks, len(seconds)]):
            begin, end = self._ends(seconds[first:last])
            axes.imshow(
                rows[:, first:last], aspect="auto", extent=(self._day(begin), self._day(end), *self.band),
                cmap="viridis", vmin=low, vmax=max(high, low + 1), interpolation="nearest",
            )
        axes.set_xlim(*map(self._day, self.span))
        axes.set_ylim(*self.band)
        name_times(axes, seconds)
        axes.set_ylabel("Frequency (MHz)")
        if title:
            axes.set_title(self.title, wrap=True)
        return axes

    @staticmethod
    def _day(seconds):
        """That time on an axis of Matplotlib."""
        return DAY0 + seconds / 86400

    def picture(self, dark=False):
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        from matplotlib.figure import Figure

        figure = Figure(figsize=(11, 5), dpi=100)
        canvas = FigureCanvasAgg(figure)
        axes = self.draw(figure)
        colour_figure(figure, dark)
        figure.tight_layout()
        canvas.draw()
        width, height = canvas.get_width_height()
        box = axes.bbox
        self._box = QRectF(box.x0, height - box.y1, box.width, box.height)
        return QImage(bytes(canvas.buffer_rgba()), width, height, QImage.Format_RGBA8888).copy()

    def told_at(self, x, y):
        """The time, the frequency and the level at a place of the picture; "" beside the plot."""
        box, (begin, end), (low, high) = self._box, self.span, self.band
        if not box.contains(x, y):
            return ""
        when = begin + (x - box.left()) / box.width() * (end - begin)
        frequency = high - (y - box.top()) / box.height() * (high - low)
        at, channel = int(np.abs(self.seconds - when).argmin()), int(np.abs(self.freqs - frequency).argmin())
        known = abs(self.seconds[at] - when) <= max(GAP_SECONDS, ALONE) / 2
        if len(self.freqs) > 1:
            known &= abs(self.freqs[channel] - frequency) <= CHANNEL_HOLE * np.median(np.diff(self.freqs))
        if not known:
            return f"{clock(when, 0)} UTC · {frequency_text(frequency, 1)} · no data"
        time, frequency = sample_labels(self.seconds, self.freqs, at, channel, least=(0, 2))
        return f"{time} UTC · {frequency} · {value_text(self.levels[channel, at], 3)} over the median"


class BrokenFile(Exception):
    """A station's file that cannot be read."""


class CallistoSpectrumWorker(StoppableThread):
    """One station's spectrum around a burst. Says in one sentence why not."""

    ready = pyqtSignal(object, str)  # the QImage, its description
    failed = pyqtSignal(str)
    progress = pyqtSignal(str)

    def __init__(self, day, begin, end, station):
        super().__init__()
        self.nothing_there = False  # the archive's own answer: another try will not change it
        self.levels = None  # what the picture is made of: (focus code, times, frequencies, data, names of the files)
        self.plot = None  # and the StationPlot that made it
        self.day, self.station = day, station
        midnight = datetime(day.year, day.month, day.day)
        self.begin = midnight + timedelta(hours=begin, minutes=-PAD_MINUTES)
        self.end = midnight + timedelta(hours=end, minutes=PAD_MINUTES)

    def run(self):
        from ..radio_data_downloader.radio_data_downloader import ArchiveUnreachable

        try:
            self.ready.emit(*self.fetch())
        except Stopped:
            pass
        except LookupError as e:
            self.nothing_there = True
            self.failed.emit(str(e))
        except ArchiveUnreachable as e:
            self.failed.emit(not_reached("The e-CALLISTO archive", e))
        except OSError as e:
            logger.info("e-CALLISTO spectrum: %s", e)
            self.failed.emit("The e-CALLISTO files could not be fetched")
        except BrokenFile:
            self.failed.emit(f"The file from {self.station} could not be read")
        except Exception:  # out of a thread it would take the application along
            logger.exception("e-CALLISTO spectrum of %s", self.station)
            self.failed.emit(f"The spectrum from {self.station} could not be made")

    def _file(self, item):
        """A file of the archive, from the day's cache if it is there."""
        from ..radio_data_downloader.radio_data_downloader import fetch

        folder = _noaa_cache.get_date_cache_dir(self.day) / "callisto"
        folder.mkdir(exist_ok=True)
        path = folder / re.sub(r"\.gz$", "", item["name"], flags=re.IGNORECASE)
        if not path.exists():
            fetch(item["url"], str(path), self.check_stop_flag)
        return str(path)

    def check_stop_flag(self):
        return self.cancelled

    def fetch(self):
        from ..radio_data_downloader.radio_data_downloader import ecallisto_files, read_callisto

        self.progress.emit(f"Looking for {self.station}'s files…")
        found = ecallisto_files(self.begin, self.end, self.station)
        self.check_stop()
        if not found:
            raise LookupError(f"The archive has no file from {self.station} at this time")
        focus = found[0]["focus"]  # a station's receivers do not share a band
        found = [item for item in found if item["focus"] == focus][:MAX_FILES]
        parts = []
        for index, item in enumerate(found):
            self.progress.emit(f"File {index + 1} of {len(found)} from {self.station}…")
            path = self._file(item)
            try:
                parts.append(read_callisto(path)[:3])
            except Exception as e:  # astropy has many ways of saying it
                logger.info("e-CALLISTO file %s: %s", path, e)
                os.remove(path)
                raise BrokenFile() from e
            self.check_stop()
        if any(not np.array_equal(part[1], parts[0][1]) for part in parts):
            parts = parts[:1]  # the band changed part way through
        times = np.concatenate([part[0] for part in parts])
        data = np.concatenate([part[2] for part in parts])
        keep = (times >= np.datetime64(self.begin, "ms")) & (times <= np.datetime64(self.end, "ms"))
        if not keep.any():
            raise LookupError(f"The files from {self.station} hold nothing at this time")
        times, data = times[keep], data[keep]
        freqs = parts[0][1]
        self.levels = focus, times, freqs, data, [item["name"] for item in found]
        self.plot = StationPlot(times, freqs, data, f"{self.station} · digits over each channel's median")
        text = (
            f"{self.station}, focus code {focus}: {str(times[0])[11:19]}–{str(times[-1])[11:19]} UTC, "
            f"{freqs[0]:.0f}–{freqs[-1]:.0f} MHz, uncalibrated"
        )
        return self.plot.picture(theme_manager.is_dark), text


class CallistoView(LargeView):
    """One burst, one station at a time."""

    least = LEAST_SPECTRUM

    def __init__(self, tab):
        super().__init__(tab, "activity_burst", size=(1100, 640))
        self.tab = tab
        self.worker = None
        self.burst = self.day = None
        self._levels = None  # what the picture was made of, as callisto_file takes it
        self._plot = None
        self.save_btn.setText("Save figure…")
        self.save_btn.setToolTip("Save figure (Ctrl+S): the whole of it, for a paper, a slide or the web")
        name = QLabel("Station")
        name.setObjectName("Label")
        self.stations = FittedCombo()
        self.stations.setToolTip("The stations that reported this burst, those less sure of it last")
        self.stations.activated.connect(lambda _index: self.fetch())
        name.setBuddy(self.stations)
        choice = QWidget()
        row = QHBoxLayout(choice)
        row.setContentsMargins(0, 0, SPACE_XS, 0)
        row.setSpacing(SPACE_S)
        row.addWidget(name)
        row.addWidget(self.stations)
        self.head.add_lead(choice)
        self.again.setToolTip("Ask the archive for this station's files once more")
        self.data_btn = self.add_picture_step(OPEN_AS_DATA, self.open_as_data, main=True)
        self.data_btn.setToolTip(DATA_TIP)

    def show_burst(self, day, burst):
        begin, end, label, stations = burst
        self.day, self.burst = day, burst
        kind = burst_name(label.split(" · ")[0]) if " · " in label else burst_name("")
        self.show_name(f"{kind} at {hhmm(begin)}, {day}")
        self.set_subject(f"{kind} · {day}, {hhmm(begin)}{f' to {hhmm(end)}' if end > begin else ''}")
        self.stations.clear()
        self.stations.addItems(burst_stations(stations))
        self.stations.setEnabled(self.stations.count() > 0)
        self.fetch()

    def _leave_worker(self):
        if self.worker is not None:
            abandon(self.worker)
            self.worker = None

    def fetch(self):
        self._leave_worker()
        self.note.setText("")
        station = self.stations.currentText()
        if not station:
            self.none_came(MANY_STATIONS, again=False)
            return
        self.coming(f"Asking the archive for {station}…")
        worker = self.worker = CallistoSpectrumWorker(self.day, self.burst[0], self.burst[1], station)
        worker.progress.connect(lambda text: worker is self.worker and self.status.start(text))
        worker.ready.connect(lambda image, text: self._on_end(worker, image, text))
        worker.failed.connect(lambda reason: self._on_end(worker, None, reason))
        worker.start()

    try_again = fetch

    def _on_end(self, worker, image, said):
        if worker is not self.worker:  # (one left behind, for the station before)
            return
        if image is None:
            self.none_came(said, again=not worker.nothing_there)
            return
        self._levels, self._plot = worker.levels, worker.plot
        self.view.told_at = worker.plot.told_at
        self.note.setText(said)
        self.show_picture(image)
        self.data_btn.setVisible(self._levels is not None and self.tab.image.can_be)

    def open_as_data(self):
        station = self.stations.currentText()
        folder = _noaa_cache.get_date_cache_dir(self.day) / "callisto"
        self.tab.open_data_file(station, partial(callisto_file, station, *self._levels, str(folder)))

    def save(self):
        from ..dialogs.figure_window import save_plot  # (it writes PDF: a quarter of a second to load)
        from .save_figure import OfStation

        time = hhmm(self.burst[0]).replace(":", "")
        name = f"eCALLISTO_{self.stations.currentText()}_{self.day:%Y%m%d}_{time}"
        save_plot(self, OfStation(self.view, f"{self.stations.currentText()} · {self.head.subject.fullText()}", self._plot), name)

    def closeEvent(self, event):
        self._leave_worker()
        super().closeEvent(event)
