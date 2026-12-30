"""
Dynamic Spectra Dialog

Turns Measurement Sets (a folder of subband MS, one MS with all channels, or
several) into a dynamic spectrum FITS file, on this computer or on an SSH
server (directly or through Slurm).

The science and the reading of the MS are in ``make_dynamic_spectra.py``, a
single file run in a subprocess here (so casacore never meets Qt) or piped to
the server's container; of it, only the planning is used in this process (it
needs no casacore), to tell what a run will make. The ssh, Slurm and container
mechanics are in ``remote_dynspec.py``. This file is the interface only: the
module-level functions at the top are its logic (no Qt), the classes below are
the window.
"""

import json
import math
import os
import posixpath
import queue
import re
import shlex
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta
from functools import lru_cache

import numpy as np
from PyQt5.QtCore import QCoreApplication, QEvent, QPoint, QSettings, Qt, QThread, QTimer, QUrl, pyqtSignal
from PyQt5.QtGui import QImage, QKeySequence
from PyQt5.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QAbstractSpinBox,
    QApplication,
    QButtonGroup,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLineEdit,
    QListView,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QShortcut,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QTreeView,
    QVBoxLayout,
    QWidget,
)

from ..utils.reasons import NO_ANSWER, because, capital, clause, ended, not_installed, sentence, why_failed
from . import install_hint
from .make_dynamic_spectra import (
    BYTES_PER_CELL,
    FREQ_TOL_HZ,
    MANY_SUBBANDS,
    MAX_ARRAY_BYTES,
    MAX_COLUMNS,
    pick_correlations,
    plan_columns,
    time_grid,
)
from .dynamic_spectra_parts import (
    Coverage,
    EarlierJob,
    Facts,
    FieldNote,
    Page,
    PlotPicture,
    Remark,
    from_to,
    stacked,
)
from .viewer_link import ViewerLink
from ..remote.file_cache import server_name
from ..ui.activity import begin_activity
from ..ui.app import apply_theme
from ..ui.background import Cancelled, run_in_thread
from ..ui.controls import FOLD_MS, Section, Switch
from ..ui.empty_canvas import Small, Start
from ..ui.errors import ask, message_box
from ..ui.file_viewer import EmptyPage
from ..ui.icons import add_clear_button, add_icon
from ..ui.indicator import in_words
from ..ui.messages import not_opened
from ..ui.recent_files import RecentList
from ..ui.saving import told_path
from ..ui.styles import SPACE_L, SPACE_S, SPACE_XL, SPACE_XS, set_tone, theme_manager
from ..ui.widgets import (
    DecimalSpinBox,
    ElidedLabel,
    PathEdit,
    as_typed,
    discard,
    elided_path,
    link_button,
    segmented,
    toggle_row,
)
from ..ui.work_window import WorkWindow
from ..utils.own_process import own_environment, working_folder
from ..utils.sizes import progress_text, size_text
from ..utils.typed_times import TYPE_A_TIME, typed_time
from ..utils.words import counted, duration, listed, roughly

ENGINE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "make_dynamic_spectra.py")

# The products a spectrum can be made of, besides Stokes I (the mean of the first
# or the last pair of LINEAR or CIRCULAR); as make_dynamic_spectra.POL_CHOICES
LINEAR, CIRCULAR, STOKES = ("XX", "YY", "XY", "YX"), ("RR", "LL", "RL", "LR"), ("Q", "U", "V")
PRODUCTS = LINEAR + CIRCULAR + STOKES
DIRECT_SERVER_CPUS = 8  # processes for a direct run on a shared login node
# How fast the engine reads, in bytes per second: each process at best (as
# remote_dynspec.THROUGHPUT_BYTES_PER_S_PER_CPU, measured), and all of them
# together from a hard disk
READ_BYTES_PER_S_PER_CPU = 68e6
SLOW_DISK_BYTES_PER_S = 150e6
DEFAULT_CHUNK_MB = 128
SLURM_DEFAULT_CPUS = 8
DEFAULT_LIMIT_S = 4 * 3600  # a Slurm job's time limit where there is no estimate
_MJD_EPOCH = datetime(1858, 11, 17)
_TERMINAL = ("DONE", "FAILED", "CANCELLED")
SCAN_CLOCK_AFTER_S = 3  # a scan shows how long it has been going after this long
SETTINGS_AFTER_S = 0.9  # ... and does not keep the settings waiting for longer than this
LONG_RUN_S = 20  # from this long, a run tells how fast this computer reads
SUBMIT_WAIT_MS = 90000  # how long a close waits for the server to answer about a job just started
# How long "Opening the viewer…" lasts: the viewer gives no sign when it is up,
# and its window takes this long at worst
VIEWER_START_MS = 4000

# the run state of the window (one place decides what may be pressed)
IDLE, STARTING, LOCAL, REMOTE, DOWNLOADING = "idle", "starting", "local", "remote", "downloading"
# which baselines count: those of some lengths, all, or none (the autocorrelations alone)
BY_LENGTH, EVERY_ONE, AUTOCORR = "length", "every one", "autocorrelations"
MEASUREMENT_SETS = RecentList("recent_measurement_sets")  # read lately on this computer
LATELY = 8  # of them in the menu, at most
LEAST_FIELD = 64  # pixels


# ----------------------------------------------------------------------------
# Logic (no Qt)
# ----------------------------------------------------------------------------


def parse_svds_line(line):
    """(kind, value) of one line of the engine's output.

    kind is INFO or SUMMARY (value a dict), PROGRESS (value (done, total)),
    WARN, ERROR or RESULT (value the text), or TEXT (any other line, value
    the line). A malformed protocol line is returned as TEXT.
    """
    line = line.rstrip("\r\n")
    if not line.startswith("SVDS "):
        return "TEXT", line
    kind, _, rest = line[5:].partition(" ")
    rest = rest.strip()
    try:
        if kind in ("INFO", "SUMMARY"):
            value = json.loads(rest)
            if isinstance(value, dict):
                return kind, value
        elif kind == "PROGRESS":
            done, total = rest.split()[:2]
            return kind, (int(float(done)), int(float(total)))
        elif kind in ("WARN", "ERROR", "RESULT"):
            return kind, rest
    except (ValueError, TypeError):
        pass
    return "TEXT", line


class RunLog:
    """What a run has said so far, fed line by line (the same for a local
    process and a server job)."""

    # casacore prints these from every process, harmlessly (an old leap-second table)
    # (also when casacore prefixes them with a timestamp and SEVERE/INFO/WARN, and
    # for the continuation lines that carry only the second half of the message)
    NOISE = re.compile(
        r"MeasTable::|Leap second table|TAI_UTC|Until the table is updated"
        r"|times and coordinates derived from UTC could be wrong"
        r"|\(see the CASA documentation or your system admin\)"
    )

    def __init__(self):
        self.done = 0
        self.total = 0
        self.info = {}
        self.warnings = []
        self.errors = []
        self.result = None
        self.noise_seen = False

    def feed(self, line):
        """Take in ``line``; the text to show in the log for it, or None
        (progress lines are not shown)."""
        kind, value = parse_svds_line(line)
        if kind == "PROGRESS":
            done, total = value
            if total >= self.total:
                self.total = total
                self.done = max(self.done, min(done, total))
            return None
        if kind == "INFO":
            self.info.update(value)
            return info_text(value)
        if kind == "WARN":
            self.warnings.append(value)
            return "Warning: " + value
        if kind == "ERROR":
            self.errors.append(value)
            return "Error: " + value
        if kind == "RESULT":
            self.result = value
            return "Result: " + value
        if self.NOISE.search(value):
            if self.noise_seen:
                return None
            self.noise_seen = True
            return ("Note: casacore says its leap-second table is out of date; "
                    "this does not change the result (repeats are hidden).")
        return value if value.strip() else None


def run_stage_text(log):
    """What a run is doing where no percentage says it (``log`` a RunLog), or
    "": the rows take the bar to 100%, and the writing comes after them."""
    stage = log.info.get("stage")
    if stage == "writing":
        return "Writing the FITS file"
    if stage == "plotting":
        return "Drawing the plot"
    if stage == "done":
        return "Finishing"
    if log.total > 0:
        return "Finishing the spectrum" if log.done >= log.total else ""
    if stage == "reading":
        return f"Opening {count_sets(log.info.get('found'))}"
    if stage in ("inputs", "plan"):
        return "Preparing the data"
    return ""


def count_sets(n):
    """"the Measurement Set" or "18 Measurement Sets"."""
    return f"{n:,} Measurement Sets" if n and n != 1 else "the Measurement Set" if n else "the Measurement Sets"


def info_text(info):
    """An INFO of the engine in words, for the log."""
    try:
        stage = info["stage"]
        if stage == "reading":
            return f"Opening {count_sets(info['found'])}."
        if stage == "inputs":
            names = info["first"] + (f" to {info['last']}" if info["readable"] > 1 else "")
            return f"Opened {info['readable']} of {info['found']}: {names}, {info['rows']:,} rows."
        if stage == "plan":
            how = "one for each subband" if info["freqres"] == "subband" else (
                f"{info['chanavg']} averaged into each" if info["chanavg"] > 1 else "as in the data")
            what = ("Stokes " if info["pol"] in ("I", *STOKES) else "") + info["pol"]
            only = ", of the autocorrelations alone" if info["autocorr"] else ""
            return (f"Making {info['ntime']:,} times of {info['binwidth']:g} s × {info['nfreq']:,} channels ({how}), "
                    f"{info['fmin_mhz']:.3f} to {info['fmax_mhz']:.3f} MHz, in {what}{only}, from the "
                    f"{' and '.join(info['datacol'])} column of {count_sets(info['ms'])}, on "
                    f"{counted(info['ncpu'], 'CPU')}.")
        if stage == "writing":
            return "Writing the FITS file."
        if stage == "plotting":
            return "Drawing the plot."
        if stage == "done":
            read, uvcut = info["samples"], info["uvcut"]
            cut = f", and {percent(uvcut / read)} outside the range of baselines" if uvcut else ""
            return (f"Of {read:,} samples (rows × channels), {percent(info['flagged'] / read)} were flagged{cut}. "
                    f"The spectrum is {percent(info['filled_fraction'])} filled.")
    except (KeyError, TypeError, ZeroDivisionError):
        pass  # (part of it: as it came)
    return "Info: " + ", ".join(f"{k} = {_short(v)}" for k, v in info.items())


def percent(share):
    """E.g. "12%", "0.4%"; what is not quite all or nothing is not rounded to it."""
    if share <= 0 or share >= 1:
        return "none" if share <= 0 else "100%"
    value = 100 * share
    if value < 0.1 or value > 99.9:
        return "less than 0.1%" if value < 0.1 else "more than 99.9%"
    return f"{value:.1f}%" if value < 1 or value > 99 else f"{value:.0f}%"


# why Slurm keeps a job waiting -> the same in words
_WAITS = {
    "Priority": "other jobs go first",
    "Resources": "there is no room for it yet",
    "PartitionTimeLimit": "its time limit is longer than the partition allows",
    "ReqNodeNotAvail": "the computers it needs are not to be had",
    "JobHeldUser": "it is held back by its owner",
    "JobHeldAdmin": "it is held back by an administrator",
    "QOSMaxJobsPerUserLimit": "as many jobs of yours run as may at a time",
    "AssocMaxJobsLimit": "as many jobs of yours run as may at a time",
}


def queue_text(reason):
    """Why a job waits in the queue, after the words that it does: in words where
    they are known, with Slurm's own in brackets."""
    if not reason:
        return ""
    words = _WAITS.get(reason.split(",")[0].strip("() "))
    return f": {words} ({reason})" if words else f" ({reason})"


def _short(value):
    text = json.dumps(value) if isinstance(value, (dict, list)) else str(value)
    return text if len(text) <= 80 else text[:77] + "…"


class ProgressTracker:
    """Estimates the time left from progress reports (done of total)."""

    WINDOW = 45.0  # seconds of recent speed the estimate follows

    def __init__(self, start=None):
        self.start = time.monotonic() if start is None else start
        self.samples = []  # (time, done)
        self.total = 0

    def update(self, done, total, now=None):
        now = time.monotonic() if now is None else now
        self.total = total
        if not self.samples or done != self.samples[-1][1]:
            self.samples.append((now, done))
        cutoff = now - self.WINDOW
        while len(self.samples) > 2 and self.samples[1][0] < cutoff:
            self.samples.pop(0)

    def fraction(self):
        if self.total <= 0 or not self.samples:
            return None
        return min(1.0, self.samples[-1][1] / self.total)

    def eta(self, now=None):
        """Seconds left, or None while it can't be told (nothing done yet)."""
        if self.total <= 0 or not self.samples:
            return None
        done = self.samples[-1][1]
        if done <= 0:
            return None
        if done >= self.total:
            return 0.0
        now = time.monotonic() if now is None else now
        t0, d0 = self.samples[0]
        t1, d1 = self.samples[-1]
        if len(self.samples) < 2 and t1 - self.start < 3.0:
            return None  # too early (or a job picked up half way) to tell
        if d1 > d0 and t1 > t0:
            rate = (d1 - d0) / (t1 - t0)  # recent speed
        else:
            rate = done / max(t1 - self.start, 1e-6)  # since the start
        if rate <= 0:
            return None
        return max(0.0, (self.total - done) / rate - (now - t1))


def format_clock(seconds):
    """mm:ss, or h:mm:ss."""
    seconds = int(max(0, seconds))
    hours, rest = divmod(seconds, 3600)
    return f"{hours}:{rest // 60:02d}:{rest % 60:02d}" if hours else f"{rest // 60:02d}:{rest % 60:02d}"


def format_count(n):
    n = float(n or 0)
    for unit, size in (("billion", 1e9), ("million", 1e6)):
        if n >= size:
            return f"{n / size:.1f} {unit}"
    return f"{n:,.0f}"


def mjd_seconds_to_text(seconds):
    """UTC as 2023-03-10 10:00:00 for MJD seconds."""
    try:
        return (_MJD_EPOCH + timedelta(seconds=float(seconds))).strftime("%Y-%m-%d %H:%M:%S")
    except (OverflowError, ValueError, TypeError):
        return "?"


def parse_time_text(text):
    """MJD seconds for a time with its day, a day alone or a number (MJD seconds;
    below 1e6 MJD days, as the engine reads it); None if blank.
    Raises ValueError with a message for the user."""
    text = (text or "").strip()
    if not text:
        return None
    typed = typed_time(text)
    when = typed and typed.on()
    if when is not None:
        return (when - _MJD_EPOCH).total_seconds()
    try:
        value = float(text)
    except ValueError:
        value = None
    if value is None or not math.isfinite(value) or value < 0:
        raise ValueError(TYPE_A_TIME)
    return value * 86400.0 if value < 1e6 else value


def full_time(text, first, last):
    """What was typed as the engine reads it: a time of day alone with the date it
    has in data that runs from ``first`` to ``last`` (MJD seconds, None if not
    known), and any other text, a number too, as it is."""
    text = (text or "").strip()
    typed = typed_time(text)
    if typed is None:
        return text
    if typed.day is not None:
        when = typed.on()
        return text if when is None else when.isoformat()
    if first is None or last is None:
        return text
    seconds = typed.clock.total_seconds()
    # of the days of the data, the one on which it falls in the data or nearest to it
    at = min((day * 86400 + seconds for day in range(int(first // 86400), int(last // 86400) + 1)),
             key=lambda t: max(first - t, t - last, 0))
    return (_MJD_EPOCH + timedelta(seconds=at)).isoformat()


def typed_path(text):
    """The path that ``text``, typed or pasted, names: without the quotes a
    shell or a file manager puts round it, a file:// address as its path. "~"
    stays: it may be the server's home folder."""
    text = text.strip().strip("'\"").strip()
    return QUrl(text).toLocalFile() if text.startswith("file:") else text


def split_paths(text):
    """The paths in the Data field, separated by ";" or new lines."""
    return [path for path in map(typed_path, re.split(r"[;\n]", text or "")) if path]


def is_ms_name(path):
    """Whether ``path`` is named like a Measurement Set (.ms in any case)."""
    return path.rstrip("/\\").lower().endswith(".ms")


def default_output_path(paths, remote=False, writable=True, home=None):
    """The output FITS path offered for ``paths``: next to the data, or in
    ``home`` when the data's folder isn't writable."""
    mod = posixpath if remote else os.path
    if not paths:
        return ""
    first = paths[0].rstrip("/\\")
    if is_ms_name(first) or len(paths) > 1:
        folder = mod.dirname(first)
        stem = mod.basename(first)
        if is_ms_name(first):
            stem = stem[:-3]
        if len(paths) > 1:
            stem = mod.basename(folder) or stem
    else:
        folder, stem = first, mod.basename(first)
    stem = stem or "dynamic_spectrum"
    if not writable and home:
        folder = home
    return mod.join(folder or home or ".", f"{stem}_dynspec.fits")


def range_text(low, high, unit=""):
    """The two ends of a range in words, of which one may be ""; "" for none."""
    return (f"{low} to {high}{unit}" if low and high else f"from {low}{unit}" if low
            else f"to {high}{unit}" if high else "")


def told_folder(folder):
    """``folder`` as a message says it."""
    told = told_path(folder)
    return "your home folder" if told == "~" else told


def default_download_dir():
    """Where a downloaded result goes unless told otherwise: ~/Downloads if it exists."""
    home = os.path.expanduser("~")
    folder = os.path.join(home, "Downloads")
    return folder if os.path.isdir(folder) else home


def plot_path_for(fits_path, remote=False):
    """The PNG beside ``fits_path`` (its extension replaced, whatever its case)."""
    mod = posixpath if remote else os.path
    return mod.splitext(fits_path)[0] + ".png"


def _first(d, *names, default=None):
    for name in names:
        if name in d and d[name] is not None:
            return d[name]
    return default


def _range(d, lo_names, hi_names, pair_names):
    """(lo, hi) from separate keys or a two-item list, or (None, None)."""
    pair = _first(d, *pair_names)
    if not (isinstance(pair, (list, tuple)) and len(pair) == 2):
        pair = _first(d, *lo_names), _first(d, *hi_names)
    known = all(v is not None and math.isfinite(v) for v in pair)
    return tuple(pair) if known else (None, None)


def normalize_summary(raw):
    """The engine's ``--list`` summary as one dict the window reads:

    count, items (name, path, nrow, nchan, nspw, fmin, fmax in MHz, windows
    [(fmin, fmax, channels, correlation types), ...] of its spectral windows,
    tmin, tmax in MJD seconds, step (s) between its times, bytes, storage),
    nchan, nspw, fmin, fmax, tmin, tmax, bytes, rows, corr (the correlations
    found), overlapping (names). Missing facts are None, 0 or empty.
    """
    raw = raw or {}
    entries = _first(raw, "ms", "ms_list", "items", "files", default=[]) or []
    items = []
    for e in entries:
        fmin, fmax = _range(
            e, ("fmin_mhz", "freq_min_mhz", "fmin"), ("fmax_mhz", "freq_max_mhz", "fmax"),
            ("freq_range_mhz", "freq_mhz", "freq_range"),
        )
        tmin, tmax = _range(
            e, ("tmin_mjds", "tmin", "time_min", "tstart"), ("tmax_mjds", "tmax", "time_max", "tend"),
            ("time_range_mjd_s", "time_range", "time_mjd_s"),
        )
        items.append(
            {
                "name": _first(e, "name", default=os.path.basename(str(e.get("path", "")))),
                "path": _first(e, "path", default=""),
                "nrow": int(_first(e, "nrow", "nrows", "rows", default=0) or 0),
                "nchan": int(_first(e, "nchan", "nchans", "channels", default=0) or 0),
                "nspw": int(_first(e, "nspw", default=1) or 1),
                "fmin": fmin,
                "fmax": fmax,
                "tmin": tmin,
                "tmax": tmax,
                "step": float(e.get("step_s") or 0),
                "bytes": int(_first(e, "bytes", "size", default=0) or 0),
                "windows": [tuple(w) for w in e.get("windows") or []],
                "storage": str(e.get("storage") or ""),
            }
        )
    fmin, fmax = _range(
        raw, ("fmin_mhz", "freq_min_mhz", "fmin"), ("fmax_mhz", "freq_max_mhz", "fmax"),
        ("freq_range_mhz", "freq_mhz", "freq_range"),
    )
    tmin, tmax = _range(
        raw, ("tmin_mjds", "tmin", "time_min"), ("tmax_mjds", "tmax", "time_max"),
        ("time_range_mjd_s", "time_range", "time_mjd_s"),
    )
    if fmin is None:
        lows = [i["fmin"] for i in items if i["fmin"] is not None]
        highs = [i["fmax"] for i in items if i["fmax"] is not None]
        fmin, fmax = (min(lows), max(highs)) if lows and highs else (None, None)
    if tmin is None:
        lows = [i["tmin"] for i in items if i["tmin"] is not None]
        highs = [i["tmax"] for i in items if i["tmax"] is not None]
        tmin, tmax = (min(lows), max(highs)) if lows and highs else (None, None)
    return {
        "count": int(_first(raw, "count", "n_ms", "nms", default=len(items)) or len(items)),
        "items": items,
        "nchan": int(_first(raw, "nchan", "total_channels", "nchan_total",
                            default=sum(i["nchan"] for i in items)) or 0),
        "nspw": int(_first(raw, "nspw", "total_spw", default=sum(i["nspw"] for i in items)) or 0),
        "fmin": fmin,
        "fmax": fmax,
        "tmin": tmin,
        "tmax": tmax,
        "bytes": int(_first(raw, "bytes", "total_bytes", default=sum(i["bytes"] for i in items)) or 0),
        "rows": int(_first(raw, "est_rows", "rows", "nrow", "total_rows",
                           default=sum(i["nrow"] for i in items)) or 0),
        "corr": [c for c in ("I", *PRODUCTS) if any(c in (e.get("corr") or ()) for e in entries)],
        "overlapping": overlapping(items),
        "failed": [
            f"{os.path.basename(f['path'])}: {f['error'].replace(f['path'], os.path.basename(f['path']))}"
            for f in (raw.get("failed") or [])
        ],
    }


def overlapping(items):
    """The names of the Measurement Sets among ``items`` that cover channels and
    times of another one, two that belong together first: a beam on a second
    source or a copy in the same folder, which the engine averages in."""
    windows = sorted((*w[:2], i["tmin"], i["tmax"], i["step"], n)
                     for n, i in enumerate(items) if i["tmin"] is not None for w in i["windows"])
    if not windows:
        return []
    fmin, fmax, start, end, step, ms = np.array(windows).T
    pair, others = [], np.zeros(len(items), bool)
    for k, stop in enumerate(np.searchsorted(fmin, fmax + FREQ_TOL_HZ / 1e6, "right")):  # (those that begin below its end)
        near = slice(k + 1, stop)
        shared = np.minimum(end[near], end[k]) - np.maximum(start[near], start[k])
        same = (start[near] == start[k]) & (end[near] == end[k])
        # (parts of one observation may share the time at which it was cut)
        found = ms[near][(ms[near] != ms[k]) & (same | (shared > np.maximum(step[near], step[k])))].astype(int)
        if len(found):
            pair = pair or [int(ms[k]), int(found[0])]
            others[found] = others[int(ms[k])] = True
    others[pair] = False
    return [items[n]["name"] for n in (*pair, *np.flatnonzero(others))]


def effective_chanavg(freqres, spin_value):
    """What the window sends as --chanavg: the number above 1 when averaging is
    chosen; 1 for "Every channel" (that switches the engine's column cap off);
    otherwise None (auto: the engine averages only when there are very many)."""
    if spin_value and int(spin_value) > 1:
        return int(spin_value)
    return 1 if freqres == "channel" else None


@lru_cache(maxsize=8)
def _plan_bands(bands, freqres, chanavg, start, end):
    """The engine's own planning of the spectral windows ``bands`` ((fmin,
    fmax, channels) each, in MHz; their channels are evenly spaced): ({band:
    its plan, None with no channel from ``start`` to ``end`` MHz}, "subband"
    or "channel", how many channels are averaged into one)."""
    channels = [np.linspace(fmin, fmax, n) * 1e6 for fmin, fmax, n in bands]
    plans, _, mode, factor = plan_columns(channels, freqres, chanavg, start, end)
    return dict(zip(bands, plans)), mode, factor


def _plan(summary, p):
    """What the engine reads of the data with the settings ``p``: ([(item,
    the plans of its spectral windows that are used), ...], mode, factor), as
    _plan_bands; an MS without the product in the frequency range is not used."""
    bands = dict.fromkeys(w[:3] for i in summary["items"] for w in i["windows"])  # (data cut in time has each often)
    plans, mode, factor = _plan_bands(
        tuple(bands), p.get("freqres", "auto"), p.get("chanavg") or 0, p.get("startfreq"), p.get("endfreq"))
    used = []
    for item in summary["items"]:
        its = [plans[w[:3]] for w in item["windows"] if plans[w[:3]] and pick_correlations(w[3], p.get("pol", "I"))]
        if its:
            used.append((item, its))
    return used, mode, factor


def auto_freq_plan(summary, p):
    """(channels, text): how many frequency channels the output will have with
    the settings ``p``, and a few words on how they are made."""
    used, mode, factor = _plan(summary, p)
    if not used:
        pol = p.get("pol", "I")
        return 0, f"no {'channel of the' if pol == 'I' else pol} data lies in the frequency range"
    channels = len(np.unique(np.concatenate([plan["cols"] for _, plans in used for plan in plans])))
    if mode == "subband":
        return channels, "one per subband" if summary["count"] > 1 else "one per spectral window"
    return channels, "as in the data" if factor == 1 else f"each the mean of {factor}"


def _typed_time(p, key):
    """MJD seconds of a time in the settings ``p``; None for none, and for a
    text that is no time (that is told when the spectrum is to be created)."""
    try:
        return parse_time_text(p.get(key))
    except ValueError:
        return None


def _times_used(first, last, p):
    """The part of ``first`` to ``last`` (MJD seconds) in the time range of
    ``p``, or None where they do not meet."""
    start, end = _typed_time(p, "tstart"), _typed_time(p, "tend")
    first = first if start is None else max(first, start)
    last = last if end is None else min(last, end)
    return (first, last) if last >= first else None


def time_bins(summary, p):
    """How many time bins the output will have; 0 where the time range holds
    none of the data, None if it cannot be told."""
    items = [i for i, _ in _plan(summary, p)[0] if i["tmin"] is not None and i["tmax"] is not None]
    if not items or not p.get("binwidth"):
        return None
    if not any(_times_used(i["tmin"], i["tmax"], p) for i in items):  # (it may lie between those of two MS)
        return 0
    used = _times_used(min(i["tmin"] for i in items), max(i["tmax"] for i in items), p)
    return time_grid(*used, p["binwidth"])[1]


def time_step(summary, p):
    """(seconds between the times of the data, 0 if not known; the share of the
    time bins that will be blank because they are shorter than that)."""
    step, width = max([i["step"] for i, _ in _plan(summary, p)[0]] or [0]), p.get("binwidth")
    return step, 1 - width / step if width and width < 0.95 * step else 0


def spectrum_text(summary, p):
    """What the output will be, e.g. "14,401 time steps × 244 channels, one per subband"."""
    channels, how = auto_freq_plan(summary, p)
    if not channels:
        return how
    bins = time_bins(summary, p)
    if bins == 0:
        return "none of the data lies in the time range"
    times = f"{counted(bins, 'time step')} × " if bins else ""
    return f"{times}{counted(channels, 'channel')}, {how}"


def times_of(summary, p):
    """The first and the last time of the spectrum, as text; only where time_bins()
    tells of some."""
    items = [i for i, _ in _plan(summary, p)[0] if i["tmin"] is not None and i["tmax"] is not None]
    used = _times_used(min(i["tmin"] for i in items), max(i["tmax"] for i in items), p)
    return tuple(map(mjd_seconds_to_text, used))


def frequencies_of(summary, p):
    """The ends (MHz) of what the spectrum takes of the band."""
    windows = [w for item, _ in _plan(summary, p)[0] for w in item["windows"]]
    low, high = min(w[0] for w in windows), max(w[1] for w in windows)
    return max(low, p.get("startfreq") or low), min(high, p.get("endfreq") or high)


def fits_size(times, channels):
    """The bytes of the FITS file of a spectrum: its values (float32), a time (a
    number and its text) for each row, a frequency for each column, and a header
    for each of the three, in the blocks that FITS is written in."""
    block = 2880
    parts = 4 * times * channels, (8 + 23) * times, 8 * channels
    return block * (3 + sum(-(-part // block) for part in parts))


def data_read(summary, p):
    """(bytes, MS) that a run with the settings ``p`` reads, about: only the MS
    with the product in the frequency range are read, and of them the time range."""
    nbytes, count = 0.0, 0
    for item, plans in _plan(summary, p)[0]:
        share = 1.0
        if item["tmin"] is not None and item["tmax"] is not None and item["tmax"] > item["tmin"]:
            used = _times_used(item["tmin"], item["tmax"], p)
            if used is None:
                continue
            share = (used[1] - used[0]) / (item["tmax"] - item["tmin"])
        if not item["storage"].lower().startswith("lofar"):  # (there the rows are read whole)
            share *= sum(plan["c1"] - plan["c0"] for plan in plans) / sum(w[2] for w in item["windows"])
        nbytes += share * item["bytes"]
        count += 1
    return nbytes, count


def rough_duration(seconds):
    """How long a run may take, a guess. (CASA alone begins for some seconds.)"""
    return "under a minute" if seconds < 60 else roughly(seconds)


def local_run_time(nbytes, count, cpus, runs=()):
    """How long a run on this computer will take, in words: at the speed of
    the last ones (``runs`` [(bytes per second, processes), ...]) or, before
    the first, between what a fast disk and a slow one allow."""
    workers = max(1, min(cpus, max(count, 2)))
    if runs:  # (with fewer processes than then it is slower; with more, not surely faster)
        speeds = sorted(speed * min(1.0, workers / max(1, then)) for speed, then in runs)
        return rough_duration(nbytes / speeds[len(speeds) // 2]) + ", at the speed of the last runs here"
    fast = workers * READ_BYTES_PER_S_PER_CPU
    least = rough_duration(nbytes / fast)
    most = rough_duration(nbytes / min(fast, SLOW_DISK_BYTES_PER_S))
    if least == most:
        return least
    most = most.replace("about ", "")
    if least.startswith("under"):
        return f"up to {most}, depending on the disk"
    if " h" not in most:
        least = least.replace(" min", "")  # ("about 5 to 35 min")
    return f"{least} to {most}, depending on the disk"


def describe_summary(summary, p=None):
    """[(label, text)] rows for the data card; ``p`` the settings as the
    window gathers them, for what the output will be."""
    count = summary["count"]
    items = summary["items"]
    channels = {i["nchan"] for i in items}
    if count == 1:
        item = items[0] if items else {}
        spw = item.get("nspw", summary["nspw"])
        nchan = summary["nchan"] or item.get("nchan", 0)
        layout = f"One Measurement Set of {counted(nchan, 'channel')}"
        if spw > 1:
            layout += f" in {spw} spectral windows"
    else:
        layout = count_sets(count)
        if len(channels) == 1:
            nchan = channels.pop()
            layout += f" of {counted(nchan, 'channel')}"
        bands = len({round((w[0] + w[1]) * 500) for i in items for w in i["windows"]})  # (centres to a kHz)
        if items and bands < count:  # an observation cut in time
            layout += f", {bands} frequency bands" if bands > 1 else ", one frequency band"
    rows = [("Layout", layout)]
    if summary.get("failed"):
        n = len(summary["failed"])
        rows.append(("Skipped", f"{n:,} of {count_sets(count + n)} cannot be used and "
                                f"{'are left out, such as' if n > 1 else 'is left out,'} {summary['failed'][0]}"))
    same = summary["overlapping"]
    if same:
        rows.append(("Overlap", f"{len(same):,} of {count_sets(count)} cover the channels and times of another, "
                                f"and the spectrum mixes them{', such as' if len(same) > 2 else ':'} {same[0]} and {same[1]}"))
    if summary["fmin"] is not None and summary["fmax"] is not None:
        rows.append(("Frequency", f"{summary['fmin']:.3f} to {summary['fmax']:.3f} MHz"))
    if summary["tmin"] is not None and summary["tmax"] is not None:
        start, end = mjd_seconds_to_text(summary["tmin"]), mjd_seconds_to_text(summary["tmax"])
        if end[:10] == start[:10]:
            end = end[11:]  # (the same day)
        lasts = summary["tmax"] - summary["tmin"]
        rows.append(("Time", f"{start} to {end} UTC, {duration(lasts)}" if lasts else f"{start} UTC, one time"))
    size = size_text(summary["bytes"]) if summary["bytes"] else "?"
    if summary["rows"]:
        size += f", {format_count(summary['rows'])} rows"
    if summary["corr"]:
        size += " of " + ", ".join(summary["corr"])
    rows.append(("Size", size))
    rows.append(("Spectrum", spectrum_text(summary, p or {})))
    blank = time_step(summary, p or {})[1]
    if blank:
        rows.append(("Blank", f"{percent(blank)} of the times will be blank"))  # (the line under the time bin says why)
    return rows


def _path_in(text):
    """The path an error message names (the last quoted one, or one after a colon)."""
    quoted = re.findall(r"'(~?/[^']+|[^']*\.[^']*)'", text)
    if quoted:
        return re.sub(r"\.part[\w.-]*$", "", quoted[-1])
    m = re.search(r":\s*(~?/\S.*)$", text.strip().splitlines()[-1] if text.strip() else "")
    return m.group(1).strip() if m else ""


def _is_write_error(low):
    return ".part" in low or "writing" in low or "write" in low


def _casacore_missing(low):
    """Whether the text says python-casacore itself is missing or unimportable
    (not just any message that mentions casacore)."""
    if "casacore" not in low:
        return False
    if "no module named" in low or "modulenotfounderror" in low:
        return True
    if "importerror" in low or "cannot import" in low or "can't import" in low \
            or "could not import" in low or "failed to import" in low:
        return True
    if "not installed" in low or "not available" in low or "is missing" in low:
        return True
    return False


_MISSING_LIBRARY = re.compile(r"shared library (\S+) not found in CASACORE_LDPATH", re.I)
_STORAGE_KINDS = {"lofarstman": "the LOFAR storage manager (LofarStMan)"}


def _storage_library_missing(text):
    """The storage manager library casacore could not load ("lofarstman"), or
    "". The data is there; the software that reads its storage is not."""
    m = _MISSING_LIBRARY.search(text)
    return m.group(1) if m else ""


def _storage_library_text(lib, remote):
    kind = _STORAGE_KINDS.get(lib.lower(), f"a storage manager ({lib})")
    if remote:
        return (
            f"These Measurement Sets are stored with {kind}, which the software found on the "
            f"server cannot read: its library ({lib}) is not installed there. "
            "Enter a container that has it (How it runs)."
        )
    return (
        f"These Measurement Sets are stored with {kind}, which the casacore on this computer "
        f"cannot read: its library ({lib}) is not installed. Install it and set CASACORE_LDPATH "
        "to its folder, or switch to Server above to read the data where it is installed."
    )


def _permission_text(text):
    path = _path_in(text)
    where = f": {path}" if path else "."
    if _is_write_error(text.lower()):
        return f"Files cannot be written there{where}"
    return f"You have no permission to read it{where}"


def friendly_scan_error(text, remote=False):
    """A message for the user from whatever the scan said."""
    text = (text or "").strip() or "The data could not be read."
    path = "" if remote else _path_in(text)
    if path:  # (one of this computer as messages say it: "~" for the home folder)
        text = text.replace(path, told_path(path))
    low = text.lower()
    if _casacore_missing(low):
        return (
            "python-casacore is not installed for this Python, so Measurement Sets "
            f"cannot be read on this computer. Install it ({install_hint(['casacore'])}), "
            "or switch to Server above to read them there."
        )
    lib = _storage_library_missing(text)
    if lib:  # before "not found" below: the path is there, a library is not
        return _storage_library_text(lib, remote)
    if "permission denied" in low:
        return _permission_text(text)
    if "no ms" in low or "no measurement" in low or "no readable" in low:
        return (
            "No Measurement Sets found there. Choose the folder that holds them "
            "(their names end in .ms) or one of them."
        )
    if re.search("path does not exist|path not found|^no such file", low):  # (not a file missing in a table)
        return f"There is no {_path_in(text) or 'such file or folder'}{' on the server' if remote else ''}"
    return _dedupe_error(text)


def _dedupe_error(text):
    """'Authentication failed: Authentication failed.' -> 'Authentication failed.'"""
    head, sep, tail = text.partition(": ")
    if sep and head.strip().rstrip(".").lower() == tail.strip().rstrip(".").lower():
        return tail.strip()
    return text


FITS_NAMES = (".fits", ".fit", ".fts")
NO_FITS_NAME = "The name does not end in .fits, so the viewer may not list the file."

# The mistakes in a path, as friendly_scan_error and the window word them: told at
# the field (all else that keeps the data from being read in the large part)
_PATH_MISTAKES = ("There is no ", "No Measurement Sets found", "You have no permission", "On the server, give")
_NO_SOFTWARE = "No software that can read Measurement Sets was found on the server."

# What the engine says for its command line, as the window says it: where the
# setting is that mends it (a test finds each of these in the engine)
_ENGINE_ERRORS = (
    ("the data holds autocorrelations only",
     "The data holds autocorrelations only. Choose “None: autocorrelations” for the baselines."),
    ("no autocorrelations in the data",
     "The data has no autocorrelations. Choose others for the baselines."),
    ("every autocorrelation is flagged",
     "Every autocorrelation in the data is flagged, so there is nothing to show. Choose others for the baselines."),
    ("everything flagged or outside the uv range",
     "Nothing of the data was left: all of it is flagged, or no baseline has a length in the range chosen. "
     "Set a wider range for the baselines."),
    ("no data in the chosen frequency range / polari[sz]ation",  # (z since 1.4)
     "The data holds nothing for the product and the frequency range chosen. Choose another of them."),
    ("no data in the requested time range",
     "The data holds nothing in the time range chosen. Set another (Range and averaging)."),
    (r"the dynamic spectrum would be (\d+) x (\d+)",
     r"The spectrum would be too large: \1 time steps × \2 channels. Make the time bin longer, or average the "
     "channels (Range and averaging)."),
    ("time bins x frequency columns too large for one worker",
     "The spectrum is too large for the memory. Make the time bin longer, or average the channels "
     "(Range and averaging)."),
    ("a worker process failed|MemoryError",
     "The memory was most likely not enough. Lower the CPUs or the read block (How it runs)."),
    ("No space left on device|Disk quota exceeded",
     "The disk is full. Make room on it, or save the file elsewhere."),
    (r"cannot create files in (.+) \((.+)\): \w+$", r"Files cannot be written in \1 (\2)."),
    (r"output exists, use --overwrite: (.+)", r"The output already exists: \1"),
    (r"interrupted by (\w+)", r"The run was stopped from outside this window (\1)."),
)


def friendly_job_error(text):
    """A message for a run that failed (not for a scan): the engine's own
    words, with the well-known cases as the window would say them."""
    text = (text or "").strip() or "see the log"
    for said, plain in _ENGINE_ERRORS:
        m = re.search(said, text)
        if m:
            more = re.search(r" \(\d+ inputs failed, first cause: .*\)$", text)
            plain = re.sub(r"\d+(?= (?:time steps|channels)\b)", lambda number: f"{int(number.group()):,}", m.expand(plain))
            return plain + (more.group() if more else "")
    low = text.lower()
    if _casacore_missing(low) or "permission denied" in low:
        return friendly_scan_error(text)
    return text


def plain_error(error):
    """What an exception says, without the number of a system error."""
    return re.sub(r"\[Errno -?\d+\] ", "", str(error)).strip() or type(error).__name__


_TOO_MUCH_MEMORY = "Raise the memory, or lower the CPUs or the read block (How it runs)."
_KILLED = "Most likely it used too much memory: lower the CPUs or the read block (How it runs)."
_FAILURE_HINTS = (
    ("TIMEOUT", "Set a longer time limit (How it runs) and run again."),
    ("OUT_OF_MEMORY", _TOO_MUCH_MEMORY),
    ("OUT OF MEMORY", _TOO_MUCH_MEMORY),
    ("NODE_FAIL", "Running again usually works."),
    ("KILLED BY SIGNAL 9", _KILLED),
    ("SIGKILL", _KILLED),
)


def failure_hint(reason):
    """What to try after a failure with ``reason`` (the server's words), or ""."""
    up = (reason or "").upper()
    for key, hint in _FAILURE_HINTS:
        if key in up:
            return hint
    return ""


def done_text(log, took, fits, plot="", server=""):
    """(text, tone) for a run that made its output: where it is, and what it
    lacks. ``log`` is its RunLog, ``took`` how long it ran (s, None if not
    known), ``plot`` the plot's path or ""; ``server`` the host when the files
    are on it only."""
    info = log.info
    if any(w.startswith("plot failed: ") for w in log.warnings):
        plot = ""  # (one that is there is of an earlier run)
    lines = [f"Done{f' in {duration(round(took))}' if took and took >= 1 else ''}. "
             f"{f'Saved on {server}:' if server else 'Saved'} {fits}"
             + (f" and its plot {os.path.basename(plot)}" if plot else "")]
    tone = "success"
    failed = info.get("failed_inputs") or []
    for part, what in (  # (one that was opened has rows that were to be read)
        ([f for f in failed if "rows" not in f], "could not be opened and {} left out"),
        ([f for f in failed if "rows" in f], "could not be read to the end, which leaves blanks"),
    ):
        if part:
            names = [os.path.basename(f["path"].rstrip("/")) for f in part]
            more = f" and {len(names) - 3} more" if len(names) > 4 else ""
            who = "The data" if info.get("found") == 1 else f"{len(part)} of {count_sets(info.get('found'))}"
            lines.append(f"{who} {what.format('are' if len(part) > 1 else 'is')}: "
                         f"{', '.join(names[:3] if more else names)}{more}. The log says why.")
            tone = "warning"
    filled = info.get("filled_fraction")
    if filled is not None and filled < 0.999:
        why = ["no data"] + ["flagged"] * bool(info.get("flagged")) + ["outside the range of baselines"] * bool(info.get("uvcut"))
        lines.append(f"{percent(1 - filled)} of the spectrum is blank: {listed(why, 'or')}.")
        tone = "warning" if filled < 0.5 else tone
    for warning in log.warnings:  # (those of the inputs that failed are told above)
        if not re.match(r"cannot read |\S+ failed: ", warning) or warning.startswith("plot failed: "):
            lines.append(capital(warning) + ".")
            tone = "warning"
    return "\n".join(lines), tone


def suggest_time_limit(est_seconds, most=None):
    """A Slurm time limit "HH:MM:SS" with room over the estimate, and no more
    than ``most`` seconds (what the partition allows) if given."""
    secs = max(3600.0, 3.0 * (est_seconds or 0))
    secs = min(secs, 48 * 3600.0)
    minutes = 30 * int(-(-secs // 1800))
    if most:
        minutes = min(minutes, max(1, int(most // 60)))
    return f"{minutes // 60:02d}:{minutes % 60:02d}:00"


_TIME_LIMIT = re.compile(r"^(?:(\d+)-)?(\d{1,3}):([0-5]\d):([0-5]\d)$")


def time_limit_seconds(text):
    """The seconds of a Slurm time limit ("04:00:00", "5-00:00:00", "30:00"),
    or None for no limit ("infinite") and for what is not one."""
    m = re.match(r"^(?:(\d+)-)?(?:(\d+):)?(\d+):(\d+)$", (text or "").strip())
    if m is None:
        return None
    days, hours, minutes, seconds = (int(g or 0) for g in m.groups())
    return ((days * 24 + hours) * 60 + minutes) * 60 + seconds


def validate_params(p, summary=None):
    """[(field, message, level)] for the settings ``p`` (dict as built by the
    window); level "error" blocks the run, "warning" does not. ``summary`` is
    the normalised scan, if any, to check the ranges against the data."""
    out = []

    def err(field, msg):
        out.append((field, msg, "error"))

    def warn(field, msg):
        out.append((field, msg, "warning"))

    remote = p.get("remote", False)
    paths = p.get("data") or []
    if not paths:
        err("data", "Choose the data: a folder of Measurement Sets, or one of them.")
    for path in paths:
        if remote and not path.startswith("/"):
            err("data", f"On the server, give the full path starting with / ({path}).")
            break
        if "\0" in path or "\n" in path:
            err("data", "The path has characters that cannot be used.")
            break
    output = (p.get("output") or "").strip()
    if not output:
        err("output", "Choose where to save the FITS file.")
    elif "\0" in output or "\n" in output:
        err("output", "The output path has characters that cannot be used.")
    elif remote and not output.startswith("/"):
        err("output", "On the server, give the full path starting with /.")
    elif p.get("saveplot") and plot_path_for(output, remote) == output:
        err("output", "The output is a FITS file: end its name in .fits (its plot gets the .png).")
    elif not output.lower().endswith(FITS_NAMES):
        warn("output", NO_FITS_NAME)

    if not p.get("binwidth") or p["binwidth"] <= 0:
        err("binwidth", "The time bin width must be above zero.")
    uvmin, uvmax = p.get("uvmin", 0.0), p.get("uvmax", 0.0)
    if p.get("autocorr"):
        pass  # no baselines to cut by their length
    elif uvmin < 0 or uvmax < 0:
        err("uvmin", "The length of a baseline cannot be negative.")
    elif uvmax > 0 and uvmax <= uvmin:  # 0 means no limit on that side
        err("uvmax", "The longest baseline must be longer than the shortest (0: no limit).")

    fstart, fend = p.get("startfreq"), p.get("endfreq")
    if fstart is not None and fend is not None and fend <= fstart:
        err("startfreq", "The end frequency must be above the start frequency.")
    elif summary and summary.get("fmin") is not None:
        lo, hi = summary["fmin"], summary["fmax"]
        if (fstart is not None and fstart > hi) or (fend is not None and fend < lo):
            err("startfreq", f"The data covers {lo:.3f} to {hi:.3f} MHz; that range holds none of it.")

    tstart = tend = None
    for field, key in (("tstart", "tstart"), ("tend", "tend")):
        try:
            value = parse_time_text(p.get(key))
        except ValueError as e:
            err(field, f"{e}.")
            continue
        if field == "tstart":
            tstart = value
        else:
            tend = value
    if tstart is not None and tend is not None and tend <= tstart:
        err("tstart", "The end time must be after the start time.")
    elif summary and summary.get("tmin") is not None:
        if (tstart is not None and tstart > summary["tmax"]) or (
            tend is not None and tend < summary["tmin"]
        ):
            err(
                "tstart",
                f"The data runs from {mjd_seconds_to_text(summary['tmin'])} to "
                f"{mjd_seconds_to_text(summary['tmax'])} UTC; that range holds none of it.",
            )

    if p.get("chanavg") is not None and p["chanavg"] < 1:
        err("chanavg", "Channel averaging must be 1 or more.")
    if p.get("chunkmb", DEFAULT_CHUNK_MB) < 8:
        err("chunkmb", "The read block must be at least 8 MB.")
    if p.get("mode") == "slurm":
        m = _TIME_LIMIT.match((p.get("time_limit") or "").strip())
        if not m:
            err("time_limit", "Type the time limit as hours:minutes:seconds, such as 04:00:00.")
        elif not any(int(g or 0) for g in m.groups()):
            err("time_limit", "The Slurm time limit must be more than zero.")
        if p.get("ncpu", 0) < 1:
            err("ncpu", "Choose how many CPUs to request from Slurm.")
        if not re.match(r"[\w.,-]*$", p.get("partition", ""), re.A):  # (as remote_dynspec.submit takes them)
            err("partition", f"\"{p['partition']}\" is not the name of a Slurm partition.")
        asked, most = time_limit_seconds(p.get("time_limit")), p.get("most_time")
        if asked and most and asked > most:
            warn("time_limit", f"The partition allows {duration(most)} at most: the job may never start.")
    if p.get("download") and remote and not (p.get("download_dir") or "").strip():
        err("download_dir", "Choose the folder to download the result to.")
    if summary and all(level != "error" for _, _, level in out):  # (before a wait in the queue, not after it)
        channels, times = auto_freq_plan(summary, p)[0], time_bins(summary, p)
        if not channels or times == 0:
            err("tstart" if channels else "startfreq", f"The spectrum would be empty: {spectrum_text(summary, p)}.")
        elif times and times * channels * BYTES_PER_CELL > MAX_ARRAY_BYTES:
            err("binwidth", f"The spectrum would be too large: {times:,} time steps × {channels:,} channels. "
                            "Make the time bin longer, or average the channels.")
    return out


_OUTPUT_PROBLEMS = {
    "isdir": "{output} is a folder {where}. Add a file name to it.",
    "plotdir": "The plot would be {plot}, and that is a folder {where}. Give the output another name.",
    "notdir": "{folder} is a file {where}, not a folder.",
    "nodir": "There is no {folder} {where}.",
    "nowrite": "Files cannot be written in {folder} {where}.",
    "toolong": "The name of the file is too long.",
}


def output_problem(kind, output, remote=False):
    """What keeps ``output`` from being written (a key of _OUTPUT_PROBLEMS,
    anything else for nothing), in words."""
    paths = {"output": output, "folder": (posixpath if remote else os.path).dirname(output), "plot": plot_path_for(output, remote)}
    if not remote:
        paths = {name: told_path(path) for name, path in paths.items()}
    return _OUTPUT_PROBLEMS.get(kind, "").format(where="on the server" if remote else "on this computer", **paths)


def check_local_output(output, plot=""):
    """What keeps the output file, and its ``plot`` if one is made, from being
    written on this computer, or "". Checked before a long run, not after it."""
    folder = os.path.dirname(output) or "."
    kind = ""
    if len(os.path.basename(output)) > 255:
        kind = "toolong"
    elif os.path.isdir(output):
        kind = "isdir"
    elif plot and os.path.isdir(plot):
        kind = "plotdir"
    elif not os.path.isdir(folder):
        kind = "notdir" if os.path.exists(folder) else "nodir"
    elif not os.access(folder, os.W_OK | os.X_OK):
        kind = "nowrite"
    return output_problem(kind, output)


def build_engine_args(params):
    """The engine's command line (after the script) for ``params``, the same
    keys as remote_dynspec.submit: indir or ms, outfits, binwidth, ncpu, uvmin,
    uvmax (0 = no limit), autocorr, startfreq, endfreq, tstart, tend, pol,
    freqres, chanavg (None = auto), chunkmb, saveplot, plotfile, overwrite."""
    args = []
    if params.get("ms"):
        args += ["--ms"] + [str(m) for m in params["ms"]]
    else:
        args += ["--indir", str(params["indir"])]
    args += ["--outfits", str(params["outfits"])]
    for key in ("binwidth", "ncpu", "uvmin", "uvmax"):
        if params.get(key) is not None:
            args += [f"--{key}", str(params[key])]
    if params.get("autocorr"):
        args.append("--autocorr")
    for key in ("startfreq", "endfreq", "tstart", "tend", "pol", "freqres"):
        if params.get(key) not in (None, ""):
            args += [f"--{key}", str(params[key])]
    if (params.get("chanavg") or 0) >= 1:  # None / 0 = auto: the engine's own column cap
        args += ["--chanavg", str(int(params["chanavg"]))]
    if params.get("chunkmb") and int(params["chunkmb"]) != DEFAULT_CHUNK_MB:
        args += ["--chunkmb", str(int(params["chunkmb"]))]
    if params.get("saveplot"):
        args.append("--saveplot")
        if params.get("plotfile"):
            args += ["--plotfile", str(params["plotfile"])]
    if params.get("overwrite"):
        args.append("--overwrite")
    return args


def local_command(params, python=None, script=None):
    """argv to run the engine on this computer."""
    return [python or sys.executable, script or ENGINE_PATH] + build_engine_args(params)


def local_cpu_count():
    try:
        return len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        return os.cpu_count() or 1


def _output_lines(proc, timeout):
    """The lines ``proc`` writes, until it has ended. A child that outlives it
    with the pipe open, or a worker stuck on a dead disk, holds up a read but
    not this: the read is on a thread of its own. Raises TimeoutExpired after
    ``timeout`` seconds without a line."""
    deadline = time.monotonic() + timeout
    lines = queue.Queue()

    def read():
        try:
            for line in proc.stdout:
                lines.put(line)
        finally:
            proc.stdout.close()
            lines.put(None)

    threading.Thread(target=read, daemon=True).start()
    while True:
        left = deadline - time.monotonic()
        if left <= 0:
            raise subprocess.TimeoutExpired(proc.args, timeout)
        ended = proc.poll() is not None
        try:
            line = lines.get(timeout=min(left, 1 if ended else 0.1))
        except queue.Empty:
            if ended:
                return
            continue
        deadline = time.monotonic() + timeout  # (many MS on a slow disk take long, one by one)
        if line is None:
            proc.wait(timeout)
            return
        yield line


def local_scan(paths, python=None, script=None, timeout=180, on_start=None, on_progress=None):
    """The engine's ``--list`` summary (raw dict) for local ``paths``.
    Raises RuntimeError with a message for the user.

    ``on_start(process)`` is given the process, to stop it when its answer is
    no longer wanted; ``on_progress(done, total)`` follows the MS read."""
    for path in paths:
        if not os.path.exists(path):
            raise RuntimeError(f"path does not exist: {path}")
        if not os.access(path, os.R_OK):
            raise RuntimeError(f"Permission denied: {path}")
    args = ["--indir", paths[0]] if len(paths) == 1 else ["--ms"] + list(paths)
    cmd = [python or sys.executable, script or ENGINE_PATH, "--list"] + args
    proc = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace",
        bufsize=1, cwd=working_folder(), env=dict(os.environ, PYTHONUNBUFFERED="1"),
    )
    if on_start is not None:
        on_start(proc)
    summary = None
    problems = []
    other = []
    try:
        for line in _output_lines(proc, timeout):
            kind, value = parse_svds_line(line)
            if kind == "SUMMARY":
                summary = value
            elif kind == "ERROR":
                problems.append(value)
            elif kind == "PROGRESS":
                if on_progress is not None:
                    on_progress(*value)
            elif kind == "TEXT" and value.strip():
                other.append(value.strip())
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.wait(1)
        except subprocess.TimeoutExpired:
            pass  # it cannot die until the disk answers: nothing to wait for
        raise RuntimeError("Reading the data took too long. Is the disk reachable?")
    if summary is None:
        raise RuntimeError(friendly_scan_error(" ".join(problems) or " ".join(other[-3:])))
    return summary


def viewer_command(theme, path):
    """argv that opens ``path`` in the Dynamic Spectrum Viewer."""
    return [
        sys.executable, "-m", "solar_radio_image_viewer.pipeline.launch",
        "dynamic_spectrum_viewer", theme, path,
    ]


# ----------------------------------------------------------------------------
# Background work
# ----------------------------------------------------------------------------

_ALIVE = set()  # running threads, kept referenced until they end


class _Thread(QThread):
    """Kept until it has ended, and all who wait for that have been told: whom Qt had still to
    tell when nobody held it any more, and Python collected it, never heard of it."""

    def start(self):
        _ALIVE.add(self)
        self.finished.connect(self._over)  # (they are told in the order in which they were connected)
        super().start()

    def _over(self):
        _ALIVE.discard(self)


class _Task(_Thread):
    """``fn()`` on a thread; ``result`` carries its value, ``failed`` its error."""

    result = pyqtSignal(object)
    failed = pyqtSignal(object)
    note = pyqtSignal(object)  # for ``fn`` to say how it is going

    def __init__(self, fn):
        super().__init__()
        self._fn = fn

    def run(self):
        try:
            value = self._fn()
        except BaseException as e:  # reported, never lost with the thread
            self.failed.emit(e)
        else:
            self.result.emit(value)


class _ServerScan(_Thread):
    """Finds the software on the server, reads the data's summary and where
    the output can go; each part is reported as ``stage(name, value)`` as it
    is known, so the window fills in step by step."""

    stage = pyqtSignal(str, object)

    def __init__(self, remote, conn, engine_source, paths, runtime, hints, want_partitions,
                 current=None):
        super().__init__()
        self.remote, self.conn, self.engine_source = remote, conn, engine_source
        self.paths, self.runtime, self.hints = paths, runtime, hints
        self.want_partitions = want_partitions
        self.current = current or (lambda: True)  # False once the window has moved on

    def run(self):
        remote, conn = self.remote, self.conn
        runtime = self.runtime
        if runtime is None:
            probe = self.paths[0] if len(self.paths) == 1 and is_ms_name(self.paths[0]) else None
            try:
                runtime = remote.detect_runtime(
                    conn, probe_ms=probe, hints=tuple(self.hints),
                    on_candidate=lambda *c: self.stage.emit("candidate", c),
                )
            except Exception as e:
                self.stage.emit("runtime_error", e)
                return
        self.stage.emit("runtime", runtime)
        if not self.current():
            return
        try:
            self.stage.emit("home", conn.get_home_directory())
            raw = remote.inspect_remote(
                conn, runtime, self.engine_source,
                self.paths[0] if len(self.paths) == 1 else list(self.paths),
            )
        except Exception as e:
            self.stage.emit("summary_error", e)
            return
        self.stage.emit("summary", raw)
        if not self.current():
            return
        try:
            first = self.paths[0].rstrip("/")
            folder = posixpath.dirname(first) if is_ms_name(first) or len(self.paths) > 1 else first
            problem, _ = remote.check_output(conn, posixpath.join(folder, "x.fits"))
            self.stage.emit("outdir", problem == "ok")
        except Exception:
            pass
        if self.want_partitions and self.current():
            try:
                self.stage.emit("partitions", remote.list_partitions(conn))
            except Exception:
                self.stage.emit("partitions", None)  # (not known: the size of the data decides)


class LocalRunner(_Thread):
    """Runs the engine in a subprocess of its own (its own process group, so
    cancelling stops the worker processes too) and reports its lines."""

    line = pyqtSignal(str)
    exited = pyqtSignal(int, bool)  # return code, cancelled

    def __init__(self, cmd):
        super().__init__()
        self.cmd = cmd
        self._proc = None
        self._cancelled = False
        self._lock = threading.Lock()

    def run(self):
        try:
            proc = subprocess.Popen(
                self.cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                errors="replace", bufsize=1, cwd=working_folder(), start_new_session=(os.name != "nt"),
                env=dict(os.environ, PYTHONUNBUFFERED="1"),
            )
        except OSError as e:
            self.line.emit(f"SVDS ERROR could not start: {e}")
            self.exited.emit(1, False)
            return
        with self._lock:
            self._proc = proc
            stop_now = self._cancelled  # Stop was pressed before the process existed
        if stop_now:
            self._terminate(proc)
        for text in iter(proc.stdout.readline, ""):
            self.line.emit(text.rstrip())
        proc.wait()
        self.exited.emit(proc.returncode, self._cancelled)

    def cancel(self):
        """Stop the process and everything it started (also if it is not
        started yet: it is stopped as soon as it is)."""
        with self._lock:
            self._cancelled = True
            proc = self._proc
        if proc is not None:
            self._terminate(proc)

    def _terminate(self, proc):
        if proc.poll() is not None:
            return
        self._signal(proc, signal.SIGTERM if os.name != "nt" else None)
        timer = threading.Timer(4.0, self._kill)
        timer.daemon = True
        timer.start()

    def _kill(self):
        proc = self._proc
        if proc is not None and proc.poll() is None:
            self._signal(proc, getattr(signal, "SIGKILL", None))

    @staticmethod
    def _signal(proc, sig):
        try:
            if os.name == "nt" or sig is None:
                proc.terminate()
            else:
                os.killpg(proc.pid, sig)
        except (ProcessLookupError, PermissionError, OSError):
            pass


class _Fetch(_Thread):
    """Downloads a finished job's result."""

    progress = pyqtSignal(object, object)
    result = pyqtSignal(object)
    failed = pyqtSignal(object)

    def __init__(self, remote, conn, handle, local_dir, include_plot):
        super().__init__()
        self.remote, self.conn, self.handle = remote, conn, handle
        self.local_dir, self.include_plot = local_dir, include_plot
        self.stop = False

    def run(self):
        try:
            paths = self.remote.fetch_result(
                self.conn, self.handle, self.local_dir, include_plot=self.include_plot,
                progress=lambda *a: self.progress.emit(a[0], a[1] if len(a) > 1 else 0),
                cancelled=lambda: self.stop,
            )
        except BaseException as e:
            self.failed.emit(e)
        else:
            self.result.emit(paths)


# ----------------------------------------------------------------------------
# Window
# ----------------------------------------------------------------------------

ORG, APP = "SolarViewer", "DynamicSpectraCreator"


def _settings():
    try:
        return QSettings(ORG, APP)
    except Exception:
        return None


def _get(key, default=None, kind=None):
    s = _settings()
    try:
        if s is not None and s.contains(key):
            return s.value(key, default, type=kind) if kind else s.value(key, default)
    except Exception:
        pass
    return default


def _job_id_of(text):
    try:
        return json.loads(text).get("job_id")
    except (ValueError, AttributeError, TypeError):
        return None


def _put(key, value):
    s = _settings()
    try:
        if s is not None:
            s.setValue(key, value)
    except Exception:
        pass


class DynamicSpectraDialog(WorkWindow):
    """The window "Dynamic spectra from Measurement Sets": makes one, here or on a server."""

    TITLE = "Dynamic spectra from Measurement Sets"
    WHAT = ("A dynamic spectrum, the brightness over time and frequency, from Measurement Sets "
            "(radio data before imaging)")
    NO_DATA = "Choose the data first"  # (why Create waits, before anything is chosen)
    DEFAULT_PARTITION = "Default"  # (the cluster's own, when none is named)
    UV_TIP = ("Only baselines with lengths between these limits (in wavelengths) are "
              "used; 0 is no limit. The default, 130 to 500 λ, is tuned for LOFAR "
              "solar data: short baselines see the whole Sun, so they keep the total "
              "flux. For another array, set a range that fits its baselines or use all.")
    CONTAINER_TIP = ("What reads the data on the server: a Singularity or Apptainer image (.sif) with "
                     "python-casacore, or a Python that has it. Remembered for each server.")
    JOB = "Creating the dynamic spectrum"

    def __init__(self, parent=None, theme="dark"):
        super().__init__(parent, self.TITLE, "Create dynamic spectrum", remembers="create_spectra", leave="Close")
        self.theme = theme
        self._remote_mod = None  # remote_dynspec, imported when first needed
        self._remote_error = ""
        self._conn = None
        self._conn_connecting = False
        self._main_server = {}  # that of SolarViewer's main window, as it is signed in to
        self._connect_error = ""  # ... and why it could not be used
        self._runtime = None
        self._partitions = None
        self._summary = None
        self._scan_error = ""
        self._scanning = False
        self._scan_token = 0
        self._server_home = ""
        self._engine_source = None
        self._output_touched = False
        self._default_output = ""  # what is offered for the data, once it is read
        self._recommendation = None  # (mode, reason, est_seconds)
        self._mode_touched = False
        self._cpus = {}  # the CPUs set for each kind of run (see _run_kind)
        self._product = "I"  # the product wanted, which other data may have again
        self._runner = None
        self._handle = None
        self._offset = 0
        self._poll_busy = False
        self._unknown_reason = ""  # why the job's state can't be read right now (not a failure)
        self._fetch = None
        self._runlog = RunLog()
        self._tracker = ProgressTracker()
        self._started = 0.0
        self._ended = None  # when a job on the server ended (its download goes on)
        self._state = IDLE  # IDLE, STARTING, LOCAL, REMOTE, DOWNLOADING: the one run state
        self._run_token = 0  # bumped by every start and every cancel; callbacks of an old one are dropped
        self._closed = False
        self._closing = False
        self._scan_busy = set()  # the places (_scan_place) where a scan thread is running
        self._scan_again = False  # ... and the data changed meanwhile
        self._partitions_asked = False
        self._outdir_redirected = False
        self._job_state = ""  # of a job on the server, as last told; "" before the first answer
        self._slurm_reason = ""
        self._offline_since = None
        self._offline_why = ""
        self._note = None  # (text, tone) an action wants shown with how the run is going
        self._seed_elapsed = False
        self._submitting = False
        self._submit_tasks = []  # the threads that start a job on the server, or stop one cancelled meanwhile
        self._stopping = False
        self._stop_requested = False
        self._stop_task = None  # the thread that stops the job on the server
        self._stop_unconfirmed = None  # why Stop could not be confirmed (str), else None
        self._unknown_since = None
        self._unknown_node = None  # (job node, this node) while the state is unreadable from another node
        self._gave_up = False  # checking was stopped: the job cannot be found
        self._last_progress = time.monotonic()
        self._cancelled_jobs = set()  # jobs the submit thread has already cancelled
        self._remote_result = None
        self._last_container = ""
        self._result_path = None
        self._last_view = None  # "local" or "server", once _startup has shown one
        self._reads = 0  # bytes the run under way reads, about
        self._params = {}
        self._p = {}
        self._final_status = False  # the window says how the last run ended
        self._ended_as = ""  # and so does its title: "Done"
        self._shows_result = False  # the page of the run has what came of the last one
        self._settings_there = None  # whether the rows are shown that need data
        self._resume_handle = None
        self._connect_try = 0  # bumped by every silent connect and its Cancel
        self._scan_proc = None  # the local scan's process
        self._scan_doing = ""  # what the scan under way is at, for the clock
        self._scan_begun = time.monotonic()
        self._scan_clock = QTimer(self)
        self._scan_clock.timeout.connect(self._scan_tick)
        self._scan_clock.timeout.connect(self._show_settings)
        self._start_text = ""  # what the start under way is at, for the clock
        self._link = ViewerLink("create_dynamic_spectra", self)
        self._link.message.connect(self._on_link_message)
        self._link.lost.connect(lambda: self._update_state())  # (what is offered may need it)
        self._viewer_opening = None  # the Activity of a viewer on its way
        self._viewer_timer = QTimer(self)
        self._viewer_timer.setSingleShot(True)
        self._viewer_timer.timeout.connect(self._viewer_started)
        self._come_timer = QTimer(self, singleShot=True, interval=FOLD_MS + 50)
        self._come_timer.timeout.connect(self._bring_into_view)
        self._coming = None  # the setting whose field is to come into view, once its section is open
        self._setup_ui()
        self._bring_settings(False)  # (before they are drawn for the first time)
        self._load_settings()
        self._wire()
        self._poll_timer = QTimer(self)
        self._poll_timer.timeout.connect(self._poll)
        self._tick_timer = QTimer(self)
        self._tick_timer.timeout.connect(self._tick)
        self._scan_timer = QTimer(self)
        self._scan_timer.setSingleShot(True)
        self._scan_timer.timeout.connect(self._scan_now)
        QTimer.singleShot(0, self._startup)

    def _setup_ui(self):
        self.setAcceptDrops(True)
        self.head.subject.setMode(Qt.ElideRight)
        self.run_btn, self.close_btn = self.main_button, self.cancel_button
        self.stop_btn, self.open_btn = self.foot.job.stop_button, self.foot.next_button
        self.foot.done.said.setMode(Qt.ElideRight)  # ("saved on" a server, whose name may be long)
        # (a job on a server goes on without the window, whose own buttons are not there meanwhile)
        self.leave_btn = self.foot.job.add_action("Close and let it run", self.close)
        self.leave_btn.setToolTip("The job goes on on the server, and is offered here the next time")
        self.leave_btn.hide()
        self.close_btn.setToolTip("The settings are kept for the next time (Esc)")
        self._fields = {}  # a setting that can be wrong -> (its field, the line under that, the block it is in)
        self._build_result()
        self._build_rows()
        self._build_range()
        self._build_files()
        self._build_run()
        # fields may shrink with the column (a spin box or list keeps its widest text by default)
        for field in self.column.findChildren((QAbstractSpinBox, QComboBox)):
            if isinstance(field, QComboBox):
                field.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
                field.setMinimumContentsLength(8)
            else:
                field.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
                field.setMinimumWidth(LEAST_FIELD)
        for button in self.findChildren(QPushButton):
            if button is not self.run_btn:
                button.setAutoDefault(False)  # Enter in a field is for the main button

    def _build_result(self):
        """The large part: the card of an earlier job, one page at a time, and
        under it the log of the last run, folded."""
        whole = QWidget()
        self.set_result(whole)  # (first: a widget is dressed anew each time that it is moved with what holds it)
        column = QVBoxLayout(whole)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        self.job_card = EarlierJob(self._resume, self._forget_job)
        self.resume_btn, self.forget_btn = self.job_card.follow_button, self.job_card.forget_button
        self.forget_btn.setToolTip("Do not offer this job again. It is not stopped, and what it made stays on the server.")
        self.resume_bar = QWidget()
        around = QVBoxLayout(self.resume_bar)
        around.setContentsMargins(SPACE_XL, SPACE_XL, SPACE_XL, 0)
        around.addWidget(self.job_card)
        self.resume_bar.hide()
        column.addWidget(self.resume_bar)

        self.pages = QStackedWidget()
        column.addWidget(self.pages, 1)

        def page(new):
            self.pages.addWidget(new)
            return new

        self.empty_page = page(EmptyPage())
        self.empty_page.form.pathRequested.connect(self.data_chosen)
        self._offered = None  # what the empty page says now
        self.get_page = page(Page("You will get"))
        self.scan_spinner, self.scan_label = self.get_page.spinner, self.get_page.text
        self._remarks = QVBoxLayout()
        self._remarks.setSpacing(SPACE_S)
        self.coverage = Coverage()
        self.get_facts = Facts()
        column_of_page = self.get_page.column
        column_of_page.addLayout(self._remarks)
        column_of_page.addWidget(self.coverage, 3)
        column_of_page.addWidget(self.get_facts)
        column_of_page.addStretch(1)
        self.connect_page = page(Page("The server"))
        self.connect_page.spinner.show()
        stop = self.connect_page.add_action("Stop", self._stop_connecting)
        stop.setToolTip("Give up connecting")
        self.connect_page.offer(stop)
        self.connect_page.column.addStretch(1)
        self.trouble_page = page(Page("The data could not be read"))
        self.software_btn = self.trouble_page.add_action("Give the path of one…", lambda: self._show_field("container"))
        self.software_btn.setToolTip("The field Container, under How it runs")
        self.again_btn = self.trouble_page.add_action("Try again", self._scan_soon)
        self.again_btn.setToolTip("Read the data once more")
        self.sign_in_btn = self.trouble_page.add_action("Sign in again…", self._connect_dialog)
        self.sign_in_btn.setToolTip("The server may want a password or a code")
        self.trouble_page.column.addStretch(1)
        self.run_page = page(Page())
        self.status_label = self.run_page.text
        self.run_page.note.setToolTip("How long it has taken so far")
        self.run_sign_in_btn = self.run_page.add_action("Sign in again…", self._connect_dialog)
        self.run_sign_in_btn.setToolTip("If the server wants a password or a code. The job goes on meanwhile.")
        self.keep_btn = self.run_page.add_action("Keep checking", self._keep_checking)
        self.keep_btn.setToolTip("Ask the server about the job again, for some minutes more")
        self.forget_job_btn = self.run_page.add_action("Forget the job", self._forget_lost_job)
        self.forget_job_btn.setToolTip("Stop following this job. If it still runs, it goes on.")
        self.see_log_btn = self.run_page.add_action("Show the log", self._show_log)
        self.see_log_btn.setToolTip("What the run reported, line by line")
        self.run_facts = Facts()
        self.plot_picture = PlotPicture()
        self.plot_picture.hide()
        self.run_page.column.addWidget(self.run_facts)
        self.run_page.column.addWidget(self.plot_picture, 1)
        self.run_page.column.addStretch(0)

        self.log_view = QPlainTextEdit()
        self.log_view.setObjectName("Console")
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(5000)
        self.log_view.setMinimumHeight(96)
        self.log_view.setAccessibleName("Log of the run")
        self.last_btn = link_button("Open the last one", self._open_viewer, flush=True)
        self.last_btn.setToolTip("The spectrum that the last run made")
        self.last_btn.hide()
        self.log_section = Section("Log", self.last_btn, aside="", fold="create_spectra/log")
        self.log_section.heading.setToolTip("What a run reports: the data it reads, its warnings and its errors")
        self.log_section.body.addWidget(self.log_view)
        self.log_box = QWidget()  # (not there before the first run)
        around = QVBoxLayout(self.log_box)
        around.setContentsMargins(SPACE_XL, SPACE_S, SPACE_XL, SPACE_L)
        around.addWidget(self.log_section)
        self.log_box.hide()
        column.addWidget(self.log_box)
        self._left = column
        self.log_section.heading.toggled.connect(self._log_folded)
        self._log_folded(self.log_section.is_open())

    def _setting(self, key, field, note=None, block=None):
        """``field`` is that of the setting ``key``, which can be wrong; the line
        ``note`` under it says so. Returns that line."""
        note = note if note is not None else FieldNote()
        self._fields[key] = field, note, block
        return note

    @staticmethod
    def _spin(lo, hi, value, decimals=1, suffix="", special=None, step=None):
        w = DecimalSpinBox()
        w.setRange(lo, hi)
        w.setDecimals(decimals)
        w.setValue(value)
        if suffix:
            w.setSuffix(suffix)
        if special:
            w.setSpecialValueText(special)
        if step:
            w.setSingleStep(step)
        w.setKeyboardTracking(False)
        return w

    def _path_field(self, called, choose):
        """A field for a path, with the folder that chooses one before it."""
        field = PathEdit()
        field.setAccessibleName(called)
        browse = add_icon(field, "folder-open", "Choose")
        browse.triggered.connect(lambda: choose())
        return field, browse

    def _build_rows(self):
        """What most people set, or look at."""
        # Which computer reads the data, and so whose disks the paths below are on
        self.local_btn = QPushButton("This computer")
        self.local_btn.setToolTip("The data is on this computer, or on a disk it can reach, and is read here")
        self.server_btn = QPushButton("Server")
        for button in (self.local_btn, self.server_btn):
            button.setCheckable(True)
        self.local_btn.setChecked(True)
        self.run_group = QButtonGroup(self)
        self.run_group.addButton(self.local_btn)
        self.run_group.addButton(self.server_btn)
        self.conn_label = ElidedLabel(role="Caption", mode=Qt.ElideRight)
        self.connect_btn = link_button("Change…", self._connect_dialog, flush=True)
        self.connect_btn.setToolTip("Sign in to another server")
        self.conn_row = QWidget()  # (there once there is a server: the large part says how to get one)
        row = QHBoxLayout(self.conn_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SPACE_S)
        row.addWidget(self.conn_label, 1)
        row.addWidget(self.connect_btn)
        self.conn_row.hide()
        self.add_row("Run on", segmented([self.local_btn, self.server_btn], stretch=True), note=self.conn_row)

        self.data_edit, self.browse_action = self._path_field("Data", self._choose_data)
        self.data_edit.setPlaceholderText("Folder or Measurement Sets")
        self.data_edit.setToolTip("A folder of Measurement Sets, one of them, or several separated by ;\n"
                                  "On this computer, they can be dropped on the window too.")
        add_clear_button(self.data_edit)
        self.data_edit.setAcceptDrops(False)  # (what is dropped on it is for the window)
        self.data_note = self._setting("data", self.data_edit)
        self.data_name = self.add_row("Data", self.data_edit, note=self.data_note)

        self.binwidth_spin = self._spin(0.01, 3600.0, 1.0, 2, " s", step=0.5)
        self.binwidth_spin.setToolTip("The time between two samples of the spectrum; the data in between is averaged. "
                                      "Longer bins make a smaller file with less noise.")
        self.step_hint = self._setting("binwidth", self.binwidth_spin)
        self.time_bin_name = self.add_row("Time bin", self.binwidth_spin, note=self.step_hint)

        self.freqres_combo = QComboBox()
        for label, value in (("Automatic", "auto"), ("One per subband", "subband"), ("Every channel", "channel")):
            self.freqres_combo.addItem(label, value)
        self.freqres_combo.setToolTip(
            "The frequency channels of the spectrum. A subband is a piece of the band, most often one Measurement Set. "
            f"Automatic makes one channel of each from {MANY_SUBBANDS} subbands on, else keeps the data's own (averaged, if "
            f"there are more than {MAX_COLUMNS:,}).")
        self.freq_bin_name = self.add_row("Frequency bin", self.freqres_combo)

        self.baselines_combo = QComboBox()
        for label, value in (("By their length", BY_LENGTH), ("All of them", EVERY_ONE), ("None: autocorrelations", AUTOCORR)):
            self.baselines_combo.addItem(label, value)
        self.uvmin_spin = self._spin(0, 1e6, 130.0, 0, " λ", special="No limit")
        self.uvmax_spin = self._spin(0, 1e6, 500.0, 0, " λ", special="No limit")
        for spin, name in ((self.uvmin_spin, "Shortest baseline"), (self.uvmax_spin, "Longest baseline")):
            spin.setToolTip(self.UV_TIP)
            spin.setAccessibleName(name)
        self.uv_note = self._setting("uvmin", self.uvmin_spin)
        self._setting("uvmax", self.uvmax_spin, self.uv_note)
        self.uv_box = from_to(self.uvmin_spin, self.uvmax_spin)
        self.baselines_name = self.add_row("Baselines", self.baselines_combo, note=stacked(self.uv_box, self.uv_note))

        self.pol_combo = QComboBox()  # (its products: _fill_products)
        self.pol_combo.setToolTip("Stokes I, or one correlation of the data, as amplitudes. "
                                  "Where one hand is flagged, Stokes I is the other alone.")
        self.pol_hint = FieldNote()
        self.product_name = self.add_row("Product", self.pol_combo, note=self.pol_hint)

        self.output_edit, self.output_action = self._path_field("Save as", self._browse_output)
        self.output_edit.setPlaceholderText("FITS file to write")
        self.output_edit.setToolTip("The dynamic spectrum, a FITS file. A name alone is saved in the folder of the data.")
        self.output_where = self._setting("output", self.output_edit)
        self.output_name = self.add_row("Save as", self.output_edit, note=self.output_where)

    def _build_range(self):
        block = self.range_block = self.add_block("Range and averaging", "range")
        self.startfreq_spin = self._spin(0, 1e5, 0, 3, special="Lowest")
        self.endfreq_spin = self._spin(0, 1e5, 0, 3, special="Highest")
        self.startfreq_spin.setAccessibleName("Lowest frequency")
        self.endfreq_spin.setAccessibleName("Highest frequency")
        freq_note = self._setting("startfreq", self.startfreq_spin, block=block)
        self._setting("endfreq", self.endfreq_spin, freq_note, block)
        block.add_row("Frequency (MHz)", stacked(from_to(self.startfreq_spin, self.endfreq_spin), freq_note), wide=True)
        self.tstart_edit, self.tend_edit = QLineEdit(), QLineEdit()
        self.tstart_edit.setAccessibleName("First time")
        self.tend_edit.setAccessibleName("Last time")
        time_note = self._setting("tstart", self.tstart_edit, block=block)
        self._setting("tend", self.tend_edit, time_note, block)
        block.add_row("Time (UTC)", stacked(from_to(self.tstart_edit, self.tend_edit), time_note), wide=True)
        time_note.say("One end alone is fine. A time as 13:20, or with its day as 2023-03-10 13:20.")
        self.chanavg_spin = QSpinBox()
        self.chanavg_spin.setRange(1, 65536)
        self.chanavg_spin.setSuffix(" channels")  # (what 1 says, and the tooltip: _average_changed)
        block.add_row(
            "Average", self.chanavg_spin, note=self._setting("chanavg", self.chanavg_spin, block=block))

    def _build_files(self):
        block = self.files_block = self.add_block("Files", "files")
        self.plot_check = Switch("Save a plot too, as PNG")
        self.plot_check.setChecked(True)
        self.plot_check.setToolTip("An image of the spectrum, beside the FITS file and with its name")
        self.overwrite_check = Switch("Replace files without asking")
        self.overwrite_check.setToolTip("Skips the question when the output is there already. "
                                        "Off again the next time the window opens.")
        self.download_check = Switch("Copy the result to this computer")
        self.download_check.setChecked(True)
        self.download_check.setToolTip(
            "Copies the FITS file and its plot once the job has ended; they stay on the server too. "
            "Without it they are only there.")
        self.download_edit, self.download_action = self._path_field("Folder for the copy", self._browse_download)
        self.download_action.setToolTip("Choose the folder for the copies")
        self.download_edit.setPlaceholderText("Folder on this computer")
        self.download_edit.setToolTip("The folder for the copies. A file that is there already is kept: "
                                      "the new one gets a number.")
        for switch in (self.plot_check, self.overwrite_check, self.download_check):
            block.body.addWidget(toggle_row(switch))
        self.download_row = self.download_check.parentWidget()  # (only on a server)
        self.into_box = stacked(self.download_edit, self._setting("download_dir", self.download_edit, block=block))
        block.body.addWidget(self.into_box)

    def _build_run(self):
        block = self.run_block = self.add_block("How it runs", "run")
        self.now_btn = QPushButton("Run now")
        self.now_btn.setToolTip("Starts at once, on the server's login node. That is shared with everybody: for small data.")
        self.slurm_btn = QPushButton("Slurm job")
        self.slurm_btn.setToolTip("Joins the queue of the cluster, and starts when it has room: for all but small data.")
        for button in (self.now_btn, self.slurm_btn):
            button.setCheckable(True)
        self.now_btn.setChecked(True)
        self.mode_group = QButtonGroup(self)
        self.mode_group.addButton(self.now_btn)
        self.mode_group.addButton(self.slurm_btn)
        self.mode_reason = FieldNote()
        self._as_name = block.add_row(
            "Run as", segmented([self.now_btn, self.slurm_btn], stretch=True), note=self.mode_reason)

        def row(name, key, field, note=None):
            return block.add_row(name, field, note=self._setting(key, field, note, block))

        self.ncpu_spin = QSpinBox()  # (its range and what 0 says: _show_run_kind)
        row("CPUs", "ncpu", self.ncpu_spin)
        self.chunk_spin = QSpinBox()
        self.chunk_spin.setRange(8, 65536)
        self.chunk_spin.setSuffix(" MB per CPU")
        self.chunk_spin.setValue(DEFAULT_CHUNK_MB)
        self.chunk_spin.setToolTip("How much data each CPU reads at a time. It takes about three times as much memory: "
                                   "lower it if memory is short.")
        row("Read block", "chunkmb", self.chunk_spin)
        self.partition_combo = QComboBox()
        self.partition_combo.setEditable(True)
        self.partition_combo.setToolTip("The queue the job goes to, with the longest time it allows. "
                                        "A name that is not in the list can be typed.")
        self._reset_partitions()
        self.mem_spin = QSpinBox()
        self.mem_spin.setRange(0, 4096)
        self.mem_spin.setSuffix(" GB")
        self.mem_spin.setSpecialValueText("Default")
        self.mem_spin.setToolTip("Memory for the whole job; Default asks for none, and gets what the cluster gives. "
                                 "A run needs about three read blocks for each CPU.")
        self.time_edit = QLineEdit()  # (what an empty one means: _show_limit)
        self.time_edit.setToolTip("Slurm ends the job after this long, finished or not. Automatic is three times the "
                                  "estimate, and 1 hour at least; to set it, type hours:minutes:seconds.")
        self.limit_hint = FieldNote()
        self._slurm_names = (
            row("Partition", "partition", self.partition_combo),
            row("Memory", "memory", self.mem_spin),
            row("Time limit", "time_limit", self.time_edit, self.limit_hint),
        )
        self.container_edit = PathEdit()
        self.container_edit.setPlaceholderText("Automatic")
        self.container_edit.setToolTip(self.CONTAINER_TIP)
        self.runtime_label = FieldNote()
        self._container_name = row("Container", "container", self.container_edit, self.runtime_label)

    def _wire(self):
        self.local_btn.clicked.connect(lambda: self._set_run_on("local"))
        self.server_btn.clicked.connect(lambda: self._set_run_on("server"))
        self.data_edit.textChanged.connect(self._data_changed)
        self.data_edit.returnPressed.connect(self._scan_soon)
        self.output_edit.textEdited.connect(lambda t: setattr(self, "_output_touched", bool(t.strip())))
        self.output_edit.editingFinished.connect(self._complete_output)
        self.download_edit.editingFinished.connect(self._complete_download)
        self.time_edit.textChanged.connect(self._show_limit)
        self.partition_combo.currentTextChanged.connect(self._show_limit)
        self.baselines_combo.currentIndexChanged.connect(self._baselines_chosen)
        self.download_check.toggled.connect(self._download_toggled)
        for changed in (self.output_edit.textChanged, self.plot_check.toggled, self.download_check.toggled,
                        self.download_edit.textChanged):
            changed.connect(self._output_changed)
        for changed in (
            self.freqres_combo.currentIndexChanged, self.chanavg_spin.valueChanged,
            self.binwidth_spin.valueChanged, self.startfreq_spin.valueChanged,
            self.endfreq_spin.valueChanged, self.tstart_edit.textChanged, self.tend_edit.textChanged,
        ):
            changed.connect(self._plan_changed)
        self.ncpu_spin.valueChanged.connect(self._cpus_changed)
        self.pol_combo.currentIndexChanged.connect(self._product_chosen)
        self.now_btn.clicked.connect(lambda: self._mode_chosen("direct"))
        self.slurm_btn.clicked.connect(lambda: self._mode_chosen("slurm"))
        self.container_edit.editingFinished.connect(self._container_changed)
        for key, does in (("Ctrl+O", self._choose_data), ("F5", self._scan_soon)):
            QShortcut(QKeySequence(key), self, lambda does=does: self._state == IDLE and does())
        # What was wrong, and how the last run ended, is over as soon as any setting
        # is changed (typing in a spin box or the partition's field is typing in the
        # line edit inside it, which does not tell of the steps of the arrows)
        # (a block that opens changes nothing, and _switch_view sees to the choice of the computer)
        others = [self.local_btn, self.server_btn, *(block.heading for block in self.blocks.values())]
        for w in self.column.findChildren((QLineEdit, QAbstractSpinBox, QComboBox, QAbstractButton)):
            changed = (w.textChanged if isinstance(w, QLineEdit) else w.valueChanged if isinstance(w, QAbstractSpinBox)
                       else w.currentIndexChanged if isinstance(w, QComboBox)
                       else w.toggled if w.isCheckable() and w not in others else None)
            if changed is not None:
                changed.connect(self._setting_changed)

    @staticmethod
    def _num(key, default, cast=float, lo=None, hi=None):
        """A number from the saved settings; the default if it is missing,
        not a number or not finite (a hand-edited or older file never stops
        the window from opening)."""
        try:
            value = float(_get(key, default))
        except (TypeError, ValueError):
            return default
        if not math.isfinite(value):
            return default
        if lo is not None:
            value = max(lo, value)
        if hi is not None:
            value = min(hi, value)
        return cast(value)

    def _load_settings(self):
        num = self._num
        self.binwidth_spin.setValue(num("binwidth", 1.0, float, 0.01, 3600.0))
        self.uvmin_spin.setValue(num("uvmin", 130.0, float, 0.0, 1e6))
        self.uvmax_spin.setValue(num("uvmax", 500.0, float, 0.0, 1e6))
        # (two boxes to tick until 1.4, of which that of the autocorrelations counted first)
        which = AUTOCORR if _get("autocorr", False, bool) else EVERY_ONE if _get("uv_all", False, bool) else BY_LENGTH
        self.baselines_combo.setCurrentIndex(self.baselines_combo.findData(which))
        self._show_baselines()
        self._product = str(_get("pol", "I"))
        # Until data is read: the products of the kind of data used last
        self._fill_products(next((p for p in (CIRCULAR, STOKES) if self._product in p), LINEAR))
        i = self.freqres_combo.findData(_get("freqres", "auto"))
        self.freqres_combo.setCurrentIndex(max(0, i))
        self.chanavg_spin.setValue(num("chanavg", 1, int, 1, 65536))
        # (one number stood for both kinds of run on a server, where Automatic
        # of one became the 1 of the other)
        before = num("ncpu_server", 0, int, 0, 4096)
        self._cpus = {
            "local": num("ncpu_local", 0, int, 0, 4096),
            "direct": num("ncpu_direct", 0, int, 0, DIRECT_SERVER_CPUS),
            "slurm": num("ncpu_slurm", before if before > 1 else SLURM_DEFAULT_CPUS, int, 1, 4096),
        }
        self._show_run_kind()
        self.chunk_spin.setValue(num("chunkmb", DEFAULT_CHUNK_MB, int, 8, 65536))
        self.plot_check.setChecked(_get("saveplot", True, bool))
        self.download_check.setChecked(_get("download", True, bool))
        self.download_edit.setText(str(_get("download_dir", default_download_dir())))
        self._complete_download()
        self.mem_spin.setValue(num("slurm_mem", 0, int, 0, 4096))
        limit = str(_get("slurm_limit", ""))
        self.time_edit.setText(limit if _TIME_LIMIT.match(limit) else "")
        self._pref_run_on = _get("run_on", "local")
        self._pref_partition = str(_get("slurm_partition", ""))  # chosen once its server has listed it
        self._plan_changed()  # (what the resolution chosen leaves to set)

    def _save_settings(self):
        which = self.baselines_combo.currentData()
        _put("binwidth", self.binwidth_spin.value())
        _put("uvmin", self.uvmin_spin.value())
        _put("uvmax", self.uvmax_spin.value())
        _put("uv_all", which == EVERY_ONE)
        _put("autocorr", which == AUTOCORR)
        _put("pol", self._product)
        _put("freqres", self.freqres_combo.currentData())
        _put("chanavg", self.chanavg_spin.value())
        for kind, n in self._cpus.items():
            _put(f"ncpu_{kind}", n)
        _put("chunkmb", self.chunk_spin.value())
        _put("saveplot", self.plot_check.isChecked())
        _put("download", self.download_check.isChecked())
        _put("download_dir", self._download_dir())
        _put("slurm_mem", self.mem_spin.value())
        _put("slurm_limit", self.time_edit.text().strip())
        _put("slurm_partition", self._partition() or self._pref_partition)
        _put("run_on", "server" if self._is_server() else "local")
        _put("last_data_server" if self._is_server() else "last_data_local", self.data_edit.text())

    def _baselines_chosen(self, _index):
        self._show_baselines()
        self._update_state()

    def _show_baselines(self):
        """The limits of the length are there where it decides."""
        which = self.baselines_combo.currentData()
        self.uv_box.setVisible(which == BY_LENGTH)
        said, tip = {
            BY_LENGTH: ("Pairs of stations, by how far apart they are; 130 to 500 λ suit LOFAR.",
                        "Which pairs of stations count: those as far apart as the limits under it say"),
            EVERY_ONE: ("Every pair of stations, however close or far apart.", "Every pair of stations counts"),
            AUTOCORR: ("The total power that each station measures by itself, without another.",
                       "Make the spectrum from the autocorrelations alone: the total power each antenna measures by "
                       "itself. No baseline is used, so there is no length to choose by."),
        }[which]
        self.uv_note.say(said)
        self.baselines_combo.setToolTip(tip)

    def _download_toggled(self, on):
        """The folder for the copies is there to set when copies are made."""
        self.into_box.setVisible(on and self._is_server())

    def _fill_products(self, corr):
        """The products to choose from: Stokes I, and the data's correlations
        ``corr``. The one wanted stays chosen where the data has it."""
        self.pol_combo.blockSignals(True)
        self.pol_combo.clear()
        self.pol_combo.addItem("Stokes I", "I")
        for product in corr:
            if product != "I":  # (some data holds that itself)
                self.pol_combo.addItem(f"Stokes {product}" if product in STOKES else product, product)
        self.pol_combo.setCurrentIndex(max(0, self.pol_combo.findData(self._product)))
        self.pol_combo.blockSignals(False)
        hands = [c for c in LINEAR[:2] if c in corr] or [c for c in CIRCULAR[:2] if c in corr]
        said = []
        if self._product not in ("I", *corr):
            said.append(f"The data has no {self._product}, so Stokes I is chosen.")
        if len(hands) == 2:
            said.append(f"Stokes I, the total intensity, is the mean of {hands[0]} and {hands[1]}.")
        elif hands:
            said.append(f"Stokes I is {hands[0]} alone in this data.")
        self.pol_hint.say(" ".join(said))

    def _product_chosen(self, _index):
        self._product = self.pol_combo.currentData()
        self._plan_changed()

    def _host_key(self):
        return f"container/{server_name(self._conn)}" if self._conn is not None else None

    # ---------------------------- startup / connection --------------------

    def _startup(self):
        env = os.environ.get("SOLARVIEWER_SSH")
        params = None
        if env:
            try:
                params = json.loads(env)
            except (ValueError, TypeError):
                pass
        if params is not None:
            self._set_run_on("server", startup_params=params)
        elif self._pref_run_on == "server" and self._remote() is not None:
            self._switch_view("server")  # (as it was left; Connect… is there, and nothing pops up)
        else:
            self._set_run_on("local")
        self._begin_with()

    def _begin_with(self):
        """The keys go to what a new spectrum begins with: the way to a server, or
        the field for the data."""
        button = self.empty_page.form.button
        if self._away() and button is not None:
            button.setFocus()
        elif not self._away() and not self.data_edit.text():
            self.data_edit.setFocus()

    def _remote(self):
        """remote_dynspec, or None (paramiko may be missing; local mode still works)."""
        if self._remote_mod is None and not self._remote_error:
            try:
                from . import remote_dynspec

                self._remote_mod = remote_dynspec
            except Exception as e:
                self._remote_error = str(e)
        return self._remote_mod

    def _is_server(self):
        return self.server_btn.isChecked()

    def _connected(self):
        try:
            return self._conn is not None and self._conn.is_connected()
        except Exception:
            return False

    def _server_unavailable_text(self):
        if "paramiko" in self._remote_error.lower():
            return f"This computer cannot use servers: {not_installed('paramiko')}"
        return f"The part of SolarViewer that uses servers could not be loaded: {self._remote_error}"

    def _set_run_on(self, kind, startup_params=None):
        if self._state != IDLE:
            self._sync_run_on_buttons()
            return
        if kind == self._last_view and (kind == "local" or self._conn is not None or self._conn_connecting):
            return  # (what was entered and found there stays)
        if kind == "local":
            self._drop_connect_attempt()  # or its answer would bring the Server view back
        if kind == "server":
            if self._remote() is None:
                self.banner.say(self._server_unavailable_text(), "error")
                kind = "local"
            elif self._conn is None and startup_params is not None:
                self._switch_view("server")
                self._connect_silently(startup_params)
                return
            elif self._conn is None:  # (who thinks better of it finds all as it was)
                self._sync_run_on_buttons()
                self._connect_dialog()
                return
        self._switch_view(kind)
        self._offer_resume()
        self._scan_soon()

    def _sync_run_on_buttons(self):
        (self.server_btn if self._last_view == "server" else self.local_btn).setChecked(True)

    def _switch_view(self, kind):
        """Show the controls for ``kind`` ("local" or "server")."""
        previous = self._last_view
        if previous is not None:  # (what its field has now, typed a moment ago maybe)
            _put("last_data_server" if previous == "server" else "last_data_local",
                 self.data_edit.text())
        self._last_view = kind
        self._clear_outcome()
        if previous != kind:
            self._hide_resume()  # an offer made for the other view or server is not valid here
        self._scan_token += 1
        self._connect_error = ""
        server = kind == "server"
        (self.server_btn if server else self.local_btn).setChecked(True)
        self.download_row.setVisible(server)
        self._download_toggled(self.download_check.isChecked())
        self.browse_action.setToolTip("Choose a folder or a Measurement Set on the server" if server
                                      else "Choose a folder of Measurement Sets, or some of them")
        self.output_action.setToolTip("Choose the folder on the server; the file keeps its name" if server
                                      else "Choose the name and the folder")
        self.data_edit.blockSignals(True)
        self.data_edit.setText(str(_get("last_data_server" if server else "last_data_local", "")))
        self.data_edit.blockSignals(False)
        self._summary = None
        self._output_touched = False
        self._outdir_redirected = False
        self._clear_recommendation()
        self._fill_summary(None)
        self._end_local_scan()
        self._scanning = bool(self.data_edit.text().strip()) and not (server and self._conn is None)
        if self._scanning:  # (else it is read once connected)
            self._bring_settings(True)  # (it was read before)
            self._scan_begun = time.monotonic()
            self._scan_wait()
        else:
            self._scan_over()
        self._show_run_kind()
        self._update_output_hint()
        self._update_state()

    def _show_connection(self):
        """The server connected to, under the choice of it, and what the link
        after it does."""
        host = server_name(self._conn) if self._conn is not None else ""
        self.server_btn.setToolTip(
            f"The data is on {host or 'a server, reached over SSH,'} and is read there. Only the result comes here.")
        self.conn_row.setVisible(self._is_server() and bool(host))
        if not host:
            return
        connected = self._connected()
        self.conn_label.setFullText(host if connected else "Connection lost")
        self.conn_label.setToolTip(f"Connected to {host} as {self._conn.username}" if connected else "")
        text, tip = ("Change…", "Sign in to another server") if connected else (
            "Sign in again…", "A lost connection is made again by itself when it is needed. If that fails, "
                              "the server may want a password or a code.")
        self.connect_btn.setText(text)
        self.connect_btn.setToolTip(tip)

    def _connect_silently(self, params):
        """Reuse the main window's server (keys or agent; no password asked)."""
        self._conn_connecting = True
        self._main_server = params
        self._connect_error = ""
        self._connect_try += 1
        token = self._connect_try
        self._update_state()

        def work():
            from ..remote.ssh_manager import SSHConnection

            c = SSHConnection()
            c.connect(
                params.get("host"), port=params.get("port"),
                username=params.get("username"), key_path=params.get("key_path"),
            )
            return c

        task = _Task(work)
        task.result.connect(lambda c, t=token: self._silently_connected(t, c))
        task.failed.connect(lambda e, t=token: t == self._connect_try and self._silent_failed(e))
        task.start()

    def _silently_connected(self, token, conn):
        if token == self._connect_try:
            self._connected_ok(conn)
        else:  # cancelled meanwhile: nobody will use this connection
            _Task(conn.disconnect).start()

    def _drop_connect_attempt(self):
        """Whatever a silent connect reports later is dropped."""
        self._connect_try += 1
        self._conn_connecting = False

    def _stop_connecting(self):
        self._drop_connect_attempt()
        self._update_state()
        self._begin_with()

    def _silent_failed(self, error):
        self._conn_connecting = False
        self._connect_error = why_failed(error)
        self._update_state()
        self._begin_with()

    def _connect_dialog(self):
        if self._remote() is None:
            self.banner.say(self._server_unavailable_text(), "error")
            return
        try:
            from ..remote import ConnectionDialog
        except ImportError as e:
            self.banner.say(f"“Connect to a server” could not be opened: {why_failed(e)}.", "error")
            return
        self._drop_connect_attempt()  # (nothing lands behind the dialog)
        dialog = ConnectionDialog(self)
        following = self._state == REMOTE  # (a job, whose server gives no answer)
        env = os.environ.get("SOLARVIEWER_SSH")
        if following or self._conn is not None and not self._connected():
            dialog.connect_to(self._conn.connect_params)
        elif env and self._conn is None:
            try:
                dialog.connect_to(json.loads(env))
            except (ValueError, TypeError, AttributeError):
                pass
        conn = dialog.get_connection() if dialog.exec_() == QDialog.Accepted else None
        if following:
            if conn is not None:
                self._signed_in_again(conn)
        elif conn is not None:
            self._connected_ok(conn)
        else:
            self._update_state()

    def _signed_in_again(self, conn):
        """Go on following the job over a new connection to its server."""
        there, here = server_name(self._conn), server_name(conn)
        if here != there:
            self.banner.say(f"The job is on {there}, not on {here}: sign in to that one to follow it.", "warning",
                            ("Sign in again…", self._connect_dialog))
            _Task(conn.disconnect).start()
            return
        self.banner.hide()
        self._conn = conn
        self._offline_since = None
        self._poll_busy = False  # (the one under way waits for the old connection)
        if self._state == REMOTE:  # (else the old one came back meanwhile, and the job has ended)
            self._log("Signed in again.")
            self._poll_timer.start(2000)
            self._poll()
            self._tick()
        self._update_state()

    def _connected_ok(self, conn):
        before, self._conn = self._conn, conn
        self._conn_connecting = False
        if before is not None and self._is_server() and (
                server_name(before), before.username) == (server_name(conn), conn.username):
            # a lost connection made again: the settings, and what was found there, stand
            if self._summary is None:
                self._scan_soon()
            self._offer_resume()
            self._update_state()
            return
        self._runtime = None
        self._partitions = None
        self._partitions_asked = False
        self._pref_partition = self._partition() or self._pref_partition
        self._reset_partitions()
        self._server_home = ""
        self._hide_resume()
        container = _get(self._host_key() or "container/-", "")
        if container:
            self.container_edit.setText(str(container))
        else:
            self.container_edit.clear()
        self._last_container = self.container_edit.text().strip()
        self._switch_view("server")
        self._begin_with()
        self._offer_resume()
        self._scan_soon()

    # ---------------------------- data and scan ---------------------------

    def _data_changed(self, _text=None):
        """The text of the Data field changed: whatever a scan of the old text
        reports is dropped (the token), and a new scan follows a pause."""
        self._scan_token += 1
        self._end_local_scan()
        self._summary = None
        self._clear_recommendation()
        if self._mode() == "direct":
            self._mode_touched = False  # (Run now was chosen for the data of before, this may be too much)
        self._default_output = ""
        if not self._output_touched:
            self._show_output("")
        self._fill_summary(None)
        self._clear_outcome()
        self._scanning = bool(self.data_edit.text().strip())
        if self._scanning:
            self._scan_begun = time.monotonic()
            self._scan_wait()
        else:
            self._scan_over()
        self._scan_timer.start(1000 if self._is_server() else 600)
        self._update_state()

    def data_chosen(self, text):
        """``text`` (a path, or several with ; between them) is the data from now on."""
        self.data_edit.setText(text)

    def _scan_soon(self):
        self._scan_timer.start(50)

    def _clear_recommendation(self):
        self._recommendation = None
        self.mode_reason.say("")

    def _scan_over(self, error=""):
        """Nothing is being read; ``error`` says why the data could not be. What is
        wrong with the path is told at its field, the rest in the large part."""
        self._scan_doing = ""
        self._scan_clock.stop()
        self._scan_error = error
        self.data_note.refuse(error if error.startswith(_PATH_MISTAKES) else "")
        set_tone(self.data_edit, "error" if self.data_note.wrong() else None)

    def _scan_wait(self, text=""):
        """Say what the scan is at: it turns, and counts the time, until
        _scan_over() says how it went."""
        self._scan_over()
        self._scan_doing = text
        self._scan_clock.start(1000)
        self._scan_tick()

    def _scan_tick(self):
        waited = time.monotonic() - self._scan_begun
        clock = duration(round(waited)) if waited >= SCAN_CLOCK_AFTER_S else ""
        self.get_page.say("Reading the data", " · ".join(filter(None, (self._scan_doing, clock))))

    def _scan_progress(self, token, done, total):
        if token == self._scan_token and total > 1:
            self._scan_doing = f"{done:,} of {count_sets(total)}"
            self._scan_tick()

    def _end_local_scan(self):
        """Stop a scan whose answer is no longer wanted, so that the next one
        does not wait for it."""
        proc, self._scan_proc = self._scan_proc, None
        if proc is not None:
            proc.terminate()

    def _paths(self):
        """The data paths; on this computer made absolute (~ expanded), so the
        scan, the check and the engine all see the same place."""
        paths = split_paths(self.data_edit.text())
        if not self._is_server():
            paths = [os.path.abspath(os.path.expanduser(p)) for p in paths]
        return paths

    def _scan_place(self):
        """Where the data is read: None for this computer, else the connection."""
        return self._conn if self._is_server() else None

    def _scan_now(self):
        paths = self._paths()
        self._scan_token += 1
        token = self._scan_token
        self._summary = None
        if not paths:
            self._scanning = False
            self._scan_over()
            self._update_state()
            return
        self._scanning = True
        self._scan_again = self._scan_place() in self._scan_busy
        if self._scan_again:
            # one scan at a time in a place (each is a process, on the server a
            # container start on a shared node); this one follows when it is over
            self._end_local_scan()
            self._scan_wait("The server is still reading the data given before" if self._is_server() else "")
            self._update_state()
            return
        self._scan_begun = time.monotonic()
        if not self._is_server():
            self._scan_wait()
            self._update_state()

            def started(proc, t=token):
                self._scan_proc = proc
                if t != self._scan_token:  # the data changed as it started
                    self._end_local_scan()

            task = _Task(lambda: local_scan(
                paths, on_start=started, on_progress=lambda *n: task.note.emit(n)))
            task.note.connect(lambda n, t=token: self._scan_progress(t, *n))
            task.result.connect(lambda raw, t=token: self._scan_done(t, raw))
            task.failed.connect(lambda e, t=token: self._scan_failed(t, e))
            self._start_scan_thread(task)
            return
        remote = self._remote()
        if self._conn is None or remote is None:
            self._scanning = False
            self._scan_over()
            self._update_state()
            return
        bad = [p for p in paths if not p.startswith("/")]
        if bad:
            self._scanning = False
            self._scan_over("On the server, give the full path starting with /.")
            self._update_state()
            return
        if self._engine_source is None:
            try:
                with open(ENGINE_PATH, "r", encoding="utf-8") as f:
                    self._engine_source = f.read()
            except OSError as e:
                self._scan_failed(token, e)
                return
        hints = [h for h in (self.container_edit.text().strip(),) if h]
        self._scan_wait("Looking for the software on the server" if self._runtime is None else "On the server")
        self._update_state()
        scan = _ServerScan(
            remote, self._conn, self._engine_source, paths, self._runtime, hints,
            self._partitions is None and not self._partitions_asked,
            current=lambda t=token: t == self._scan_token,
        )
        scan.stage.connect(lambda name, value, t=token: self._server_stage(t, name, value))
        self._start_scan_thread(scan)

    def _start_scan_thread(self, thread):
        place = self._scan_place()
        self._scan_busy.add(place)
        thread.finished.connect(lambda: self._scan_thread_ended(place))
        thread.start()

    def _scan_thread_ended(self, place):
        self._scan_busy.discard(place)
        if place is None:
            self._scan_proc = None
        if self._scan_again and place is self._scan_place() and not self._closed:
            self._scan_now()

    def _server_stage(self, token, name, value):
        if token != self._scan_token:
            return
        if name == "candidate":
            path, number, total = value
            self._scan_wait(f"Trying {posixpath.basename(path)} on the server, {number} of {total}")
        elif name == "runtime":
            self._runtime = value
            self._show_runtime(value)
            self._scan_wait("On the server")
        elif name == "runtime_error" and not isinstance(value, self._remote().RuntimeUnavailable):
            self._scan_failed(token, value)
        elif name == "runtime_error":
            self._scanning = False
            self._runtime = None
            tried = getattr(value, "details", "") or str(value)
            fixes = "".join(f"{fix}.\n" for fix in getattr(value, "fixes", None) or [])
            self._scan_over(f"{_NO_SOFTWARE}\n{fixes}\nTried:\n{tried}")
            self.runtime_label.say("None that works was found: give the path of one here.", "warning")
            self._update_state()
        elif name == "summary":
            self._scan_done(token, value)
        elif name == "summary_error":
            self._scan_failed(token, value)
        elif name == "home":
            self._server_home = value if value != "/" else ""  # ("/" is what is said when it is not known)
        elif name == "outdir" and not value and self._server_home:
            self._fill_default_output(writable=False)
            self._update_state()
        elif name == "partitions":
            self._partitions_asked = True
            self._partitions = value
            self._fill_partitions(value)
            self._update_state()

    def _show_runtime(self, runtime):
        """What the server reads the data with, in the Container field: its
        placeholder, or under it when it is not what was asked for."""
        used = runtime.container if runtime.kind == "container" else runtime.python
        other = bool(self.container_edit.text().strip()) and not runtime.asked
        self.container_edit.setPlaceholderText(f"Automatic ({posixpath.basename(used)})")
        self.container_edit.setToolTip(f"{self.CONTAINER_TIP}\nIn use: {used}")
        self.runtime_label.say(f"This one does not work there; {used} is used instead." if other else "", "warning")
        key = self._host_key()
        if key and runtime.kind == "container" and runtime.container:
            _put(key, runtime.container)

    def _scan_done(self, token, raw):
        if token != self._scan_token:
            return
        self._scanning = False
        try:
            self._summary = normalize_summary(raw)
        except Exception as e:  # an unexpected shape of the summary
            self._scan_failed(token, e)
            return
        if self._summary["count"] == 0:
            self._scan_failed(token, RuntimeError("no ms found"))
            return
        self._scan_over()
        if not self._is_server() and len(self._paths()) == 1:
            MEASUREMENT_SETS.remember(self._paths()[0])
        self._fill_products(self._summary["corr"] or LINEAR)
        self._fill_default_output()
        self._plan_changed()
        self._update_state()

    def _scan_failed(self, token, error):
        if token != self._scan_token:
            return
        self._scanning = False
        self._summary = None
        self._clear_recommendation()
        self._default_output = ""
        if not self._output_touched:
            self._show_output("")
        self._fill_summary(None)
        self._scan_over(capital(friendly_scan_error(plain_error(error), remote=self._is_server())))
        self._update_state()

    def _data_name(self):
        """What the data is called, in the title and the head: the name of its
        folder or Measurement Set; of several, how many."""
        paths = split_paths(self.data_edit.text())
        if len(paths) > 1:
            return count_sets(len(paths))
        return os.path.basename(paths[0].rstrip("/\\")) if paths else ""

    def _show_subject(self):
        """The head: what the window is for, until there is data; then what that is."""
        name, data = self._data_name(), self._summary
        if self._away():
            self.set_subject(self.WHAT)
            return
        if not name or self.data_note.wrong():
            self.set_subject(self.WHAT, self._choose_data, "Choose data…")
            return
        facts = [name if len(name) <= 30 else f"{name[:16]}…{name[-13:]}"]  # (there is more to say in the line)
        if data:
            facts += [count_sets(data["count"])] if data["count"] > 1 and len(split_paths(self.data_edit.text())) == 1 else []
            facts += [text for label, text in describe_summary(data, self._gather()) if label in ("Frequency", "Time")]
        self.set_subject(" · ".join(facts), self._choose_data)

    def _away(self):
        """Whether the data is on a server that nobody has signed in to yet."""
        return self._is_server() and self._conn is None

    def _show_left(self):
        """The page of the large part that says how things stand."""
        if self._state != IDLE or self._final_status and self._shows_result:
            page = self.run_page
        elif self._away() and self._conn_connecting:
            page = self.connect_page
            page.say("Connecting…", f"Signing in to {self._main_server.get('host')}, the server of SolarViewer's main window")
        elif self._away():
            self._offer_connection()
            page = self.empty_page
        elif self._scanning or self._summary is not None:
            page = self.get_page
        elif self._scan_error and not self.data_note.wrong():
            page = self.trouble_page
            self.trouble_page.say("", self._scan_error, "error")
            lost = self._is_server() and not self._connected()
            software = self._scan_error.startswith(_NO_SOFTWARE)
            self.trouble_page.offer(*[self.software_btn] * software, self.again_btn, *[self.sign_in_btn] * lost)
        else:
            self._offer_data()
            page = self.empty_page
        self.get_page.spinner.setVisible(self._scanning)
        if self.pages.currentWidget() is not page:
            self.pages.setCurrentWidget(page)

    def _offer(self, key, small):
        """The empty page says ``small()``, which is made again once ``key`` changes."""
        if key != self._offered:
            self._offered = key
            self.empty_page.offer(small())

    def _offer_connection(self):
        """Nobody is signed in to the server that the data is on."""
        why, host = self._connect_error, self._main_server.get("host") or "The server"
        again = Start("", "Try again", f"Sign in to {host} once more", lambda: self._connect_silently(self._main_server))
        self._offer(("connect", why, host), lambda: Small(
            "server", "Connect to the server that has the data",
            f"{host} could not be reached: {why.rstrip('.')}." if why
            else "The Measurement Sets are read there, and only the spectrum comes to this computer.",
            Start("server", "Connect…", "Sign in to a server over SSH", self._connect_dialog), links=(again,) if why else ()))

    def _offer_data(self):
        """There is no data yet: how to choose some."""
        what = "The folder that an observation was written to, or one Measurement Set in it: a folder whose name ends in .ms"
        if self._is_server():
            host = server_name(self._conn)
            self._offer(("server", host), lambda: Small(
                "folder-open", f"Choose data on {host}", what,
                Start("folder-open", "Choose a folder…", "Look through the folders of the server", self._browse_remote_folder)))
            return
        ways = [Start("", "Several Measurement Sets…", "Choose some of those in a folder", self._browse_files)]
        if self._link.connected:
            ways.append(Start("", "From images: Light curves and spectra", "Make a spectrum from the images of a series instead",
                              self._open_light_curves))
        lately = MEASUREMENT_SETS.paths()[:4]
        self._offer(("here", *lately, len(ways)), lambda: Small(
            "folder-open", "Choose the data", what,
            Start("folder-open", "Choose a folder…", "The folder of Measurement Sets, or one of them", self._browse_folder),
            "or drop it here", tuple(zip(lately, map(told_path, lately))), "Used lately", links=tuple(ways)))

    def _open_light_curves(self):
        """The window that makes a spectrum from images is one of the main window."""
        self._link.send({"open_window": "light curves"})

    def _show_range(self, summary):
        """What each end of the range is while none is typed, once the data is
        known: the end of the data."""
        lo, hi, first, last = (summary[k] if summary else None for k in ("fmin", "fmax", "tmin", "tmax"))
        for w, value, what, end in ((self.startfreq_spin, lo, "Lowest", "begins"), (self.endfreq_spin, hi, "Highest", "ends")):
            known = value is not None  # (four digits fit the field at the window's smallest)
            own = f"{what} ({value:.{2 if value < 100 else 1 if value < 1000 else 0}f})" if known else what
            if w.specialValueText() != own:
                w.setSpecialValueText(own)
            w.setToolTip(f"The {what.lower()} frequency to include. At 0 it is where the data {end}" + (f", {value:.3f} MHz." if known else "."))
        for w, value, what, end in ((self.tstart_edit, first, "First", "begins"), (self.tend_edit, last, "Last", "ends")):
            text = "" if value is None else mjd_seconds_to_text(value)
            w.setPlaceholderText(f"{what} ({text[11:]})" if text else what)
            w.setToolTip(f"The {what.lower()} time to include, in UTC. Empty, it is where the data {end}" + (f", {text}" if text else "")
                         + ". A time without a date is of the day of the data; MJD seconds can be given too.")

    def _fill_summary(self, summary):
        """What one will get: what a run with the settings as they are makes of the
        data, how long that takes and where it goes; and what the data is."""
        self._show_range(summary)
        while self._remarks.count():
            discard(self._remarks.takeAt(0).widget())
        for part in (self.coverage, self.get_facts):
            part.setVisible(bool(summary))
        self.freqres_combo.setItemText(0, "Automatic")
        if not summary:
            self.step_hint.say("")
            return
        p = self._gather()
        rows = dict(describe_summary(summary, p))
        channels, how = auto_freq_plan(summary, p)
        bins = time_bins(summary, p)
        auto = auto_freq_plan(summary, dict(p, freqres="auto", chanavg=effective_chanavg("auto", self.chanavg_spin.value())))
        if auto[0]:
            does = "per subband" if auto[1].startswith("one per ") else auto[1].removeprefix("each ")
            self.freqres_combo.setItemText(0, f"Automatic: {does}")  # (short, for the field at the window's smallest)
        step, blank = time_step(summary, p)
        if blank:
            self.step_hint.say(f"The data has a time every {step:.4g} s: a shorter bin leaves blanks.", "warning")
        else:
            self.step_hint.say(f"The data has a time every {step:.4g} s." if step else "")
        if channels and bins != 0:
            times = f"{counted(bins, 'time step')} × " if bins else ""
            self.get_page.say(times + counted(channels, "channel"))
        else:
            self.get_page.say("Nothing", capital(rows["Spectrum"]) + ".")  # (in red it is told at the field)
        for label in ("Skipped", "Overlap", "Blank"):
            if label in rows:
                self._remarks.addWidget(Remark(f"{rows[label]}.", "warning", self._row_tip(label, summary)))
        self.get_facts.say(self._result_facts(summary, p, bins, channels, how) + [
            ("From", f"{rows['Layout']}\n{rows['Size']}", "")])  # (more of the data is in the head)
        self._show_coverage(summary, p)

    def _result_facts(self, summary, p, bins, channels, how):
        """The lines under the figure: [(name, text, tooltip), ...]."""
        facts = []
        if bins and channels:
            first, last = times_of(summary, p)
            facts.append(("Times", f"{first[:19]} to {last[11:] if last[:10] == first[:10] else last} UTC, "
                                   f"one every {p['binwidth']:g} s", ""))
            low, high = frequencies_of(summary, p)
            how = how.replace("one per", "one channel per").replace("each the", "each channel the").replace("as in", "channels as in")
            facts.append(("Frequencies", f"{low:.3f} to {high:.3f} MHz, {how}", ""))
        if not p["output"] or not channels or bins == 0:  # (nothing is written then)
            return facts
        path = posixpath if p["remote"] else os.path
        files = [path.basename(p["output"]) + (f", {size_text(fits_size(bins, channels))}" if bins and channels else "")]
        plot = plot_path_for(p["output"], p["remote"])
        if p["saveplot"] and plot != p["output"]:
            files.append(f"{path.basename(plot)}, a plot of about 1500 × 900 pixels")
        facts.append(("Files", "\n".join(files), "The spectrum as a FITS file, and an image of it"))
        folder = path.dirname(p["output"])
        if p["remote"]:
            where = f"{folder} on {server_name(self._conn)}"
            if p["download"] and p["download_dir"]:
                where += f"\nthen copied to {told_folder(p['download_dir'])}"
        else:
            where = told_folder(folder)
        facts.append(("Saved in", where, ""))
        run_time = self._run_time_text(summary, p)
        if run_time and bins and channels:
            facts.append(("Takes", run_time, "A guess from the size of the data: it can take half as long, or twice"))
        return facts

    def _show_coverage(self, summary, p):
        """The picture of what the data covers, and what the spectrum takes of it."""
        pieces = [(item["tmin"], item["tmax"], item["step"], *w[:3]) for item in summary["items"] for w in item["windows"]
                  if item["tmin"] is not None and item["tmax"] is not None]
        self.coverage.setVisible(bool(pieces))
        if not pieces:
            return
        blocks = []
        for first, last, step, low, high, channels in pieces:  # (each to its edges: these are the middles of its ends)
            width = (high - low) / max(channels - 1, 1)
            blocks.append((first - step / 2, last + step / 2, low - width / 2, high + width / 2))
        begin, end, bottom, top = (pick(block[at] for block in blocks) for at, pick in enumerate((min, max, min, max)))
        # (the clocks of two bands can differ by some ms: what is not half a step from the first or last time is there too)
        near = max(piece[2] for piece in pieces) / 2
        blocks = [(begin if first - begin < near else first, end if end - last < near else last, low, high)
                  for first, last, low, high in blocks]
        span = _times_used(begin, end, p)
        bottom, top = max(bottom, p["startfreq"] or bottom), min(top, p["endfreq"] or top)
        times = [mjd_seconds_to_text(t) for t in (min(piece[0] for piece in pieces), max(piece[1] for piece in pieces))]
        if times[0][:10] == times[1][:10]:
            times = [text[11:] for text in times]
        band = min(piece[3] for piece in pieces), max(piece[4] for piece in pieces)
        self.coverage.show_data(blocks, (*span, bottom, top) if span and top >= bottom else None, times,
                                [f"{frequency:.1f} MHz" for frequency in band])

    @staticmethod
    def _row_tip(label, summary):
        if label == "Skipped":
            return "\n".join(summary["failed"][:20]) + ("\n…" if len(summary["failed"]) > 20 else "")
        if label == "Overlap":
            names = summary["overlapping"]
            return ("A beam on another source or a copy in the same folder, most likely. To leave it out, give only "
                    "the Measurement Sets you want, separated by ;\n\n" + "\n".join(names[:20]) + ("\n…" if len(names) > 20 else ""))
        return "Make the time bin longer"

    def _bring_settings(self, there):
        """What can be set shows only with data to set it for."""
        if there == self._settings_there:
            return
        self._settings_there = there
        for name in (self.time_bin_name, self.freq_bin_name, self.baselines_name, self.product_name, self.output_name):
            self.show_row(name, there)
        for block in self.blocks.values():
            block.setVisible(there)

    def _show_settings(self):
        """The settings come with the data, or once reading it takes a moment (not
        with each letter of a path), and beside the titles of the blocks stands
        what is set in them."""
        if self.data_name.isHidden() != self._away():
            self.show_row(self.data_name, not self._away())
        if self.pages.currentWidget() in (self.empty_page, self.connect_page):
            self._bring_settings(False)
        elif not self._scanning or time.monotonic() - self._scan_begun >= SETTINGS_AFTER_S:
            self._bring_settings(True)
        if not self._settings_there:
            return
        low, high = (f"{spin.value():g}" if spin.value() else "" for spin in (self.startfreq_spin, self.endfreq_spin))
        first, last = (edit.text().strip() for edit in (self.tstart_edit, self.tend_edit))
        averaged = self.chanavg_spin.value() if self.chanavg_spin.isEnabled() else 0
        limits = {"frequency": range_text(low, high, " MHz"), "time": range_text(first, last),
                  "averaging": f"averaged by {averaged:,}" if averaged > 1 else ""}
        names = [name for name, text in limits.items() if text]
        if not names:
            said = "all of it"
        elif len(names) == 1 and len(limits[names[0]]) <= 18:  # (there is room for about so many letters)
            said = limits[names[0]]
        else:
            said = ", ".join(names) if len(names) < 3 else "3 settings"
        self.range_block.set_aside(said)
        files = "FITS and plot" if self.plot_check.isChecked() else "FITS alone"
        if self._is_server():
            files += ", copied here" if self.download_check.isChecked() else ", on the server"
        self.files_block.set_aside(files)
        cpus = self.ncpu_spin.value()
        kind = self._run_kind()
        if kind == "local":
            said = counted(cpus, "CPU") if cpus else f"all {local_cpu_count()} CPUs"
        else:
            how = "Slurm job" if kind == "slurm" else "at once"
            said = f"{how}, {counted(cpus or DIRECT_SERVER_CPUS, 'CPU')}"
        self.run_block.set_aside(said)

    def _what_happens(self):
        """What pressing the button does, for the foot."""
        kind = self._run_kind()
        if kind == "local":
            return "Runs on this computer for as long as this window is open"
        host = server_name(self._conn)
        return (f"Waits in the queue of {host}, then runs there" if kind == "slurm" else f"Runs on {host}") + (
            ". This window can be closed meanwhile")

    def _output_changed(self, *_):
        """What is written, or where to, has changed."""
        self._update_output_hint()
        if self._summary:
            self._fill_summary(self._summary)

    def _run_time_text(self, summary, p):
        nbytes, count = data_read(summary, p)
        if not nbytes:
            return ""
        if not p["remote"]:
            return local_run_time(nbytes, count, p["ncpu"] or local_cpu_count(), self._local_runs())
        if self._recommendation is None:
            return ""
        text = rough_duration(self._recommendation[2])
        return text + (", after the wait in the queue" if p["mode"] == "slurm" else "")

    @staticmethod
    def _local_runs():
        """[(bytes per second, processes)] of the last long runs on this computer."""
        try:
            return [(float(speed), int(n)) for speed, n in json.loads(_get("local_runs", "[]")) if speed > 0]
        except (TypeError, ValueError):
            return []

    def _note_local_run(self):
        """Keep how fast the run that just ended went, for the next guess (a
        short one says little of the disk)."""
        nbytes, seconds = self._reads, time.monotonic() - self._started
        if nbytes and seconds >= LONG_RUN_S:
            workers = self._runlog.info.get("ncpu") or 1
            _put("local_runs", json.dumps((self._local_runs() + [(nbytes / seconds, workers)])[-5:]))

    def _plan_changed(self, *_):
        """A setting that decides what a run reads or makes has changed."""
        self._average_changed()
        self._recommend()
        if self._summary:
            self._fill_summary(self._summary)

    def _average_changed(self):
        """What Average can do for the channels chosen, and what 1 means there."""
        channels = self.freqres_combo.currentData()
        self.chanavg_spin.setEnabled(channels != "subband")
        self.chanavg_spin.setSpecialValueText("None" if channels == "channel" else "Automatic")
        self.chanavg_spin.setToolTip({
            "auto": "How many neighbouring channels are averaged into one. Automatic averages only "
                    f"when there would be more than {MAX_COLUMNS:,}.",
            "channel": "How many neighbouring channels are averaged into one; None keeps each as it is.",
            "subband": "Nothing to set: all the channels of a subband are averaged into one.",
        }[channels])

    def _reset_partitions(self):
        self.partition_combo.blockSignals(True)
        self.partition_combo.clear()
        self.partition_combo.addItem(self.DEFAULT_PARTITION, "")
        self.partition_combo.blockSignals(False)

    def _fill_partitions(self, partitions):
        typed = self._partition()  # (before the server had answered)
        self._reset_partitions()
        self.partition_combo.blockSignals(True)
        for name, limit, state, default in partitions or []:
            most = time_limit_seconds(limit)
            allows = f"up to {duration(most)}" if most else "no time limit"
            if default:
                self.partition_combo.setItemText(0, f"{self.DEFAULT_PARTITION} ({name})")
            self.partition_combo.addItem(f"{name} ({allows}{'' if state == 'up' else ', ' + state})", name)
        i = self.partition_combo.findData(typed or self._pref_partition)
        self.partition_combo.setCurrentIndex(max(0, i))
        if typed and i < 0:
            self.partition_combo.setEditText(typed)
        elif i >= 0:
            self._pref_partition = ""  # (the field has it; one this server lacks is kept for the other)
        self.partition_combo.blockSignals(False)
        self.partition_combo.lineEdit().home(False)  # (the start of a long name shows, not its end)
        self._plan_changed()

    def _partition(self):
        text = self.partition_combo.currentText()
        data = self.partition_combo.currentData()
        idx = self.partition_combo.currentIndex()
        if idx >= 0 and self.partition_combo.itemText(idx) == text:
            return data or ""
        return text.strip()  # typed by hand

    def _container_changed(self):
        text = self.container_edit.text().strip()
        if not self._is_server() or text == self._last_container:
            return  # editingFinished also fires when focus just passes through
        self._last_container = text
        key = self._host_key()
        if key:
            _put(key, text)
        self._runtime = None
        self._scan_soon()

    # ---------------------------- output and mode -------------------------

    def _fill_default_output(self, writable=None):
        paths = self._paths()
        remote = self._is_server()
        if remote:
            if writable is None:
                writable = True
            home = self._server_home
        else:
            home = os.path.expanduser("~")
            first = paths[0].rstrip("/\\") if paths else ""
            folder = os.path.dirname(first) if is_ms_name(first) or len(paths) > 1 else first
            writable = os.access(folder or ".", os.W_OK)
        self._outdir_redirected = not writable and bool(home)
        self._default_output = default_output_path(paths, remote, writable, home)
        if not self._output_touched:
            self._show_output(self._default_output)
        elif not self.output_edit.hasFocus():  # (typed before the data was read)
            self._complete_output()

    def _show_output(self, text):
        """An output the window offers, not one the user has set."""
        self.output_edit.blockSignals(True)
        self.output_edit.setText(text)
        self.output_edit.blockSignals(False)
        self._update_output_hint()

    def _output_path(self):
        """The output as a whole path: a name alone goes to the folder of the
        one offered, and a folder ("/" at its end) gets that one's name."""
        text = typed_path(self.output_edit.text())
        if not text:
            return ""
        server = self._is_server()
        folder, name = (posixpath if server else os.path).split(self._default_output)
        if text.endswith("/"):
            text += name
        if server:
            if text.startswith("~/"):  # (stays as it is where the home folder is not known)
                return self._server_home.rstrip("/") + text[1:] if self._server_home else text
            return posixpath.join(folder, text)
        return os.path.abspath(os.path.join(folder, os.path.expanduser(text)))

    def _complete_output(self):
        """The field says where the file will go, whatever part was typed,
        as soon as the folder of the data is known."""
        path = self._output_path() if self._default_output else ""
        if path and path != self.output_edit.text():
            self.output_edit.setText(path)
        self._update_output_hint()

    def _download_dir(self):
        """The folder for the copies as a whole path, "" if none is given: one
        named alone goes into the one offered at first."""
        text = typed_path(self.download_edit.text())
        return text and os.path.abspath(os.path.join(default_download_dir(), os.path.expanduser(text)))

    def _complete_download(self):
        folder = self._download_dir()
        if folder != self.download_edit.text():
            self.download_edit.setText(folder)

    def _update_output_hint(self, *_):
        """What there is to know of the name, or of where the file goes."""
        name, said, tone = typed_path(self.output_edit.text()), "", None
        if name and self._outdir_redirected and not self._output_touched:
            said = "The data's folder cannot be written to, so the file goes to your home folder."
        elif name and not self.output_edit.hasFocus() and not name.lower().endswith((*FITS_NAMES, "/")):
            said, tone = NO_FITS_NAME, "warning"  # (not while it is typed)
        self.output_where.say(said, tone)

    def _run_kind(self):
        """"local", or on a server "direct" (at once, on the login node) or "slurm"."""
        return self._mode() if self._is_server() else "local"

    def _show_run_kind(self):
        """The fields as the kind of run chosen takes them: each kind has a
        number of CPUs of its own, and only a Slurm job the Slurm settings."""
        kind = self._run_kind()
        spin = self.ncpu_spin
        spin.blockSignals(True)
        spin.setRange(1 if kind == "slurm" else 0,
                      {"local": local_cpu_count(), "direct": DIRECT_SERVER_CPUS, "slurm": 4096}[kind])
        spin.setSpecialValueText({
            "local": f"Automatic (all {local_cpu_count()})", "direct": f"Automatic (up to {DIRECT_SERVER_CPUS})", "slurm": "",
        }[kind])
        spin.setSuffix(" requested" if kind == "slurm" else "")
        spin.setValue(self._cpus[kind])
        spin.blockSignals(False)
        spin.setToolTip({
            "local": "Processes working at once. Automatic uses all the CPUs of this computer; "
                     "fewer leave some for other work.",
            "direct": f"Processes working at once, {DIRECT_SERVER_CPUS} at most: the login node is there for everybody.",
            "slurm": "CPUs asked from Slurm; the job uses all of them. More than 8, or than there "
                     "are Measurement Sets, hardly make it faster.",
        }[kind])
        for name in (self._as_name, self._container_name):
            self.run_block.show_row(name, kind != "local")
        for name in self._slurm_names:
            self.run_block.show_row(name, kind == "slurm")

    def _recommend(self):
        """Run now or a Slurm job (unless the user has said which), and how
        long that takes with the CPUs set."""
        self._clear_recommendation()
        nbytes, count = data_read(self._summary, self._gather()) if self._is_server() and self._summary else (0, 0)
        if nbytes:
            remote = self._remote()
            data = {"total_bytes": nbytes, "count": count}
            mode, why, _ = remote.recommend_mode(data)
            if self._partitions == []:
                mode, why = "direct", "no Slurm queue was found on this server"
            if not self._mode_touched:
                (self.slurm_btn if mode == "slurm" else self.now_btn).setChecked(True)
                self._show_run_kind()
            cpus = self.ncpu_spin.value() or DIRECT_SERVER_CPUS
            est = remote.recommend_mode(data, cpus)[2]
            self._recommendation = (mode, why, est)
            self.mode_reason.say(f"{'A Slurm job' if mode == 'slurm' else 'Running now'} is recommended: {why}.")
        self._show_limit()

    def _most_time(self):
        """The longest time (s) the partition chosen allows, None if not known."""
        chosen = self._partition()
        for name, limit, _, default in self._partitions or []:
            if name == chosen or (default and not chosen):
                return time_limit_seconds(limit)
        return None

    def _auto_limit(self):
        """The time limit of a Slurm job when none is typed: room over the
        estimate, within what the partition allows."""
        est = self._recommendation[2] if self._recommendation else 0
        return suggest_time_limit(est or DEFAULT_LIMIT_S / 3, self._most_time())

    def _show_limit(self, *_):
        auto = self._auto_limit()
        self.time_edit.setPlaceholderText(f"Automatic ({auto})")
        typed, most = time_limit_seconds(self.time_edit.text()), self._most_time()
        said = ""
        if typed is not None and most and typed > most:
            said = f"The partition allows {duration(most)} at most: the job may never start."
        elif typed is not None and self._recommendation and typed < time_limit_seconds(auto):
            said = f"Less than Automatic, which the estimate asks for ({auto})."
        self.limit_hint.say(said, "warning")

    def _mode(self):
        return "slurm" if self.slurm_btn.isChecked() else "direct"

    def _mode_chosen(self, mode):
        self._mode_touched = True
        self._show_run_kind()
        self._plan_changed()
        self._update_state()

    def _cpus_changed(self, value):
        self._cpus[self._run_kind()] = value
        self._plan_changed()

    def _show_log(self):
        """Unfold the log of the run, and put the keys into it."""
        self.log_section.set_open(True, remember=False)
        self._log_folded(True)
        self.log_view.setFocus()

    def _log_folded(self, opened):
        """The log, open, has as much of the room as the page over it."""
        self._left.setStretch(self._left.indexOf(self.log_box), 1 if opened else 0)
        self._offer_ways()

    def _choose_data(self):
        """The ways to choose data: a menu under the link, or the field, that asks for it."""
        if self._is_server():
            self._browse_remote_folder()
            return
        asks = self.sender()
        under = self.data_edit if asks is self.browse_action or not self.head.change_button.isVisible() else self.head.change_button
        menu = self._data_menu()
        menu.exec_(under.mapToGlobal(QPoint(0, under.height() + SPACE_XS)))
        menu.deleteLater()

    def _data_menu(self):
        menu = QMenu(self)
        menu.setToolTipsVisible(True)  # (the whole paths)
        menu.addAction("Choose a folder…", self._browse_folder)
        menu.addAction("Several Measurement Sets…", self._browse_files)
        now = self.data_edit.text().strip()
        lately = [path for path in MEASUREMENT_SETS.paths() if path != now][:LATELY]
        if lately:
            menu.addSeparator()
        for path in lately:
            action = menu.addAction(elided_path(menu.fontMetrics(), told_path(path), 360).replace("&", "&&"))
            action.setToolTip(as_typed(path))
            action.triggered.connect(lambda _=False, path=path: self.data_chosen(path))
        return menu

    def _start_dir(self):
        paths = self._paths()
        for p in paths:
            d = p if os.path.isdir(p) else os.path.dirname(p)
            if os.path.isdir(d):
                return d
        return str(_get("last_browse", os.path.expanduser("~")))

    def _browse_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Choose the folder of the Measurement Sets", self._start_dir())
        if d:
            _put("last_browse", d)
            self.data_chosen(d)

    def _browse_files(self):
        """One or more MS (they are folders: the dialog is told to pick several)."""
        dialog = QFileDialog(self, "Choose Measurement Sets", self._start_dir())
        dialog.setFileMode(QFileDialog.Directory)
        dialog.setOption(QFileDialog.DontUseNativeDialog, True)
        dialog.setOption(QFileDialog.ShowDirsOnly, False)
        for view in dialog.findChildren(QListView) + dialog.findChildren(QTreeView):
            view.setSelectionMode(QAbstractItemView.ExtendedSelection)
        if dialog.exec_() == QDialog.Accepted:
            chosen = dialog.selectedFiles()
            if chosen:
                _put("last_browse", os.path.dirname(chosen[0]))
                self.data_edit.setText("; ".join(chosen))

    # Measurement Sets dropped on the window, or the folder of them, are the data
    def dragEnterEvent(self, event):
        if self._state == IDLE and not self._is_server() and any(url.isLocalFile() for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        if paths:
            event.acceptProposedAction()
            self.take_data(paths)

    def take_data(self, paths):
        """These Measurement Sets on this computer, or the folder of them, are the data."""
        self._set_run_on("local")
        self.data_chosen("; ".join(paths))

    def _pick_on_server(self, title, start):
        """The folder picked on the server, "" if none. The browser opens at
        ``start``, the folder the field has now, or where it was last."""
        if not self._connected():
            self._connect_dialog()
            if not self._connected():
                return ""
        from ..remote import RemoteFileBrowser, RemoteFileCache

        if start.startswith("/"):
            RemoteFileBrowser._last_paths[server_name(self._conn)] = start
        picked = []
        browser = RemoteFileBrowser(self._conn, cache=RemoteFileCache(), parent=self, pick="folder")
        browser.setWindowTitle(title)
        browser.pathPicked.connect(picked.append)
        browser.exec_()
        return picked[0] if picked else ""

    def _browse_remote_folder(self):
        now = (self._paths() or [""])[0].rstrip("/")
        picked = self._pick_on_server(
            "Choose the folder of Measurement Sets (or one MS) on the server",
            posixpath.dirname(now) if now.lower().endswith(".ms") else now)
        if picked:
            self.data_edit.setText(picked)

    def _browse_output(self):
        if self._is_server():
            self._browse_remote_output()
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Save the dynamic spectrum as", self._output_path() or "dynamic_spectrum.fits",
            "FITS files (*.fits);;All files (*)",
            options=QFileDialog.DontConfirmOverwrite,  # (nothing is written yet: Create asks)
        )
        if path:
            self._output_touched = True
            self.output_edit.setText(path if os.path.splitext(path)[1] else path + ".fits")

    def _browse_remote_output(self):
        """Pick the server folder for the output; the file name is kept."""
        folder, name = posixpath.split(self.output_edit.text().strip())
        picked = self._pick_on_server("Choose the server folder for the output file", folder)
        if picked:
            self._output_touched = True
            self.output_edit.setText(posixpath.join(picked, name or "dynamic_spectrum.fits"))

    def _browse_download(self):
        d = QFileDialog.getExistingDirectory(
            self, "Download the result to", self._download_dir() or os.path.expanduser("~")
        )
        if d:
            self.download_edit.setText(d)

    # ---------------------------- state -----------------------------------

    def _gather(self):
        """The settings as a dict (see validate_params / build_engine_args)."""
        server = self._is_server()
        start = self.startfreq_spin.value()
        end = self.endfreq_spin.value()
        which = self.baselines_combo.currentData()
        limits = [spin.value() if which == BY_LENGTH else 0.0 for spin in (self.uvmin_spin, self.uvmax_spin)]
        freqres = self.freqres_combo.currentData()
        first, last = (self._summary["tmin"], self._summary["tmax"]) if self._summary else (None, None)
        return {
            "remote": server,
            "data": self._paths(),
            "output": self._output_path(),
            "binwidth": self.binwidth_spin.value(),
            "uvmin": limits[0],  # 0 = no limit
            "uvmax": limits[1],
            "autocorr": which == AUTOCORR,
            "startfreq": start if start > 0 else None,
            "endfreq": end if end > 0 else None,
            "tstart": full_time(self.tstart_edit.text(), first, last),
            "tend": full_time(self.tend_edit.text(), first, last),
            "pol": self.pol_combo.currentData(),
            "freqres": freqres,
            "chanavg": effective_chanavg(freqres, self.chanavg_spin.value()),
            "ncpu": self.ncpu_spin.value(),
            "chunkmb": self.chunk_spin.value(),
            "saveplot": self.plot_check.isChecked(),
            "overwrite": self.overwrite_check.isChecked(),
            "mode": self._mode() if server else "local",
            "partition": self._partition(),
            "time_limit": self.time_edit.text().strip() or self._auto_limit(),
            "most_time": self._most_time(),
            "download": self.download_check.isChecked(),
            "download_dir": self._download_dir(),
        }

    def _can_create(self):
        """(ok, reason): whether Create can be pressed now, and if not why."""
        if self._state != IDLE:
            return False, "One run at a time: this waits for the one under way"
        if self._is_server() and self._conn_connecting:
            return False, "Connecting to the server…"
        if self._away():
            return False, "Connect to a server first"
        if not self._paths():
            return False, self.NO_DATA
        if self._scanning:
            return False, "Reading the data…"
        if self._summary is None:
            return False, "The data could not be read"
        if self._is_server() and self._runtime is None:
            return False, "No software for reading the data was found on the server"
        return True, ""

    def _update_state(self):
        """The one place that decides what shows and what can be pressed, from the
        state of the run, the data and the connection."""
        busy = self._state != IDLE
        self._show_connection()  # (it can drop at any time)
        self._show_subject()
        self._show_left()
        self._show_settings()
        self._show_title()
        self.resume_bar.setVisible(not busy and self._resume_handle is not None)
        self.last_btn.setVisible(not busy and not self._final_status and bool(self._result_path))
        if not busy and not self._final_status:
            ok, reason = self._can_create()
            # (what is missing is said in the large part, with the way to it)
            self._say(self._what_happens() if ok else "", reason)
            if ok:
                self.run_btn.setToolTip("Make it with the settings as they are (Enter)")

    def _show_problems(self, problems):
        """Each of the ``problems`` (see validate_params) is told at its field; the
        first field that is wrong gets the keys. What is only odd stops nothing."""
        self._clear_problem()
        wrong = {key: message for key, message, level in reversed(problems) if level == "error"}
        for key in filter(wrong.get, self._fields):
            field, note, block = self._fields[key]
            if not note.wrong():  # (one line serves two fields: the first says what to do)
                note.refuse(wrong[key])
            set_tone(field, "error")
            if block is not None:
                block.set_open(True, remember=False)
        if wrong:
            self._show_field(next(filter(wrong.get, self._fields)))

    def _show_field(self, key):
        """Bring the field of the setting ``key`` into view, and give it the keys."""
        field, _note, block = self._fields[key]
        if block is not None:
            block.set_open(True, remember=False)
        field.setFocus(Qt.OtherFocusReason)
        self._coming = key
        self._come_timer.start()

    def _bring_into_view(self):
        field, note, _block = self._fields[self._coming]
        self.settings.ensureWidgetVisible(note if note.isVisible() else field)

    def _clear_problem(self, *_):
        for key, (field, note, _block) in self._fields.items():
            if key != "data" and note.wrong():  # (what is wrong with the data is known from reading it)
                note.refuse("")
            if key != "data" and field.property("tone"):
                set_tone(field, None)

    def _setting_changed(self, *_):
        """Another setting: what was wrong with those of before, and how the last run
        ended, is over."""
        self._clear_problem()
        if self._state == IDLE:
            self._outcome_over()
            self._update_state()

    def go(self):
        self._create()

    # ---------------------------- running ---------------------------------

    def _create(self):
        if self._state != IDLE:  # a second click, Enter, ...: one start at a time
            return
        p = self._gather()
        problems = validate_params(p, self._summary)
        self._show_problems(problems)
        if any(level == "error" for _, _, level in problems):
            return
        if not self._can_create()[0]:
            return
        self._save_settings()
        self._run_token += 1
        token = self._run_token
        self._clear_outcome()
        self._submitting = False
        self._show_result(False)
        self._enter(STARTING)
        self._check_output(token, p)

    def _check_output(self, token, p):
        """Look where the output is to go (not on the GUI thread, a network
        filesystem can be slow), and go on from there."""
        self._say_run("Starting", "Looking at the place where the file goes")

        def failed(e):
            if p["remote"]:
                self._start_failed(token, f"{because('The server could not be reached', why_failed(e))}. Try again, or sign in again.")
            else:
                self._start_failed(token, ended(because("The place where the file goes could not be looked at", why_failed(e))))

        task = _Task(lambda: self._remote_check(p) if p["remote"] else self._local_check(p))
        task.result.connect(lambda res: self._after_check(token, p, res))
        task.failed.connect(failed)
        task.start()

    @staticmethod
    def _output_files(p):
        """The files a run writes: the FITS and, if asked, the PNG."""
        files = [p["output"]]
        if p.get("saveplot"):
            files.append(plot_path_for(p["output"], p["remote"]))
        return files

    def _local_check(self, p):
        """On this computer (in a thread, a network filesystem can be slow):
        what keeps the output from being written, and which files are there."""
        files = self._output_files(p)
        problem = check_local_output(*files)
        return {"problem": problem, "exists": [] if problem else [path for path in files if os.path.exists(path)]}

    def _remote_check(self, p):
        """The same on the server (in a thread)."""
        kind, exists = self._remote().check_output(self._conn, p["output"], self._output_files(p))
        return {"problem": output_problem(kind, p["output"], remote=True), "exists": exists}

    def _after_check(self, token, p, res):
        if token != self._run_token or self._state != STARTING or self._closed:
            return
        if res["problem"]:
            if res["problem"] == output_problem("nodir", p["output"], p["remote"]):
                self._offer_folder(token, p, res["problem"])
                return
            self._cancel_start("")
            self._show_problems([("output", res["problem"], "error")])
            return
        exists = res["exists"]
        if exists and not p["overwrite"]:
            path = posixpath if p["remote"] else os.path
            names = " and ".join(path.basename(f) for f in exists)
            several = len(exists) > 1
            where = f"on {server_name(self._conn)}" if p["remote"] else "on this computer"
            replace = ask(
                self, f"Replace {names}?",
                f"{'They are' if several else 'It is'} in {self._told_folder(p)} {where} already. "
                f"What is there now would be lost.",
                "Replace them" if several else "Replace it", "Keep them" if several else "Keep it")
            if token != self._run_token or self._state != STARTING:
                return
            if not replace:
                self._cancel_start("Not started: the file is there already")
                self._show_field("output")  # (where it can be given another name)
                return
            p["overwrite"] = True
        self._begin(p)

    @staticmethod
    def _told_folder(p):
        """The output's folder, as messages say it."""
        return posixpath.dirname(p["output"]) if p["remote"] else told_path(os.path.dirname(p["output"]))

    def _offer_folder(self, token, p, problem):
        """The output's folder is not there: make it, if that was meant."""
        folder = (posixpath if p["remote"] else os.path).dirname(p["output"])
        make = ask(self, "Make the folder?",
                   f"There is no {self._told_folder(p)} on {server_name(self._conn) if p['remote'] else 'this computer'} yet.",
                   "Make it", harmless=True)
        if token != self._run_token or self._state != STARTING:
            return
        if not make:
            self._cancel_start("")
            self._show_problems([("output", problem, "error")])
            return
        self._say_run("Starting", "Making the folder")
        remote, conn = self._remote(), self._conn
        task = _Task(lambda: remote.make_folder(conn, folder) if p["remote"] else os.makedirs(folder, exist_ok=True))
        task.result.connect(lambda _: self._check_output(token, p))
        task.failed.connect(lambda e: self._start_failed(token, ended(because("The folder could not be made", why_failed(e, writing=True)))))
        task.start()

    def _engine_params(self, p):
        params = {
            "outfits": p["output"],
            "binwidth": p["binwidth"],
            "uvmin": p["uvmin"],
            "uvmax": p["uvmax"],
            "autocorr": bool(p.get("autocorr")),
            "startfreq": p["startfreq"],
            "endfreq": p["endfreq"],
            "tstart": p["tstart"] or None,
            "tend": p["tend"] or None,
            "pol": p["pol"],
            "freqres": p["freqres"],
            "chanavg": p["chanavg"],
            "chunkmb": p["chunkmb"],
            "saveplot": p["saveplot"],
            "plotfile": plot_path_for(p["output"], p["remote"]) if p["saveplot"] else None,
            "overwrite": p["overwrite"],
        }
        if len(p["data"]) == 1:
            params["indir"] = p["data"][0]
        else:
            params["ms"] = p["data"]
        mode = p["mode"]
        if mode == "slurm":
            params["ncpu"] = p["ncpu"]
        elif p["remote"]:
            params["ncpu"] = p["ncpu"] or DIRECT_SERVER_CPUS
        else:
            params["ncpu"] = p["ncpu"]  # 0 = the engine's auto
        return params

    def _begin(self, p):
        self._runlog = RunLog()
        self._tracker = ProgressTracker()
        self._started = time.monotonic()
        self._result_path = None
        self._remote_result = None
        self._handle = None  # nothing to stop or poll until the server has answered
        self._reset_run_view()
        self._new_log()
        params = self._engine_params(p)
        self._params = params
        self._p = p
        self._reads = data_read(self._summary, p)[0] if self._summary else 0
        if not p["remote"]:
            cmd = local_command(params)
            self._log("Running on this computer: " + " ".join(shlex.quote(c) for c in cmd))
            self._runner = LocalRunner(cmd)
            self._runner.line.connect(self._local_line)
            self._runner.exited.connect(self._local_exited)
            self._enter(LOCAL)
            self._runner.start()
            return
        remote = self._remote()
        slurm = None
        if p["mode"] == "slurm":
            slurm = remote.SlurmOptions(
                partition=p["partition"] or None, cpus=p["ncpu"],
                mem_gb=self.mem_spin.value() or None, time_limit=p["time_limit"], extra=[],
            )
        self._submitting = True
        self._start_text = "Handing the job to the server" if slurm else "Starting on the server"
        self._tick()
        conn, runtime, source = self._conn, self._runtime, self._engine_source
        token = self._run_token

        def submit():
            handle = remote.submit(
                conn, runtime, source, params, mode=p["mode"], slurm=slurm,
                overwrite=p["overwrite"],
            )
            # saved at once, so that a window closed now still finds the job again
            self._persist_job(handle)
            if token != self._run_token:  # cancelled or closed while submitting
                try:
                    if remote.cancel(conn, handle):
                        self._cancelled_jobs.add(handle.job_id)
                        self._forget_persisted(handle)
                except Exception:
                    pass
            return handle

        task = _Task(submit)
        self._submit_tasks = [t for t in self._submit_tasks if t.isRunning()] + [task]
        task.result.connect(lambda h, t=token: self._submitted(t, h))
        task.failed.connect(lambda e, t=token: self._start_failed(t, self._submit_error(e)))
        task.start()

    @staticmethod
    def _submit_error(e):
        text = plain_error(e)
        told = isinstance(e, FileExistsError) or text.startswith(("the job could not", "whether the job"))  # (it says what went wrong)
        return capital(text) if told else ended(because("The job could not be started", why_failed(e)))

    def _clear_outcome(self):
        """The same, for other data or a new run: nor does the window say any more
        why the last one failed."""
        self._outcome_over()
        self.banner.hide()

    def _show_result(self, there):
        """Whether the page of the run shows what came of it, once it is over."""
        self._shows_result = there
        self.run_facts.say([])
        self.plot_picture.show_image(None)

    def _new_log(self):
        self.log_view.clear()
        self.log_section.set_aside("")
        self._show_log_box()

    def _show_log_box(self):
        """The log is there from the first run on, close under the page."""
        self.log_box.show()
        for page in (self.get_page, self.trouble_page, self.run_page):
            page.set_foot(SPACE_S)

    def _reset_run_view(self):
        self._ended = None
        self._job_state = ""
        self._slurm_reason = ""
        self._offline_since = None
        self._unknown_reason = ""
        self._unknown_since = None
        self._unknown_node = None
        self._gave_up = False
        self._last_progress = time.monotonic()
        self._stopping = False
        self._stop_requested = False
        self._stop_unconfirmed = None
        self._note = None
        self._seed_elapsed = False

    def _start_failed(self, token, text):
        if token != self._run_token or self._closed:
            return
        self._submitting = False
        self._fail_start(text)

    def _fail_start(self, text):
        self._log("Error: " + text)
        self._show_log_box()
        self._failed(text)

    def _cancel_start(self, text):
        """Give up before the run exists (Stop pressed, or the output not to be replaced)."""
        self._run_token += 1  # whatever the check or the submit reports later is dropped
        self._submitting = False
        self._final_status = bool(text)
        self._leave()
        self.stopped(text or self._what_happens())

    def _enter(self, state):
        self._state = state
        stop = {
            LOCAL: "End the run. It leaves no output.", REMOTE: "End the job on the server. It leaves no output.",
            DOWNLOADING: "End the download. The result stays on the server.",
        }.get(state, "Do not start the run")
        if state in (STARTING, LOCAL, REMOTE):
            self._tick_timer.start(1000)
        else:
            self._tick_timer.stop()
        self.start_job("Downloading the result" if state == DOWNLOADING else self.JOB, self._stop_run)
        self.stop_btn.setToolTip(stop)
        self._tick()
        self._update_state()

    def _leave(self):
        self._state = IDLE
        self._poll_timer.stop()
        self._tick_timer.stop()
        self._stopping = False
        self.leave_btn.hide()
        self._update_state()
        self._offer_resume()  # (the others that were left on the server)

    def _say_run(self, figure, text="", tone=None):
        """What the page of the run says: where it is, and what it is at (how far,
        and the time left, are in the foot)."""
        if self._state in (REMOTE, DOWNLOADING) or self._is_server():
            host = server_name(self._conn) if self._conn is not None else "the server"
            self.run_page.heading.setFullText(f"{'From' if self._state == DOWNLOADING else 'On'} {host}")
        else:
            self.run_page.heading.setFullText("On this computer")
        self.run_page.say(figure, text, tone)

    def _log(self, text):
        self.log_view.appendPlainText(text)

    # --- local

    def _take_line(self, line):
        """A line of the engine: into the record of the run, and the log."""
        shown = self._runlog.feed(line)
        if shown is None or (self._stop_requested and "interrupted by SIG" in shown):
            return  # (a run that is stopped says that it was; the window says so too)
        self._log(shown)

    def _local_line(self, line):
        self._take_line(line)
        self._progress_update()

    def _local_exited(self, code, cancelled):
        if self._closed or self._state != LOCAL:
            return
        self._progress_update()
        out = self._params["outfits"]
        self._runner = None
        if code == 0:  # finished, whatever Stop did a moment before
            self._note_local_run()
            self._finish_ok(self._runlog.result or out)
        elif cancelled or self._stop_requested:
            self._end_stopped()
        elif self._runlog.errors:
            self._finish_fail(friendly_job_error(self._runlog.errors[-1]))
        elif code < 0:
            why = f"the run was killed by signal {-code}"
            self._finish_fail(f"{capital(why)}. {failure_hint(why)}".strip())
        else:
            self._finish_fail(f"The run ended with code {code}; the last lines of the log may say why.")

    # --- remote

    def _submitted(self, token, handle):
        if token != self._run_token or self._state != STARTING or self._closed:
            # Cancelled meanwhile. The submit thread stops the job when it saw the
            # cancel in time; if Stop came after that check, stop it here.
            if handle is not None and handle.job_id not in self._cancelled_jobs:
                self._cancel_late_job(handle)
            return
        self._submitting = False
        self._handle = handle
        self._offset = 0
        self._job_state = "PENDING" if handle.mode == "slurm" else "RUNNING"
        self._log(f"{'Queued' if handle.mode == 'slurm' else 'Started'} on {self._where(handle)}")
        self._enter(REMOTE)
        self._poll_timer.start(2000)
        self._poll()

    @staticmethod
    def _where(handle):
        """Where a job is, for who looks for it on the server."""
        slurm = f" (Slurm job {handle.pid_or_slurm_id})" if handle.mode == "slurm" else ""
        return f"{handle.host}{slurm}. Its log: {handle.log_path}"

    def _cancel_late_job(self, handle):
        """A job that started after Stop: cancel it, and say what happened."""
        remote, conn = self._remote(), self._conn
        self._cancelled_jobs.add(handle.job_id)  # one attempt at a time

        def done(ok, why=""):
            if ok:
                self._forget_persisted(handle)
                text = f"Job {handle.job_id} had just started on the server and was stopped."
            else:
                self._cancelled_jobs.discard(handle.job_id)
                text = (f"Job {handle.job_id} started on the server after Stop and could not be "
                        "stopped" + (f" ({why})" if why else "") + "; check it on the server.")
            if not self._closed:
                self._log(text)
                if self._state == IDLE:
                    self.banner.say(text, "info" if ok else "warning")

        task = _Task(lambda: remote.cancel(conn, handle))
        task.result.connect(lambda ok: done(bool(ok)))
        task.failed.connect(lambda e: done(False, why_failed(e)))
        task.start()

    def _poll(self):
        if self._poll_busy or self._handle is None or self._state != REMOTE:
            return
        self._poll_busy = True
        remote, conn, handle, offset = self._remote(), self._conn, self._handle, self._offset

        def work():
            try:
                return remote.poll(conn, handle, offset)
            except Exception:
                try:
                    conn.ensure_connected()
                except Exception:
                    pass
                return remote.poll(conn, handle, offset)

        # (what a connection says that another has taken the place of is dropped)
        task = _Task(work)
        task.result.connect(lambda status: conn is self._conn and self._polled(status, handle))
        task.failed.connect(lambda e: conn is self._conn and self._poll_failed(e))
        task.start()

    def _silent_for(self):
        """Seconds since the server first gave no answer about the job; 0 while it answers."""
        return 0 if self._offline_since is None else time.monotonic() - self._offline_since

    def _poll_failed(self, error):
        """The server gave no answer. The job goes on without it, for hours
        maybe, and its result is wanted: the server is asked on and on."""
        self._poll_busy = False
        if self._closed or self._state != REMOTE:
            return
        if self._offline_since is None:
            self._offline_since = time.monotonic()
        why = why_failed(error)
        self._offline_why = f" ({why})" if why != NO_ANSWER else ""
        if self._silent_for() >= self.GIVE_UP_S and self._poll_timer.interval() != self.SILENT_POLL_MS:
            self._poll_timer.setInterval(self.SILENT_POLL_MS)
            self._log(f"No answer from the server for {duration(self._silent_for())}{self._offline_why}. "
                      f"It is asked again every {self.SILENT_POLL_MS // 1000} s.")
            QApplication.alert(self)  # (it may want a password or a code)
        self._tick()

    def _polled(self, status, handle=None):
        self._poll_busy = False
        if self._closed or self._state != REMOTE or (handle is not None and handle is not self._handle):
            return
        if status.no_answer:
            self._poll_failed(status.reason)
            return
        if self._silent_for() >= self.GIVE_UP_S:
            self._log(f"The server answers again, after {duration(self._silent_for())}.")
        self._offline_since = None
        self._offset = status.offset
        if status.new_lines or (status.total and status.done > self._runlog.done):
            self._last_progress = time.monotonic()
        for line in status.new_lines:
            self._take_line(line)
        if status.total:
            self._runlog.total = max(self._runlog.total, status.total)
            self._runlog.done = max(self._runlog.done, status.done)
        for w in status.warnings or []:
            if w not in self._runlog.warnings:
                self._runlog.warnings.append(w)
                self._log("Warning: " + w)
        state = status.state
        if self._seed_elapsed and status.elapsed_s:
            self._seed_elapsed = False  # a job picked up again keeps its real age
            self._started = time.monotonic() - max(0.0, float(status.elapsed_s))
        self._poll_timer.setInterval(5000 if state == "PENDING" else 2000)
        if state == "UNKNOWN":
            self._unknown_reason = status.reason.strip()
            if self._unknown_since is None:
                self._unknown_since = time.monotonic()
            self._unknown_node = self._node_mismatch(status)
            if self._unknown_node is None:
                self._maybe_give_up()
        else:
            self._unknown_reason = ""
            self._unknown_since = None
            self._unknown_node = None
            self._gave_up = False
            reason = (status.reason or "").strip()
            self._job_state = state
            self._slurm_reason = "" if reason.lower() in ("none", "n/a") else reason
        if state in _TERMINAL:
            self._progress_update()
            self._remote_done(status)
            return
        self._progress_update()

    # a job that cannot be found is looked for this long, and a server without
    # an answer for this long is asked less often
    GIVE_UP_S = 180

    SILENT_POLL_MS = 30000
    # a job on another login node with no log activity this long gets a hint
    STALE_HINT_S = 300

    @staticmethod
    def _node_mismatch(status):
        """(job node, this node) when an UNKNOWN state is only because this
        connection is on another login node than the job; else None."""
        reason = (status.reason or "")
        low = reason.lower()
        text_match = re.search(
            r"runs on (?:login node )?(\S+?)(?:,| but)\s+(?:this one is|this connection is on)\s+(\S+?)(?:[:;,]|\s|$)",
            reason, re.I)
        if not (getattr(status, "other_node", False) or text_match):
            return None
        job = getattr(status, "node", "") or (text_match.group(1) if text_match else "")
        here = text_match.group(2) if text_match else "another node"
        if not job and "runs on" not in low:
            return None
        return (job or "another node", here)

    def _maybe_give_up(self):
        """A job that is gone, or that Slurm has no record of, may not exist
        any more: it is not asked about for ever."""
        waited = time.monotonic() - self._unknown_since
        if self._gave_up or waited < self.GIVE_UP_S:
            return
        self._gave_up = True
        self._poll_timer.stop()
        QApplication.alert(self)  # (it waits for an answer now)
        self._log(f"Checking stopped: the job's state could not be read for {duration(waited)} "
                  f"({self._unknown_reason}).")

    def _keep_checking(self):
        if self._state != REMOTE or self._handle is None:
            return
        self._gave_up = False
        self._unknown_since = time.monotonic()
        self._log("Checking again.")
        self._poll_timer.start(2000)
        self._tick()
        self._poll()

    def _forget_lost_job(self):
        handle = self._handle
        if self._state != REMOTE or handle is None:
            return
        self._forget_persisted(handle)
        self._end_stopped()
        self.banner.say(f"Job {handle.job_id} is not followed any more: its state could not be read "
                        f"({self._unknown_reason}). If it still runs on the server, it is not stopped.", "info")

    def _remote_done(self, status):
        self._poll_timer.stop()
        self._ended = time.monotonic()
        handle = self._handle
        if status.state == "DONE":
            path = status.result_path or self._runlog.result or handle.out_fits
            self._remote_result = path
            if self._stop_requested and self._stop_unconfirmed is not None:
                self._log("The job finished: " + self._unconfirmed_note())
            if self._p["download"]:
                self._download(path)
            else:
                self._forget_persisted(handle)
                self._finish_ok(path, remote=True)
        elif status.state in ("CANCELLED", "FAILED") and self._stop_requested and (
                status.state == "CANCELLED" or self._stop_unconfirmed is None):
            # (Stop was pressed and not refused: the engine reporting a failure is
            # what a kill looks like)
            self._forget_persisted(handle)
            self._end_stopped()
        else:
            self._forget_persisted(handle)
            text = self._why_failed(status)
            if self._stop_requested and self._stop_unconfirmed is not None:
                text += "\n" + self._unconfirmed_note()
            self._finish_fail(text)

    def _why_failed(self, status):
        """Why a job on the server gave no result, and what to do about it."""
        reason = (status.reason or "").strip()
        if status.state == "CANCELLED":
            who = re.search(r"cancelled (by [^;]+)", reason, re.I)
            return "The job was cancelled on the server" + (f" {who.group(1)}." if who else ".")
        log = self._runlog
        hint = failure_hint(reason)
        if hint:  # the scheduler knows better than the engine, which it stopped
            why = re.sub(r"^([A-Z_]+): ([^;]+)(; (exit code \d+|killed by signal [^;]+))*", r"\2 (\1)", reason)
            if "TIMEOUT" in reason.upper() and 0 < log.done < log.total:
                hint = f"It was {100 * log.done / log.total:.0f}% through. {hint}"
        else:
            said = log.errors[-1] if log.errors else reason
            why, hint = friendly_job_error(said), failure_hint(said)
        if not hint:
            return capital(why)
        return f"{capital(why).rstrip('.')}.\n{hint}"

    def _unconfirmed_note(self):
        return ("Stop was pressed, but the server never confirmed it (%s), so this is the job's own "
                "final state." % self._stop_unconfirmed)

    def _download(self, remote_path):
        self._remote_result = remote_path
        self._enter(DOWNLOADING)
        self._show_title("Downloading")
        self._say_run("The spectrum is made", f"It is copied to {told_folder(self._p['download_dir'])}")
        self._fetch = _Fetch(
            self._remote(), self._conn, self._handle, self._p["download_dir"],
            self._p["saveplot"],
        )
        self._fetch.progress.connect(self._download_progress)
        self._fetch.result.connect(lambda paths: self._downloaded(paths, remote_path))
        self._fetch.failed.connect(self._download_failed)
        self._fetch.start()

    def _download_progress(self, done, total):
        if total and self._state == DOWNLOADING and not self._stopping:
            self.foot.job.progress(done, total, progress_text(done, total))

    def _downloaded(self, paths, remote_path):
        self._fetch = None
        if self._closed:
            return
        self._forget_persisted(self._handle)
        self._remote_result = None
        fits = next((p for p in paths if p.lower().endswith((".fits", ".fit", ".fts"))), None)
        for p in paths:
            self._log("Downloaded: " + p)
        self._finish_ok(fits or (paths[0] if paths else remote_path), remote=not fits)

    def _download_failed(self, error):
        self._fetch = None
        if self._closed:
            return
        where = self._remote_result or getattr(self._handle, "out_fits", "")
        if type(error).__name__.lstrip("_") == "Cancelled":
            self._log(f"Download stopped. The result is still on the server: {where}")
            self._finish_ok(where, remote=True)
            return
        text = ended(because(f"The spectrum is on the server ({where}), but could not be copied", why_failed(error)))
        self._log(text)
        self._final_status = True
        self._leave()
        self.fail(text, ("Copy it again", self._retry_download))
        self._run_ended("Failed")

    def _retry_download(self):
        if self._state != IDLE or self._handle is None or not self._remote_result:
            return
        self._final_status = False
        self._show_result(False)
        self._hide_resume()
        self._p["download_dir"] = self._download_dir() or self._p.get("download_dir", "") or default_download_dir()
        self._log("Downloading the result.")
        self._download(self._remote_result)

    def _stop_run(self):
        if self._state == STARTING:
            self._cancel_start("Stopped. A job that was on its way to the server is being stopped there."
                               if self._submitting else "Stopped before the run began")
        elif self._state == LOCAL and self._runner is not None:
            self._begin_local_stop()
        elif self._state == REMOTE and self._handle is not None:
            if self._stopping:
                return  # a stop (or its host-key question) is already under way
            stop = ask(self, "Stop the job on the server?",
                       "It leaves no output, and a new run starts from the beginning.", "Stop the job", "Let it run")
            if self._state != REMOTE:
                return
            if not stop:
                self._still_going()
                return
            self._stopping = True
            self._stop_requested = True
            self._stop_unconfirmed = None
            self._tick()
            self._cancel_job(self._handle, retried=False)
        elif self._state == DOWNLOADING and self._fetch is not None:
            self._begin_download_stop()

    def _still_going(self):
        """The job has not been stopped: it can be asked to again."""
        self.stop_btn.setEnabled(True)
        self.job_says(self.JOB)

    def _begin_local_stop(self):
        self._stopping = True
        self._stop_requested = True
        self._runner.cancel()
        self._tick()

    def _begin_download_stop(self):
        self._fetch.stop = True
        self._stopping = True
        self._say_run("Stopping…")

    def _cancel_job(self, handle, retried):
        remote, conn = self._remote(), self._conn
        self._stop_task = task = _Task(lambda: remote.cancel(conn, handle))
        task.result.connect(lambda ok, h=handle: self._stop_answered(h, ok, ""))
        task.failed.connect(lambda e, h=handle, r=retried: self._stop_failed(h, e, r))
        task.start()

    @staticmethod
    def _unknown_key_in(error):
        """The UnknownHostKey behind ``error`` (a RemoteError chains the cause), or None."""
        from ..remote.ssh_manager import UnknownHostKey  # (not before there is a server: it takes as long as the window)

        seen = 0
        while error is not None and seen < 8:
            if isinstance(error, UnknownHostKey):
                return error
            error = error.__cause__ or error.__context__
            seen += 1
        return None

    def _stop_failed(self, handle, error, retried):
        key = self._unknown_key_in(error) if isinstance(error, BaseException) else None
        if key is None or retried or handle is not self._handle or self._state != REMOTE:
            self._stop_answered(handle, False, self._stop_error_text(error, key, handle))
            return
        node = (getattr(handle, "node", "") or key.hostname)
        if not self._confirm_node_key(node, key):
            self._stop_answered(handle, False, self._declined_text(node))
            return
        if handle is not self._handle or self._state != REMOTE:
            return  # the job ended or the window moved on while the question was open: trust nothing
        from ..remote import ssh_manager

        try:
            ssh_manager.trust_host_key(key.hostname, key.key)  # only after the explicit click
        except Exception as e:
            self._stop_answered(handle, False, f"the key of {node} could not be saved: {why_failed(e, writing=True)}")
            return
        self._log(f"Trusted the host key of {node}; stopping the job there.")
        self._cancel_job(handle, retried=True)

    @staticmethod
    def _declined_text(node):
        return (f"the job runs on login node {node} and its key was not trusted, so it was not "
                f"stopped. It is still tracked: reconnect until this session lands on {node}, or "
                f"connect to {node} directly, then press Stop again")

    def _stop_error_text(self, error, key, handle):
        if key is not None:
            node = getattr(handle, "node", "") or key.hostname
            return (f"the key of {node} ({key.fingerprint}) is still not trusted. It is still tracked: "
                    f"reconnect until this session lands on {node}, or connect to {node} directly, "
                    "then press Stop again")
        return why_failed(error)

    def _node_key_box(self, node, key):
        """The question about an unknown job-node host key, shown like the connection
        dialog shows an unknown server (not yet run)."""
        key_type = key.key.get_name()
        kind = next((k for k in ("ed25519", "ecdsa") if k in key_type), "rsa")
        box = message_box(
            self, QMessageBox.Question, f"Trust the key of {key.hostname}?",
            f"SolarViewer does not know this server yet. Its {key_type} key fingerprint is:\n{key.fingerprint}\n\n"
            "Continue only if this matches the server's fingerprint (on the "
            f"server: ssh-keygen -lf /etc/ssh/ssh_host_{kind}_key.pub).\n\n"
            f"Why you are asked: the job runs on the login node {node} only, and this connection is "
            f"on another one, so the job can only be stopped by connecting to {node} itself. "
            "Nothing is trusted unless you click the first button.",
            buttons=QMessageBox.NoButton,
        )
        yes = box.addButton("Trust this key and stop the job", QMessageBox.AcceptRole)
        stop = box.addButton("Cancel", QMessageBox.RejectRole)
        stop.setObjectName("PlainButton")
        box.setDefaultButton(stop)
        box.setEscapeButton(stop)
        box._trust_button = yes
        return box

    def _confirm_node_key(self, node, key):
        box = self._node_key_box(node, key)
        box.exec_()
        return box.clickedButton() is box._trust_button

    def _stop_answered(self, handle, ok, why):
        if ok or handle is not self._handle or self._state != REMOTE:
            return  # the next poll sees the job end
        self._stopping = False
        self._stop_unconfirmed = why or "no answer"
        self._still_going()
        text = f"{because('Whether the job stopped is not known', why or '')}. Look at it on the server."
        self._log(text)
        self._note = (text, "warning")
        self._tick()

    # --- progress display

    def _progress_update(self):
        log = self._runlog
        if log.total > 0:
            self._tracker.update(log.done, log.total)
        self._tick()

    def _show_progress(self):
        """How far it is, in the foot: in per cent, with the time left."""
        log, job = self._runlog, self.foot.job
        pending = self._state == REMOTE and self._job_state == "PENDING"
        if self._stopping or pending or log.total <= 0 or log.done >= log.total:
            job.progress(0, 0, "")  # what comes now has no percentage
            return
        left = self._tracker.eta() if not self._silent_for() and not self._unknown_reason else None
        said = [f"{100 * log.done / log.total:.0f}%"] + ([in_words(left)] if left else [])  # (0: longer than it seemed)
        job.progress(int(1000 * (self._tracker.fraction() or 0)), 1000, " · ".join(said))

    def _run_status(self):
        """(figure, text, tone) of a run that is going, composed from everything
        known: the one place that says how it is."""
        remote = self._state == REMOTE
        log = self._runlog
        elapsed = time.monotonic() - self._started
        known = not remote or self._job_state
        pending = remote and self._job_state == "PENDING"
        silent = remote and self._offline_since is not None
        # (all below is of the last answer)
        lost = silent or remote and self._unknown_reason and self._unknown_node is None
        goes_on = known and not lost and not self._stopping
        stage = run_stage_text(log)
        lines = []
        if self._stopping:
            figure = "Stopping…"
        elif pending:
            figure = "In the queue"
            lines.append(f"Waiting in the Slurm queue{queue_text(self._slurm_reason)}")
        elif stage:
            figure = stage
        elif log.total > 0:
            figure = f"Averaging the {'autocorrelations' if log.info.get('autocorr') else 'baselines'}"
            if lost:
                lines.append(f"{100 * log.done / log.total:.0f}% done when last seen")
        elif not known:  # (picked up again, and not answered for yet)
            figure = "No answer yet" if silent else "Job not found" if self._gave_up else "Asking the server"
            lines += [] if silent or self._gave_up else ["How the job is doing is known in a moment"]
        else:
            figure = "Starting"
            lines.append("Running on the server, preparing the data" if remote else "Opening the data…")
        if remote and goes_on:
            lines.append(f"You can close this window: the job {'stays in the queue' if pending else 'goes on'}, "
                         "and is offered here the next time.")
        tone = None
        if silent:
            gone = self._silent_for()
            again = f"asked again every {self.SILENT_POLL_MS // 1000} s" if gone >= self.GIVE_UP_S else "still trying"
            lines.append(f"No answer from the server{f' for {duration(gone)}' if gone >= 10 else ''}"
                         f"{self._offline_why}; {again}."
                         + (" The job does not need this connection: it "
                            f"{'stays in the queue' if pending else 'goes on'}." if known and not self._stopping else ""))
            tone = "warning"
        elif remote and self._unknown_reason:
            if self._unknown_node:
                # the job runs on the other login node: it is not affected by what
                # this connection cannot see
                job, here = self._unknown_node
                lines.append(f"The job's state cannot be read: the job runs on login node {job}, this one "
                             f"is {here}. The job itself is not affected. Still checking.")
                idle = time.monotonic() - self._last_progress
                if idle >= self.STALE_HINT_S:
                    lines.append(f"No progress for {int(idle // 60)} min: the log has not changed. "
                                 f"Connect to {job} to see or stop the job.")
            elif self._gave_up:
                lines.append(f"{sentence(self._unknown_reason)} Checking has stopped: the job may be gone. "
                             "It is also offered here the next time.")
            else:
                lines.append(ended(because("The job's state cannot be read", clause(self._unknown_reason)))
                             + " Still checking: the job may have ended or been removed.")
            tone = "warning"
        if self._note:
            lines.append(self._note[0])
            tone = self._note[1] or tone
        self.run_page.note.setText(format_clock(elapsed) if known else "")
        return figure, "\n".join(lines), tone

    def _offer_ways(self):
        """What the page of the run has to press."""
        ways = []
        if self._state == REMOTE:
            ways += [self.run_sign_in_btn] * (self._offline_since is not None and not self._stopping)
            ways += [self.keep_btn, self.forget_job_btn] * self._gave_up
        elif self._state == IDLE:
            ways += [self.see_log_btn] * (self.status_label.property("tone") == "warning" and not self.log_section.is_open())
        self.run_page.offer(*ways)

    def _tick(self):
        if self._state == STARTING and self._submitting:
            self.run_page.note.setText(format_clock(time.monotonic() - self._started))
            self._say_run("Starting", self._start_text)
        self.leave_btn.setVisible(self._state == REMOTE and not self._stopping)  # (closing ends a download)
        if self._state not in (LOCAL, REMOTE):
            return
        self._say_run(*self._run_status())
        self._show_progress()
        self._offer_ways()
        self._show_run_facts()
        log = self._runlog
        warned = len(log.warnings)
        self.log_section.set_aside(counted(warned, "warning") if warned else "")
        if self._gave_up:
            self._show_title("Job not found")
        elif self._silent_for() >= self.GIVE_UP_S:
            self._show_title("No answer")
        elif self._state == REMOTE and self._job_state == "PENDING":
            self._show_title("Queued")
        elif log.total:
            self._show_title(f"{100 * log.done / log.total:.0f}%")
        elif self._state == LOCAL or self._job_state:
            self._show_title("Running")

    def _show_run_facts(self):
        """What is being made, and where: for who comes back to it after an hour."""
        info, handle, facts = self._runlog.info, self._handle, []
        if info.get("ntime") and info.get("nfreq"):
            facts.append(("Makes", f"{info['ntime']:,} time steps × {info['nfreq']:,} channels", ""))
        sets = info.get("ms") or info.get("found")
        if sets:
            facts.append(("From", count_sets(sets) if sets > 1 else "One Measurement Set", ""))
        fits = self._params.get("outfits", "")
        if self._state == REMOTE and handle is not None:
            facts.append(("File", posixpath.basename(fits), fits))
            if handle.mode == "slurm":
                facts.append(("Slurm job", handle.pid_or_slurm_id, ""))
            facts.append(("Its log", handle.log_path, ""))
        else:
            facts.append(("File", os.path.basename(fits), as_typed(fits)))
            if info.get("ncpu"):
                facts.append(("CPUs", str(info["ncpu"]), ""))
        self.run_facts.say(facts)

    # --- ending

    def _finish_ok(self, path, remote=False):
        self._final_status = True
        self._show_result(True)
        self._leave()
        self._result_path = None if remote else path
        plot = plot_path_for(path, remote) if (self._p or {}).get("saveplot") else ""
        if plot and not remote and not os.path.exists(plot):
            plot = ""
        host = getattr(self._conn, "host", "") if remote else ""
        text, tone = done_text(self._runlog, self._took(), path, plot, server=host)
        self._log(text.replace(" The log says why.", ""))
        self._show_what_came(path, plot, host, text.split("\n")[1:], tone if tone == "warning" else None)
        if remote:
            self.finish(f"Dynamic spectrum saved on {host}", next=("Copy it here", self._retry_download))
            self.open_btn.setToolTip(f"Copy it to {told_folder(self._download_dir() or default_download_dir())}")
        else:
            self.finish("Dynamic spectrum saved", path, next=("Open it", self._open_viewer))
            self.open_btn.setToolTip("Look at the spectrum in the dynamic spectrum viewer, clean it and measure in it")
        self._run_ended("Done")

    def _show_what_came(self, path, plot, host, lacks, tone):
        """The page of the run says what came of it, and shows its plot."""
        info, took = self._runlog.info, self._took()
        self.run_page.heading.setFullText(f"Done in {duration(round(took))}" if took and took >= 1 else "Done")
        self.run_page.note.setText("")
        if info.get("ntime") and info.get("nfreq"):
            figure = f"{info['ntime']:,} time steps × {info['nfreq']:,} channels"
        else:
            figure = posixpath.basename(path)
        if self._stop_requested and self._stop_unconfirmed is not None:
            lacks, tone = [*lacks, self._unconfirmed_note()], "warning"
        self.run_page.say(figure, "\n".join(lacks), tone)
        self.run_facts.say([("On the server", path, "")] if host else [])
        self._offer_ways()
        if plot and not host:
            token = self._run_token
            picture = _Task(lambda: QImage(plot))
            picture.result.connect(lambda image: token == self._run_token and self._shows_result and not image.isNull()
                                   and self.plot_picture.show_image(image))
            picture.start()

    def _end_stopped(self):
        """The run was stopped, as the user asked."""
        self._final_status, self._ended_as = True, ""
        self._log("Stopped.")
        self._leave()
        self.stopped()

    def _took(self):
        """How long the run took (s), or None: of a Slurm job the work alone,
        without its wait in the queue; never the download, which may be asked
        for much later."""
        if (self._p or {}).get("mode") == "slurm" or getattr(self._handle, "mode", "") == "slurm":
            return self._runlog.info.get("seconds")
        return (self._ended or time.monotonic()) - self._started if self._started else None

    def _finish_fail(self, text):
        text = capital(text)
        if not self._runlog.errors:  # (else the log has it in the engine's words)
            self._log(text)
        self._failed(text)

    def _failed(self, text):
        """``text`` says what happened and what to do; it stays in sight over the log."""
        self._leave()
        self.fail(text, ("Show the log", self._show_log), stays=True)
        self._run_ended("Failed")

    def _run_ended(self, how):
        """A run takes long enough to do something else meanwhile: the title
        says how it ended, and the window asks to be looked at."""
        self._ended_as = how
        self._show_title()
        QApplication.alert(self)

    def _show_title(self, how=None):
        """The title: how the run is doing, or how it ended, before what the
        window has."""
        if how is None:
            if self._state != IDLE:
                return
            how = self._ended_as
        name = self._data_name()
        self.setWindowTitle(f"{f'{how} · ' if how else ''}{f'{name} — ' if name else ''}{self.TITLE}")

    # ---------------------------- persistence of jobs ---------------------

    def _persisted(self):
        raw = _get("pending_jobs", "[]")
        try:
            data = json.loads(raw)
            return [d for d in data if isinstance(d, str)]
        except (ValueError, TypeError):
            return []

    def _persist_job(self, handle):
        jobs = [t for t in self._persisted() if _job_id_of(t) != handle.job_id]
        jobs.append(handle.to_json())
        _put("pending_jobs", json.dumps(jobs[-20:]))

    def _forget_persisted(self, handle):
        if handle is None:
            return
        keep = []
        for text in self._persisted():
            try:
                if json.loads(text).get("job_id") == handle.job_id:
                    continue
            except (ValueError, AttributeError):
                continue
            keep.append(text)
        _put("pending_jobs", json.dumps(keep))

    def _offer_resume(self):
        """A job of this server started earlier and not yet collected is offered."""
        remote = self._remote() if self._is_server() else None
        if remote is None or self._conn is None:
            return
        host = self._conn.host
        found = []
        for text in self._persisted():
            try:
                h = remote.JobHandle.from_json(text)
            except Exception:
                continue
            if getattr(h, "host", None) == host:
                found.append(h)
        if not found:
            return
        conn = self._conn

        def check():
            try:
                return remote.still_there(conn, found)
            except Exception:  # (it cannot be told now: they may well be)
                return found

        task = _Task(check)
        task.result.connect(lambda alive, c=conn: self._resume_found(alive, c))
        task.start()

    def _hide_resume(self):
        self._resume_handle = None
        self.resume_bar.hide()

    @staticmethod
    def _age_text(handle):
        try:
            age = time.time() - float(handle.submitted_at)
        except (TypeError, ValueError):
            return ""
        if age < 0 or age > 10 * 365 * 86400:
            return ""
        if age < 60:
            return ", started just now"
        if age < 48 * 3600:
            return f", started {rough_duration(age)} ago"
        return f", started {age / 86400:.0f} days ago"

    def _resume_found(self, alive, conn=None):
        conn = conn if conn is not None else self._conn
        host = getattr(self._conn, "host", None)
        # an answer for another server, or for a view we have left, is not shown
        if not alive or not self._is_server() or conn is not self._conn or not host:
            return
        alive = [h for h in alive if getattr(h, "host", None) == host]
        if self._final_status and self._remote_result:  # (the window offers the result of the last run itself)
            alive = [h for h in alive if h.job_id != self._handle.job_id]
        if not alive:
            return

        def when(h):
            try:
                return float(h.submitted_at or 0)
            except (TypeError, ValueError):
                return 0.0

        self._resume_handle = handle = max(alive, key=when)
        name = posixpath.basename(str(handle.out_fits))
        extra = f"; {len(alive) - 1} more after it" if len(alive) > 1 else ""

        def say(stands, verb="Follow it", tip="Follow the job again, and copy its result here once it is there"):
            self.job_card.say(name, f"An earlier job, {stands}{self._age_text(handle)}{extra}")
            self.resume_btn.setText(verb)
            self.resume_btn.setToolTip(tip)

        def answered(status):
            if handle is self._resume_handle and status.state in self.JOB_STANDS:
                share = f", {100 * status.done / status.total:.0f}% done" if status.state == "RUNNING" and status.total else ""
                stands, *verb = self.JOB_STANDS[status.state]
                say(stands + share, *verb)

        say("on this server")
        self._update_state()
        remote = self._remote()
        task = _Task(lambda: remote.poll(conn, handle, 0))
        task.result.connect(answered)
        task.start()

    # how an earlier job stands -> (in words, what its button does, more on that)
    JOB_STANDS = {
        "PENDING": ("waiting in the queue",),
        "RUNNING": ("running",),
        "DONE": ("finished", "Get the result", "Copy its spectrum to this computer, and read its log"),
        "FAILED": ("failed", "See why", "Read what went wrong, and its log"),
        "CANCELLED": ("cancelled", "See its log", "Read what it did before it was cancelled"),
    }

    def _resume(self):
        handle = getattr(self, "_resume_handle", None)
        if handle is None or self._state != IDLE:
            return
        self._hide_resume()
        if getattr(handle, "host", None) != getattr(self._conn, "host", None):
            return
        self._clear_outcome()
        self._clear_problem()
        self._run_token += 1
        self._runlog = RunLog()
        self._tracker = ProgressTracker()
        self._started = time.monotonic()
        self._remote_result = None
        self._handle = handle
        self._offset = 0
        self._reset_run_view()
        self._seed_elapsed = True  # Elapsed starts from the job's age on the server
        self._p = {
            "download": self.download_check.isChecked(),
            "download_dir": self._download_dir() or default_download_dir(),
            "saveplot": bool(getattr(handle, "out_png", None)),
            "remote": True,
        }
        self._params = {"outfits": handle.out_fits}
        self._show_result(False)
        self._new_log()
        self._log(f"Following the job on {self._where(handle)}")
        self._enter(REMOTE)
        self._poll_timer.start(2000)
        self._poll()

    def _forget_job(self):
        handle = getattr(self, "_resume_handle", None)
        self._forget_persisted(handle)
        self._hide_resume()
        self._offer_resume()  # the "+n more" that the bar did not name

    # ---------------------------- viewer / closing ------------------------

    def _open_viewer(self):
        path = self._result_path
        if not path or not os.path.exists(path):
            self.banner.say(f"{told_path(path) or 'The spectrum'} is not there any more", "error")
            return
        path = os.path.abspath(path)
        # SolarViewer shows it in its one viewer window; without SolarViewer, a viewer of its own
        process = None
        if not self._link.send({"open_spectrum": path}):
            try:
                process = subprocess.Popen(
                    viewer_command(self.theme, path), start_new_session=True, env=own_environment(), cwd=working_folder(),
                )
            except Exception:
                not_opened(self, "The dynamic spectrum viewer")
                return
        # A second press would start a second viewer before the first is up
        for button in (self.open_btn, self.last_btn):
            button.setEnabled(False)

        def stop():
            process.terminate()
            self._viewer_started()

        self._viewer_opening = begin_activity("Opening the viewer…", self, blocking=False, stop=stop if process else None)
        self._viewer_timer.start(VIEWER_START_MS)

    def _viewer_started(self):
        self._viewer_timer.stop()
        if self._viewer_opening is not None:
            self._viewer_opening.finish()
            self._viewer_opening = None
        for button in (self.open_btn, self.last_btn):
            button.setEnabled(True)

    def _on_link_message(self, message):
        """The theme follows SolarViewer's, and the window closes with it.
        Not while a run is going: that goes on without SolarViewer."""
        theme = message.get("theme")
        if theme in ("dark", "light") and theme != self.theme:
            self.theme = theme
            theme_manager.set_theme(theme)
            apply_theme()
        if message.get("close") and self._state == IDLE:
            self.close()

    def keyPressEvent(self, event):
        """Enter presses the button in focus; in the Data and Container
        fields it only reads what was typed (the fields see to that); anywhere
        else it creates the spectrum."""
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            focus = self.focusWidget()
            if focus in (self.data_edit, self.container_edit):
                return
            if isinstance(focus, QPushButton):
                focus.click()
                return
        super().keyPressEvent(event)

    def reject(self):
        """Esc, Close and the window's X go one way, which asks where something
        would be lost."""
        if self._closing:
            QDialog.reject(self)
        else:
            self.close()

    def _confirm_close(self):
        """Whether the window may close; what a close has to stop is stopped."""
        if self._state == LOCAL:
            if not ask(self, "Stop and close?", "The run on this computer ends with this window, and leaves no output.",
                       "Stop and close", "Keep it open"):
                return False
            if self._state == LOCAL and self._runner is not None:
                runner = self._runner
                self._begin_local_stop()
                return self._waited_for(runner, "Stopping the run…", 6000)
        elif self._state == STARTING and not self._submitting:
            self._run_token += 1  # (the check of the output is dropped: nothing runs yet)
        elif self._state == DOWNLOADING and self._fetch is not None:
            fetch = self._fetch
            self._begin_download_stop()
            return self._waited_for(fetch, "Stopping the download…", 3000)
        elif self._state == REMOTE and self._stopping:
            return self._stop_settled()
        # a server job is left running; it is in the saved list for next time
        return self._start_settled()

    def _stop_settled(self):
        """Whether the job that Stop was pressed for is stopped: it would run
        on to its end if the program ended before the server had been told."""
        task = None
        while task is not self._stop_task:  # (the answer may be a question about a key, and then another try)
            task = self._stop_task
            if not self._waited_for(task, "Stopping the job on the server…", SUBMIT_WAIT_MS):
                return False
            if task.isRunning():
                return True  # (no answer: the job is offered again next time)
            QCoreApplication.sendPostedEvents()  # (the answer may still be on its way to the window)
        if self._stop_unconfirmed is not None:
            return False  # (the window says why)
        self._forget_persisted(self._handle)
        return True

    def _start_settled(self):
        """Whether the jobs that were on their way to the server are there or
        not: the window is a program of its own, and if it ended before the
        server answered, a job that did start would run on with nobody knowing."""
        tasks = [t for t in self._submit_tasks if t.isRunning()]
        if not tasks:
            return True
        starting = self._state == STARTING  # (else Stop was pressed, and the thread stops the job)
        label = "Waiting for the server to start the job…" if starting else "Stopping the job on the server…"
        if not all(self._waited_for(task, label, SUBMIT_WAIT_MS) for task in tasks):
            return False
        if any(task.isRunning() for task in tasks):
            return ask(self, "Close without an answer?",
                       "The server has not said whether the job started. If it did, it runs on, and this "
                       "window will not know of it the next time.", "Close", "Keep it open")
        QCoreApplication.sendPostedEvents()  # (the thread's answer may still be on its way to the window)
        return self._state == REMOTE or not starting  # (why a start failed is told in the window)

    def _waited_for(self, thread, label, ms):
        """Whether ``thread`` was waited for, the window alive meanwhile. Not
        if Cancel is pressed: the window stays, and says how the stop ends."""
        try:
            run_in_thread(self, label, thread.wait, ms)
        except Cancelled:
            return False
        return True

    def closeEvent(self, event):
        if self._closing:
            event.accept()
            return
        if not self._confirm_close():
            event.ignore()
            return
        self._closed = True
        self._drop_connect_attempt()
        self._scan_token += 1  # late scan answers are dropped
        self._end_local_scan()
        self._poll_timer.stop()
        self._tick_timer.stop()
        self._scan_timer.stop()
        self._scan_clock.stop()
        self._come_timer.stop()
        self._viewer_started()
        self._save_settings()
        self._closing = True
        try:
            super().closeEvent(event)  # (QDialog's calls reject(), which hides)
        finally:
            self._closing = False

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.ActivationChange and hasattr(self, "conn_row"):
            self._show_connection()  # (it may have dropped while the computer slept)

    def showEvent(self, event):
        super().showEvent(event)
        if not event.spontaneous():
            self._begin_with()
        if self._closed:  # shown again after a close: timers and state agree again
            self._closed = False
            self._closing = False
            self._poll_busy = False
            if self._scanning:  # the close dropped the scan's answer
                self._scan_soon()
            if self._state in (LOCAL, REMOTE):
                self._tick_timer.start(1000)
            if self._state == REMOTE:
                self._poll_timer.start(2000)
                self._poll()
            elif self._state == STARTING:
                # the start was cancelled by the close (its token is stale)
                self._cancel_start("Stopped when the window was closed")
            elif self._state == DOWNLOADING and self._fetch is not None and getattr(self._fetch, "stop", False):
                self._fetch = None
                self._end_stopped()
            elif self._state == LOCAL and (self._runner is None or not self._runner.isRunning()):
                self._runner = None  # the close stopped the run
                self._end_stopped()

    def _outcome_over(self):
        """How the last run ended makes way for what comes next (its log stays until
        another run starts)."""
        was, self._final_status, self._ended_as = self._final_status, False, ""
        if was and self._remote_result:  # its result is still on the server
            self._offer_resume()


def main():
    """The command createds."""
    from ..crash_handler import look_after
    from ..ui.app import create_app
    from ..ui.qt_exit import close_on_interrupt
    from ..utils.command_line import command
    from .launch import NAMES

    for key in ["QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH"]:
        if key in os.environ:
            del os.environ[key]

    parser = command("Dynamic spectra from Measurement Sets: make them, on this computer or on a server")
    parser.add_argument("data", nargs="*", help="Measurement Sets on this computer, or a folder of them")
    args = parser.parse_args()

    app = create_app(args.theme)
    dialog = DynamicSpectraDialog(theme=theme_manager.current_theme)
    dialog.show()
    look_after(dialog, NAMES["create_dynamic_spectra"])
    close_on_interrupt(dialog)
    if args.data:  # (once the window shows what it was left with)
        QTimer.singleShot(0, lambda: dialog.take_data([os.path.abspath(typed_path(p)) for p in args.data]))
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
