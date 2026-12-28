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
from PyQt5.QtCore import pyqtSignal
from PyQt5.QtGui import QImage
from PyQt5.QtWidgets import QComboBox, QHBoxLayout, QLabel, QWidget

from ..processing.figure_colours import colour_figure
from ..ui.download_parts import abandon
from ..ui.errors import show_error
from ..ui.messages import toast
from ..ui.saving import ask_save_path, save_image
from ..ui.styles import SPACE_S, SPACE_XS, theme_manager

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
SHORT_PLOT = 8  # seconds: ticks can come closer than a second under this
CHANNEL_HOLE = 3  # channel spacings from the nearest channel: more is a band with nothing in it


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
    step = (freqs[-1] - freqs[0]) / PLOT_ROWS
    rows = freqs[0] + (np.arange(PLOT_ROWS) + 0.5) * step
    nearest = np.clip(np.searchsorted((freqs[:-1] + freqs[1:]) / 2, rows), 0, len(freqs) - 1)
    out = shown[nearest].astype(float)
    out[np.abs(freqs[nearest] - rows) > CHANNEL_HOLE * np.median(np.diff(freqs))] = np.nan
    return out[::-1]


def time_labels(axes, seconds):
    """Seconds on the time axis, and tenths on a plot too short for them to
    tell one tick from the next."""
    from matplotlib.dates import DateFormatter, num2date
    from matplotlib.ticker import FuncFormatter

    if seconds < SHORT_PLOT:
        axes.xaxis.set_major_formatter(FuncFormatter(lambda x, _place: num2date(x).strftime("%H:%M:%S.%f")[:10]))
    else:
        axes.xaxis.set_major_formatter(DateFormatter("%H:%M:%S"))


def spectrum_figure(times, freqs, data, title, dark=False):
    """A QImage of a spectrum with its axes, each channel against its median:
    as it is seen, and as it is saved."""
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.dates import date2num
    from matplotlib.figure import Figure

    freqs, data = own_channels(freqs, data)
    shown = data.T
    shown = shown - np.median(shown, axis=1, keepdims=True)
    limits = np.percentile(shown, [2, 99.7])
    shown = on_frequency_rows(freqs, shown)
    figure = Figure(figsize=(11, 5), dpi=100)
    canvas = FigureCanvasAgg(figure)
    axes = figure.add_subplot(111)
    # One extent over a missing file would stretch the rest across it, and move a burst
    seconds = (times - times[0]) / np.timedelta64(1, "s")
    breaks = np.flatnonzero(np.diff(seconds) > GAP_SECONDS) + 1
    place = lambda index: date2num(times[index].astype("datetime64[ms]").astype(datetime))
    for first, last in zip(np.r_[0, breaks], np.r_[breaks, len(times)]):
        axes.imshow(
            shown[:, first:last], aspect="auto", extent=(place(first), place(last - 1), freqs[0], freqs[-1]),
            cmap="viridis", vmin=limits[0], vmax=max(limits[1], limits[0] + 1), interpolation="nearest",
        )
    axes.set_xlim(place(0), place(-1))
    axes.set_ylim(freqs[0], freqs[-1])
    axes.xaxis_date()
    time_labels(axes, seconds[-1])
    axes.set_xlabel("Time (UTC)")
    axes.set_ylabel("Frequency (MHz)")
    axes.set_title(title)
    colour_figure(figure, dark)
    figure.tight_layout()
    canvas.draw()
    width, height = canvas.get_width_height()
    return QImage(bytes(canvas.buffer_rgba()), width, height, QImage.Format_RGBA8888).copy()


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
        except ArchiveUnreachable:
            self.failed.emit("Could not reach the e-CALLISTO archive")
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
        title = f"{self.station} · {self.day} · digits over each channel's median"
        text = (
            f"{self.station}, focus code {focus}: {str(times[0])[11:19]}–{str(times[-1])[11:19]} UTC, "
            f"{freqs[0]:.0f}–{freqs[-1]:.0f} MHz, uncalibrated"
        )
        return spectrum_figure(times, freqs, data, title, theme_manager.is_dark), text


class CallistoView(LargeView):
    """One burst, one station at a time."""

    least = LEAST_SPECTRUM

    def __init__(self, tab):
        super().__init__(tab, "activity_burst", size=(1100, 640))
        self.tab = tab
        self.worker = None
        self.burst = self.day = None
        self._levels = None  # what the picture was made of, as callisto_file takes it
        name = QLabel("Station")
        name.setObjectName("Label")
        self.stations = QComboBox()
        self.stations.setSizeAdjustPolicy(QComboBox.AdjustToContents)  # the next burst's names can be longer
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
        self._levels = worker.levels
        self.note.setText(said)
        self.show_picture(image)
        self.data_btn.setVisible(self._levels is not None and self.tab.image.can_be)

    def open_as_data(self):
        station = self.stations.currentText()
        folder = _noaa_cache.get_date_cache_dir(self.day) / "callisto"
        self.tab.open_data_file(station, partial(callisto_file, station, *self._levels, str(folder)))

    def save(self):
        time = hhmm(self.burst[0]).replace(":", "")
        name = f"eCALLISTO_{self.stations.currentText()}_{self.day:%Y%m%d}_{time}.png"
        target, _ = ask_save_path(self, "Save spectrum", name, "PNG image (*.png)", ".png")
        if not target:
            return
        try:
            save_image(self.image, target, "PNG")
        except OSError as e:
            show_error(self, "Could not save the spectrum", f"The image could not be saved to:\n{target}", str(e))
            return
        toast(self, "Spectrum saved", path=target)

    def closeEvent(self, event):
        self._leave_worker()
        super().closeEvent(event)
