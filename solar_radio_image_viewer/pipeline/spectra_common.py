"""
Small pieces shared by the dynamic spectrum viewer: greying a control with
the reason, the background reader of a server's file, rebinning and noise
statistics, and times.
"""

import contextlib
import logging
import math
import os
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
from PyQt5.QtCore import pyqtSignal, QThread
from PyQt5.QtWidgets import QWidget

from ..dialogs.form import readable_number
from ..ui.value_rows import true_minus
from ..ui.widgets import DecimalSpinBox, to_type_over
from ..utils.reasons import why_failed

logger = logging.getLogger(__name__)

NAMES = 104  # pixels for the names in the viewer's panel, of which "Frequency axis" is the longest: all fields are in line
QUANTITIES = ("amplitude", "intensity", "power", "flux", "flux density")  # what files have as BUNIT that is no unit


def utc(seconds, digits=6):
    """MJD ``seconds`` (as the times are kept) as a datetime in UTC, rounded
    to ``digits`` after the point: they are good to a microsecond only, and
    written to fewer digits 38.5999995 would read 38.59."""
    return datetime(1858, 11, 17) + timedelta(seconds=round(float(seconds), digits))


def clock(seconds, digits=2, dated=False):
    """MJD ``seconds`` as the time of day, "13:00:50.25", with ``digits``
    after the point; ``dated``: its day before it. Without any it is the
    second as a clock shows it ("13:00:50"): samples often lie at half
    seconds, and rounded, two of them would read the same."""
    when = utc(seconds, digits or 3)
    text = f"{when:%H:%M:%S.%f}"[: 8 + (digits + 1 if digits else 0)]
    return f"{when:%m-%d} {text}" if dated else text


def length_text(seconds):
    """How long something is: "12.5 h", "15 min"."""
    for unit, length in (("days", 86400), ("h", 3600), ("min", 60)):
        if seconds >= 0.995 * (2 if unit == "days" else 1) * length:
            return f"{round(seconds / length, 1):g} {unit}"
    return f"{round(seconds, 1):g} s"


def times_text(first, last):
    """The stretch from ``first`` to ``last`` (MJD seconds) in words, "2023-03-11,
    13:00 to 13:15 UTC": to the second where it is short."""
    brief = last - first < 600  # (seconds: the minutes alone would say little)
    first, last = (utc(t if brief else t + 30, 0) for t in (first, last))
    shown = "%H:%M:%S" if brief else "%H:%M"
    if first == last:
        return f"{first:%Y-%m-%d}, {first:{shown}} UTC"
    if first.date() == last.date():
        return f"{first:%Y-%m-%d}, {first:{shown}} to {last:{shown}} UTC"
    return f"{first:%Y-%m-%d {shown}} to {last:%Y-%m-%d {shown}} UTC"


def time_axis_name(first, last):
    """What an axis of times from ``first`` to ``last`` (MJD seconds) is called, on
    the screen and in a figure: with the day, or both."""
    first, last = (f"{utc(at, 3):%Y-%m-%d}" for at in (first, _within_the_day(first, last)))
    return f"UTC · {first}" + (f" – {last}" if last != first else "")


def _within_the_day(first, last):
    """Where times from ``first`` on end, if ``last`` is their end: midnight, to the
    millisecond, is the end of the day before and not of the one that begins."""
    return max(first, last - 1e-3)


# Seconds between the times along an axis, from which the first with room is taken
TIME_STEPS = (1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200, 86400)


def round_times(first, last, step):
    """The times (MJD seconds) from ``first`` to ``last``, these too, that a clock
    shows every ``step`` seconds."""
    return np.arange(np.ceil(first / step - 1e-6), np.floor(last / step + 1e-6) + 1) * step


def on_one_day(times):
    """Whether all of the ``times`` (ascending) are: else the day stands before each."""
    return not len(times) or times[0] // 86400 == _within_the_day(times[0], times[-1]) // 86400


def time_step(first, last, size, room, room_of_minutes, wide):
    """Seconds between the round times that name an axis from ``first`` to ``last``
    (MJD seconds), which is ``size`` long. Each has ``room``, or ``room_of_minutes``
    where they are as short as "13:05", and always as much as the longest of them needs:
    ``wide`` says that of a text."""
    step = _step_apart(first, last, size / room, size / room_of_minutes)
    for _turn in range(3):  # (with fewer of them they may be shorter)
        names = time_texts(round_times(first, last, step), step)
        needed = max(map(wide, names), default=0)
        if len(names) < 2 or needed <= size * step / (last - first):
            break
        step = _step_apart(first, last, size / needed, size / room_of_minutes)
    if len(round_times(first, last, step)) < 2:  # (one time alone does not say how long the axis is)
        closer = next((one for one in reversed(TIME_STEPS) if one < step), step)
        names = time_texts(round_times(first, last, closer), closer)
        if max(map(wide, names), default=0) <= size * closer / (last - first):
            return closer
    return step


def _step_apart(first, last, many, many_minutes):
    """The step for at most so ``many`` times, and so ``many_minutes`` as "13:05" is."""
    least = (last - first) / many
    if TIME_STEPS[0] <= least <= TIME_STEPS[-1]:
        closer = min(least, max((last - first) / many_minutes, 60))
        step = next(step for step in TIME_STEPS if step >= closer)
        if on_one_day(round_times(first, last, step)):
            return step
        return next(step for step in TIME_STEPS if step >= least)
    unit = TIME_STEPS[-1] if least > TIME_STEPS[-1] else 1.0  # (days, or parts of a second)
    power = 10.0 ** np.floor(np.log10(least / unit))
    return unit * next(m * power for m in (1, 2, 5, 10) if m * power * unit >= least)


def time_texts(times, step):
    """``times`` (MJD seconds) that name an axis every ``step`` seconds, as short as
    that allows, with the day before them where they run into another."""
    # (parts of a second with as many digits as they need)
    digits = 0 if step >= 1 else min(6, int(np.ceil(-np.log10(step) - 1e-9)))
    day = "" if on_one_day(np.round(np.sort(times), digits)) else "%m-%d "
    try:
        times = [utc(t, digits) for t in times]
    except (OverflowError, ValueError):
        return [f"{t:.0f}" for t in times]
    if step >= 86400:
        return [f"{t:%Y-%m-%d}" for t in times]
    if step >= 1:
        return [t.strftime(day + ("%H:%M" if step >= 60 else "%H:%M:%S")) for t in times]
    return [t.strftime(day + "%H:%M:%S.%f")[: digits - 6 or None] for t in times]


def unit_in(name):
    """The unit that the ``name`` of an axis ends with, if it does: "Jy" of
    "Intensity (Jy)"."""
    return name[name.rindex("(") + 1 : -1] if name.endswith(")") and "(" in name else ""


def digits_apart(values, least=2, most=6):
    """How many digits after the point (``least`` to ``most``) tell the first
    thousand of ``values``, in seconds or in MHz, apart as they are written."""
    if values is None:
        return least
    sample = np.unique(np.asarray(values[:1000], np.float64))
    for digits in range(least, most):
        # (none: whole seconds, as a clock shows them)
        written = np.round(sample, digits) if digits else np.floor(np.round(sample, 3))
        if len(np.unique(written)) == len(sample):
            return digits
    return most


def standing_alone(known):
    """Which of the samples that are ``known`` or not no line leads to: the only one
    there is, and one between two gaps. A plot shows them as dots."""
    known = np.r_[False, known, False]
    return np.flatnonzero(known[1:-1] & ~known[:-2] & ~known[2:])


class ShortSpinBox(DecimalSpinBox):
    """A number without the zeros at its end: 15, not 15.0."""

    def textFromValue(self, value):
        return f"{value:g}"


def set_usable(control, reason=""):
    """``control`` (an action, or a widget with all in it) usable; or, for a
    ``reason``, greyed, its tooltip the reason in place of its own."""
    control.setEnabled(not reason)
    parts = [control]
    if isinstance(control, QWidget):
        parts += control.findChildren(QWidget)
    for part in parts:
        own = part.property("own_tip")  # (kept while the reason shows)
        if reason:
            if own is None:
                part.setProperty("own_tip", part.toolTip())
            part.setToolTip(reason)
        elif own is not None:
            part.setToolTip(own)
            part.setProperty("own_tip", None)


def set_tip(control, tip):
    """``control``'s own tooltip, now or, while it is greyed, once it is
    usable again."""
    if control.property("own_tip") is None:
        control.setToolTip(tip)
    else:
        control.setProperty("own_tip", tip)


def listed(parts):
    """``parts`` in a sentence: "", "a", "a and b", "a, b and c"."""
    return " and ".join(part for part in (", ".join(parts[:-1]), *parts[-1:]) if part)


def file_stem(path):
    """The name of the FITS file ``path`` without its folder and extension
    (compressed or not): what files made from it are named after."""
    name = os.path.basename(str(path))
    for ending in (".gz", ".fz"):
        if name.lower().endswith(ending):
            name = name[: -len(ending)]
    stem, extension = os.path.splitext(name)
    return stem if extension.lower() in (".fits", ".fts", ".fit") else name


def write_replacing(path, write, cancelled):
    """``write(name)`` to a name beside ``path``, which it then replaces, or
    (if ``cancelled`` meanwhile) leaves as it was; off the GUI thread."""
    from ..ui.background import Cancelled

    # (the name's end stays: Matplotlib takes the format from it)
    folder, name = os.path.split(path)
    partial = os.path.join(folder, f".part-{name}")
    try:
        write(partial)
        if cancelled():
            raise Cancelled()
        os.replace(partial, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(partial)
        raise


def value_text(value, digits=4):
    """``value`` as the window writes it: "−0.0283", "4.97 × 10⁷"."""
    return true_minus(readable_number(value, digits))


def value_words(name, value, unit=""):
    """A ``value`` for a status line (ui/status_line.Word): what it is, the number, its unit."""
    return (name, value_text(value), unit) if math.isfinite(value) else (name, "no data")


def value_texts(values, apart=math.inf, largest=0.0):
    """``values`` as a colorbar writes them, all in one way: "5,000", and from
    a million on "4.97 × 10⁷". They have three digits, or as many more as they
    need to stand where they are between the next ones: 102.5 is not "102"
    before 105. Of an axis that is written in parts, ``apart`` is from one of
    its values to the next and ``largest`` the largest of all."""
    steps = np.diff(sorted({float(v) for v in values if np.isfinite(v)}))
    if len(steps):  # (what was worked out as 5.6e-17, between -0.1 and 0.1, is zero)
        values = [0.0 if abs(v) < 1e-12 * steps.min() else v for v in values]
    known = {float(v) for v in values if np.isfinite(v)}
    largest = max([largest, *map(abs, known)])
    powers = largest > 0 and not 1e-3 <= largest < 1e6
    room = {v: 0.02 * min([apart, *(abs(v - other) for other in known if other != v)]) for v in known}
    digits = next((n for n in range(3, 15) if all(abs(float(f"{v:.{n}g}") - v) <= room[v] for v in known)), 15)
    return [true_minus(readable_number(v, digits, powers)) for v in values]


def limit_texts(low, high):
    """Two limits as their fields have them, to be typed over: four digits,
    or as many more as it takes to say where they are (1234567 to 1234577,
    not twice 1.235e6); below a million without a power of ten."""
    for digits in (4, 7, 10, 13):
        texts = [to_type_over(float(f"{v:.{digits}g}"), max(6, digits)) for v in (low, high)]
        if not high > low or all(abs(float(text) - v) <= 0.01 * (high - low) for text, v in zip(texts, (low, high))):
            break
    return texts


def folder_apart(path, others):
    """The folder of ``path``, with as many of those it lies in as tell it
    from the folders of ``others``: "spectra", or "day1/spectra"."""
    parts = Path(path).parent.parts
    others = [Path(other).parent.parts for other in others]
    count = next((n for n in range(1, len(parts)) if all(parts[-n:] != p[-n:] for p in others)), len(parts))
    return os.path.join(*parts[-count:])


AUTO = "auto"  # without the channels that have interference (spectra_range.py)
# The percentiles between which each rule for the range puts the colours
PERCENTILES = {
    AUTO: (0.5, 99.5),
    "0-100%": (0.0, 100.0),
    "0.1-99.9%": (0.1, 99.9),
    "0.5-99.5%": (0.5, 99.5),
    "1-99%": (1.0, 99.0),
    "5-95%": (5.0, 95.0),
}


def log_steepness(low, high):
    """How steep the Log scale is between two limits: the a of
    log(1 + a x) / log(1 + a), with x from 0 at ``low`` to 1 at ``high``.
    Over more than a decade that is the logarithm of the values (equal ratios
    are equal steps of colour); over less, and from zero or below, which have
    none, the curve of one decade."""
    return min(max(high / low - 1.0, 9.0), 1e6) if low > 0 else 9.0


def dark_in_linear(values, low, high):
    """Whether colours in proportion to the values, between two limits, would
    leave most of ``values`` (none of them NaN) black: half of them in the
    lowest fiftieth of the colours, as where interference is thousands of
    times stronger than the Sun."""
    return bool(0 < low < high and values.size and np.median(values) - low < 0.02 * (high - low))


class _RemoteRead(QThread):
    """Does ``work()``, which reads from the server or the disk or reckons for
    a while, in the background. Kept until it has ended, and by no window (a
    QThread dropped while it runs, as by a window that is closed, aborts the
    application)."""

    done = pyqtSignal(object)
    failed = pyqtSignal(str)
    progress = pyqtSignal(object, object)  # (done bytes, total bytes)
    _running: set = set()

    def __init__(self, work):
        super().__init__()
        self._work = work
        self.stopped = False
        self.task = None  # the Activity saying so, if any
        self._running.add(self)
        self.finished.connect(lambda: self._running.discard(self))

    def stop(self):
        """Stop (at the next read) and stop saying so: what is left of it
        is thrown away."""
        self.stopped = True
        if self.task is not None:
            self.task.finish()

    def run(self):
        from ..remote.remote_fits import reporting

        try:
            with reporting(self.progress.emit, lambda: self.stopped):
                result = self._work()
        except Exception as e:
            if not self.stopped:
                logger.error("Work on the spectrum failed: %r", e)
                self.failed.emit(why_failed(e))
            return
        if not self.stopped:
            self.done.emit(result)


def rebin(data, factor, axis):
    """Means of blocks of ``factor`` samples along ``axis`` (NaN ignored; the
    last block may be shorter); 1-D axes and 2-D data alike."""
    if factor <= 1 or data.shape[axis] <= 1:
        return data
    starts = np.arange(0, data.shape[axis], factor)
    finite = np.isfinite(data)
    sums = np.add.reduceat(np.where(finite, data, 0), starts, axis=axis, dtype=np.float64)
    counts = np.add.reduceat(finite, starts, axis=axis, dtype=np.int64)
    with np.errstate(invalid="ignore", divide="ignore"):
        means = sums / counts
    return means.astype(data.dtype if data.dtype.kind == "f" else np.float64)


def _local_block_stats(image, time_dim, skip):
    """(mean, max) of each block of ``skip`` time samples of a local image
    (every sample read, in blocks; progress and stopping as set by
    remote_fits.reporting)."""
    from ..remote.remote_fits import Cancelled, block_stats, current_reporting

    progress, cancelled = current_reporting()
    nt = image.shape[0] if time_dim == 0 else image.shape[1]
    nf = image.shape[1] if time_dim == 0 else image.shape[0]
    nb = -(-nt // skip)
    mean = np.empty((nb, nf), np.float32)
    peak = np.empty((nb, nf), np.float32)
    per = max(1, (16_000_000 // nf) // skip)  # blocks per read
    for b0 in range(0, nb, per):
        if cancelled and cancelled():
            raise Cancelled()
        b1 = min(b0 + per, nb)
        s, e = b0 * skip, min(b1 * skip, nt)
        raw = image[s:e, :] if time_dim == 0 else image[:, s:e].T
        x = np.array(raw, dtype=np.float32)
        x[np.isinf(x)] = np.nan
        mean[b0:b1], peak[b0:b1] = block_stats(x, skip)
        if progress:
            progress(e * nf * 4, nt * nf * 4)
    return mean, peak


def read_rows(image, time_dim, start=0, stop=None, step=1):
    """Time samples ``start:stop:step`` of ``image`` as (time, freq) float32
    (a copy; infinities become NaN). A local image is read in blocks, and a
    server's in pieces, so progress and stopping work as set by
    remote_fits.reporting. No Qt: runs off the GUI thread."""
    from ..remote.remote_fits import Cancelled, current_reporting

    stop = image.shape[time_dim] if stop is None else stop
    if hasattr(image, "min_step"):  # on a server (the read reports by itself)
        raw = image[start:stop:step, :] if time_dim == 0 else image[:, start:stop:step].T
        data = np.array(raw, dtype=np.float32)
    else:
        progress, cancelled = current_reporting()
        rows = range(start, stop, step)
        nf = image.shape[1 - time_dim]
        data = np.empty((len(rows), nf), np.float32)
        per = max(1, 16_000_000 // nf)
        for i in range(0, len(rows), per):
            if cancelled and cancelled():
                raise Cancelled()
            j = min(i + per, len(rows))
            s, e = rows[i], rows[j - 1] + 1
            data[i:j] = image[s:e:step, :] if time_dim == 0 else image[:, s:e:step].T
            if progress:
                progress(j * nf * 4, len(rows) * nf * 4)
    data[np.isinf(data)] = np.nan
    return data


def read_view(image, time_dim, total_samples, whole):
    """What showing ``image`` takes from the file: (k, every k-th time sample
    of the file, all of it if ``whole`` else None). The overview is a few
    thousand samples, for the strip, the preview of a page being read and the
    file's bandpass."""
    skip = max(1, total_samples // 2000)
    if hasattr(image, "min_step"):
        # Few enough separate reads from the server
        skip = max(skip, image.min_step(time_dim))
    overview = read_rows(image, time_dim, step=skip)
    return skip, overview, read_rows(image, time_dim) if whole else None


def _channel_medians(data):
    """Median over time (axis 0) of each channel, without its NaNs; NaN for
    channels without values. (By sorting each channel in a row of its own, which
    takes a third of the time that np.nanmedian does, for the same numbers.)"""
    rows = np.array(data.T, dtype=data.dtype.newbyteorder("="), order="C")
    with_values = np.flatnonzero(np.isfinite(rows).any(axis=1))
    rows.sort(axis=1)  # (NaNs last)
    count = rows.shape[1] - np.isnan(rows).sum(axis=1)[with_values]
    low, high = rows[with_values, (count - 1) // 2], rows[with_values, count // 2]
    medians = np.full(len(rows), np.nan, dtype=np.float64)
    with np.errstate(over="ignore", invalid="ignore"):  # (of two values that are infinite, or nearly)
        medians[with_values] = np.where(low == high, low, (low + high) / 2)
    return medians
