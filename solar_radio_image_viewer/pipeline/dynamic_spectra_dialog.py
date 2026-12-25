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
from PyQt5.QtCore import QCoreApplication, QEvent, QSettings, QSize, Qt, QThread, QTimer, QUrl, pyqtSignal
from PyQt5.QtGui import QDesktopServices
from PyQt5.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QAbstractSpinBox,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListView,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QTabWidget,
    QTreeView,
    QVBoxLayout,
    QWidget,
)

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
from .viewer_link import ViewerLink
from ..remote.file_cache import server_name
from ..remote.ssh_manager import UnknownHostKey, trust_host_key
from ..ui.activity import Spinner, begin_activity
from ..ui.app import apply_theme
from ..ui.background import Cancelled, run_in_thread
from ..ui.errors import show_error
from ..ui.styles import set_hand_cursor, set_tone, theme_manager
from ..ui.widgets import ElidedLabel, PathEdit, button_bar, dialog_layout, kicker, link_button, segmented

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
LONG_RUN_S = 20  # from this long, a run tells how fast this computer reads
SUBMIT_WAIT_MS = 90000  # how long a close waits for the server to answer about a job just started
# How long "Opening the viewer…" lasts: the viewer gives no sign when it is up,
# and its window takes this long at worst
VIEWER_START_MS = 4000

# the run state of the window (one place decides what may be pressed)
IDLE, STARTING, LOCAL, REMOTE, DOWNLOADING = "idle", "starting", "local", "remote", "downloading"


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
        return "Writing the FITS file…"
    if stage == "plotting":
        return "Drawing the plot…"
    if stage == "done":
        return "Finishing…"
    if log.total > 0:
        return "Finishing the spectrum…" if log.done >= log.total else ""
    if stage == "reading":
        return f"Opening {count_sets(log.info.get('found'))}…"
    if stage in ("inputs", "plan"):
        return "Preparing the data…"
    return ""


def count_sets(n):
    """"the Measurement Set" or "18 Measurement Sets"."""
    return f"{n} Measurement Sets" if n and n != 1 else "the Measurement Set" if n else "the Measurement Sets"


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
                    f"{' and '.join(info['datacol'])} column of {count_sets(info['ms'])}, on {info['ncpu']} "
                    f"CPU{'s' if info['ncpu'] != 1 else ''}.")
        if stage == "writing":
            return "Writing the FITS file."
        if stage == "plotting":
            return "Drawing the plot."
        if stage == "done":
            read, uvcut = info["samples"], info["uvcut"]
            cut = f", and {percent(uvcut / read)} outside the UV range" if uvcut else ""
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


def format_size(nbytes):
    """E.g. 2.9 GB (powers of 1000, as file managers show)."""
    value = float(nbytes or 0)
    for unit in ("B", "kB", "MB", "GB", "TB"):
        if value < 1000 or unit == "TB":
            return f"{value:.0f} {unit}" if unit in ("B", "kB") else f"{value:.1f} {unit}"
        value /= 1000.0


def format_duration(seconds):
    """E.g. 45 s, 3 min 20 s, 1 h 05 min, 5 days."""
    seconds = int(round(max(0.0, seconds)))
    if seconds < 60:
        return f"{seconds} s"
    if seconds < 3600:
        return f"{seconds // 60} min {seconds % 60:02d} s" if seconds % 60 else f"{seconds // 60} min"
    hours, rest = divmod(seconds, 3600)
    if hours >= 48 and hours % 24 == 0 and rest < 60:
        return f"{hours // 24} days"
    return f"{hours} h {rest // 60:02d} min" if rest >= 60 else f"{hours} h"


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


NOT_A_TIME = "is not a time: write it as 13:20 or 2023-03-10T13:20:00 (UTC)"


def parse_time_text(text):
    """MJD seconds for an ISO time ("2023-03-10T10:00:00", a space, a date
    alone or a trailing Z are fine) or a number (MJD seconds; below 1e6 MJD
    days, as the engine reads it); None if blank.
    Raises ValueError with a message for the user."""
    text = (text or "").strip()
    if not text:
        return None
    try:
        value = float(text)
    except ValueError:
        value = None
    if value is not None:
        if not math.isfinite(value) or value < 0:
            raise ValueError(NOT_A_TIME)
        return value * 86400.0 if value < 1e6 else value  # MJD days or seconds, as the engine reads it
    clean = text.rstrip("Zz").replace(" ", "T")
    for fmt in ("%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d"):
        try:
            return (datetime.strptime(clean, fmt) - _MJD_EPOCH).total_seconds()
        except ValueError:
            continue
    raise ValueError(NOT_A_TIME)


def full_time(text, first, last):
    """A time of day alone ("13:20", "13:20:30") with the date it has in data
    that runs from ``first`` to ``last`` (MJD seconds, None if not known);
    any other text as it is."""
    text = (text or "").strip()
    if not re.fullmatch(r"\d{1,2}:\d{2}(:\d{2}(\.\d+)?)?", text) or first is None or last is None:
        return text
    try:
        clock = datetime.strptime(text, "%H:%M:%S.%f" if "." in text else "%H:%M:%S" if text.count(":") == 2 else "%H:%M")
    except ValueError:  # (25:00)
        return text
    seconds = (clock - datetime(1900, 1, 1)).total_seconds()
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
    """What the output will be, e.g. "14,401 times × 244 channels, one per subband"."""
    channels, how = auto_freq_plan(summary, p)
    if not channels:
        return how
    bins = time_bins(summary, p)
    if bins == 0:
        return "none of the data lies in the time range"
    times = f"{bins:,} time{'s' if bins != 1 else ''} × " if bins else ""
    return f"{times}{channels:,} channel{'s' if channels != 1 else ''}, {how}"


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
    """A duration that is only a guess: "under a minute", "about 9 min",
    "about 1 h 20 min", "about 14 h"."""
    minutes = seconds / 60.0
    if minutes < 1:
        return "under a minute"
    step = 1 if minutes < 10 else 5 if minutes < 58 else 10 if minutes < 600 else 60
    hours, rest = divmod(step * round(minutes / step), 60)
    return "about " + " ".join(([f"{hours} h"] if hours else []) + ([f"{rest} min"] if rest else []))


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
        layout = f"One MS with {nchan} channel{'s' if nchan != 1 else ''}"
        if spw > 1:
            layout += f" in {spw} spectral windows"
    else:
        layout = f"{count} Measurement Sets"
        if len(channels) == 1:
            nchan = channels.pop()
            layout += f" of {nchan} channel{'s' if nchan != 1 else ''}"
        bands = len({round((w[0] + w[1]) * 500) for i in items for w in i["windows"]})  # (centres to a kHz)
        if items and bands < count:  # an observation cut in time
            layout += f", {bands} frequency bands" if bands > 1 else ", one frequency band"
    rows = [("Layout", layout)]
    if summary.get("failed"):
        n = len(summary["failed"])
        rows.append(("Skipped", f"{n} of {count + n} cannot be used and {'are' if n > 1 else 'is'} left out: "
                                f"{summary['failed'][0]}" + (" …" if n > 1 else "")))
    same = summary["overlapping"]
    if same:
        rows.append(("Overlap", f"{len(same)} of {count} cover the channels and times of another, and the spectrum "
                                f"mixes them: {same[0]} and {same[1]}" + (" …" if len(same) > 2 else "")))
    if summary["fmin"] is not None and summary["fmax"] is not None:
        rows.append(("Frequency", f"{summary['fmin']:.3f} to {summary['fmax']:.3f} MHz"))
    if summary["tmin"] is not None and summary["tmax"] is not None:
        start, end = mjd_seconds_to_text(summary["tmin"]), mjd_seconds_to_text(summary["tmax"])
        if end[:10] == start[:10]:
            end = end[11:]  # (the same day)
        lasts = summary["tmax"] - summary["tmin"]
        rows.append(("Time", f"{start} to {end} UTC, {format_duration(lasts)}" if lasts else f"{start} UTC, one time"))
    size = format_size(summary["bytes"]) if summary["bytes"] else "?"
    if summary["rows"]:
        size += f", {format_count(summary['rows'])} rows"
    if summary["corr"]:
        size += " of " + ", ".join(summary["corr"])
    rows.append(("Size", size))
    rows.append(("Spectrum", spectrum_text(summary, p or {})))
    step, blank = time_step(summary, p or {})
    if blank:
        rows.append(("Blank", f"{percent(blank)} of the times: the time bin is {p['binwidth']:g} s, and the data is "
                              f"sampled every {step:.4g} s"))
    return rows


def _path_in(text):
    """The path an error message names (the last quoted one, or one after a colon)."""
    quoted = re.findall(r"'(/[^']+|[^']*\.[^']*)'", text)
    if quoted:
        return re.sub(r"\.part[\w.-]*$", "", quoted[-1])
    m = re.search(r":\s*(/\S.*)$", text.strip().splitlines()[-1] if text.strip() else "")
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


def _permission_text(text):
    path = _path_in(text)
    where = f": {path}" if path else "."
    if _is_write_error(text.lower()):
        return f"Permission denied: you are not allowed to write there{where}"
    return f"Permission denied: you are not allowed to read that location{where}"


def friendly_scan_error(text, remote=False):
    """A message for the user from whatever the scan said."""
    text = (text or "").strip() or "Could not read the data."
    low = text.lower()
    if _casacore_missing(low):
        return (
            "python-casacore is not installed for this Python, so Measurement Sets "
            f"cannot be read on this computer. Install it ({install_hint(['casacore'])}), "
            "or switch to Server above to read them there."
        )
    if "permission denied" in low:
        return _permission_text(text)
    if "no ms" in low or "no measurement" in low or "no readable" in low:
        return (
            "No Measurement Sets found there. Pick a folder holding MS "
            "(names ending .ms or .MS, any case) or an MS itself."
        )
    if re.search("path does not exist|path not found|^no such file", low):  # (not a file missing in a table)
        path = _path_in(text)
        return f"That path does not exist{' on the server' if remote else ''}" + (f": {path}" if path else ".")
    return _dedupe_error(text)


def _dedupe_error(text):
    """'Authentication failed: Authentication failed.' -> 'Authentication failed.'"""
    head, sep, tail = text.partition(": ")
    if sep and head.strip().rstrip(".").lower() == tail.strip().rstrip(".").lower():
        return tail.strip()
    return text


# What the engine says for its command line, as the window says it: where the
# setting is that mends it (a test finds each of these in the engine)
_ENGINE_ERRORS = (
    ("the data holds autocorrelations only",
     "The data holds autocorrelations only. Tick Use only autocorrelations on the Visibilities tab."),
    ("no autocorrelations in the data",
     "The data has no autocorrelations. Untick Use only autocorrelations on the Visibilities tab."),
    ("every autocorrelation is flagged", "Every autocorrelation in the data is flagged, so there is nothing to show."),
    ("everything flagged or outside the uv range",
     "No visibility was left: all are flagged, or no baseline lies in the UV range (Visibilities tab)."),
    ("no data in the chosen frequency range / polarisation",
     "The data holds nothing for the product (Visibilities tab) and the frequency range (Spectrum tab) chosen."),
    ("no data in the requested time range", "The data holds nothing in the time range chosen (Spectrum tab)."),
    (r"the dynamic spectrum would be (\d+) x (\d+)",
     r"The spectrum would be too large: \1 times × \2 channels. Make the time bin longer, or average the "
     "channels (Spectrum tab)."),
    ("time bins x frequency columns too large for one worker",
     "The spectrum is too large for the memory. Make the time bin longer, or average the channels (Spectrum tab)."),
    ("a worker process failed|MemoryError",
     "The memory was most likely not enough. Lower the CPUs or the read block (Processing tab)."),
    ("No space left on device|Disk quota exceeded",
     "There is no room left to save the file. Make some, or save it elsewhere (Data tab)."),
    (r"cannot create files in (.+) \((.+)\): \w+$", r"No file can be written in \1 (\2)."),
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
            return m.expand(plain) + (more.group() if more else "")
    low = text.lower()
    if _casacore_missing(low) or "permission denied" in low:
        return friendly_scan_error(text)
    return text


def plain_error(error):
    """What an exception says, without the number of a system error."""
    return re.sub(r"\[Errno -?\d+\] ", "", str(error)).strip() or type(error).__name__


def as_sentence(text):
    """``text`` with a capital, unless it starts with a name (of a file, an error)."""
    return text[:1].upper() + text[1:] if re.match(r"[a-z]+[ ,]", text) else text


_TOO_MUCH_MEMORY = "Raise the Slurm memory, or lower the CPUs or the read block (Processing tab)."
_KILLED = "Most likely it used too much memory: lower the CPUs or the read block (Processing tab)."
_FAILURE_HINTS = (
    ("TIMEOUT", "Set a longer Slurm time limit (Processing tab) and run again."),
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
    lines = [f"Done{f' in {format_duration(took)}' if took and took >= 1 else ''}. "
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
        why = ["no data"] + ["flagged"] * bool(info.get("flagged")) + ["outside the UV range"] * bool(info.get("uvcut"))
        why = " or ".join([", ".join(why[:-1])] + why[-1:] if len(why) > 1 else why)
        lines.append(f"{percent(1 - filled)} of the spectrum is blank: {why}.")
        tone = "warning" if filled < 0.5 else tone
    for warning in log.warnings:  # (those of the inputs that failed are told above)
        if not re.match(r"cannot read |\S+ failed: ", warning) or warning.startswith("plot failed: "):
            lines.append(as_sentence(warning) + ".")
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
        err("data", "Choose the data: a folder of Measurement Sets or an MS.")
    for path in paths:
        if remote and not path.startswith("/"):
            err("data", f"On the server, give the full path starting with / ({path}).")
            break
        if "\0" in path or "\n" in path:
            err("data", "The path has characters that can't be used.")
            break
    output = (p.get("output") or "").strip()
    if not output:
        err("output", "Choose where to save the FITS file.")
    elif "\0" in output or "\n" in output:
        err("output", "The output path has characters that can't be used.")
    elif remote and not output.startswith("/"):
        err("output", "On the server, give the full path starting with /.")
    elif p.get("saveplot") and plot_path_for(output, remote) == output:
        err("output", "The output is a FITS file: end its name in .fits (its plot gets the .png).")
    elif not output.lower().endswith((".fits", ".fit", ".fts")):
        warn("output", "The output name does not end in .fits; the viewer may not list it.")

    if not p.get("binwidth") or p["binwidth"] <= 0:
        err("binwidth", "The time bin width must be above zero.")
    uvmin, uvmax = p.get("uvmin", 0.0), p.get("uvmax", 0.0)
    if p.get("autocorr"):
        pass  # no baselines to cut by their length
    elif uvmin < 0 or uvmax < 0:
        err("uvmin", "The UV range can't be negative.")
    elif uvmax > 0 and uvmax <= uvmin:  # 0 means no limit on that side
        err("uvmax", "The upper UV limit must be above the lower one (or No limit).")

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
            err(field, f"\"{p[key]}\" {e}.")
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
            err("time_limit", "Slurm time limit: use hours:minutes:seconds, e.g. 04:00:00.")
        elif not any(int(g or 0) for g in m.groups()):
            err("time_limit", "The Slurm time limit must be more than zero.")
        if p.get("ncpu", 0) < 1:
            err("ncpu", "Choose how many CPUs to request from Slurm.")
        if not re.match(r"[\w.,-]*$", p.get("partition", ""), re.A):  # (as remote_dynspec.submit takes them)
            err("partition", f"\"{p['partition']}\" is not the name of a Slurm partition.")
        asked, most = time_limit_seconds(p.get("time_limit")), p.get("most_time")
        if asked and most and asked > most:
            warn("time_limit", f"The partition allows {format_duration(most)} at most: the job may never start.")
    if p.get("download") and remote and not (p.get("download_dir") or "").strip():
        err("download_dir", "Choose the folder to download the result to.")
    if summary and all(level != "error" for _, _, level in out):  # (before a wait in the queue, not after it)
        channels, times = auto_freq_plan(summary, p)[0], time_bins(summary, p)
        if not channels or times == 0:
            err("tstart" if channels else "startfreq", f"The spectrum would be empty: {spectrum_text(summary, p)}.")
        elif times and times * channels * BYTES_PER_CELL > MAX_ARRAY_BYTES:
            err("binwidth", f"The spectrum would be too large: {times:,} times × {channels:,} channels. "
                            "Make the time bin longer, or average the channels.")
    return out


_OUTPUT_PROBLEMS = {
    "isdir": "The output is a folder {where}: {output}. Add a file name to it.",
    "nodir": "The output folder does not exist {where}: {folder}",
    "nowrite": "You are not allowed to write to the output folder {where}: {folder}",
    "toolong": "The output file name is too long.",
}


def output_problem(kind, output, remote=False):
    """What keeps ``output`` from being written (a key of _OUTPUT_PROBLEMS,
    anything else for nothing), in words."""
    folder = (posixpath if remote else os.path).dirname(output)
    where = "on the server" if remote else "on this computer"
    return _OUTPUT_PROBLEMS.get(kind, "").format(output=output, folder=folder, where=where)


def check_local_output(output):
    """What keeps the output file from being written on this computer, or "".
    Checked before a long run, not after it."""
    folder = os.path.dirname(output) or "."
    kind = ""
    if len(os.path.basename(output)) > 255:
        kind = "toolong"
    elif os.path.isdir(output):
        kind = "isdir"
    elif not os.path.isdir(folder):
        kind = "nodir"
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
            raise RuntimeError(f"That path does not exist: {path}")
        if not os.access(path, os.R_OK):
            raise RuntimeError(f"Permission denied: {path}")
    args = ["--indir", paths[0]] if len(paths) == 1 else ["--ms"] + list(paths)
    cmd = [python or sys.executable, script or ENGINE_PATH, "--list"] + args
    proc = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace",
        bufsize=1, cwd=_safe_cwd(), env=dict(os.environ, PYTHONUNBUFFERED="1"),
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


def _safe_cwd():
    """A folder to run in that can be written to: this one, which may be gone by now, or the home."""
    try:
        cwd = os.getcwd()
    except OSError:
        cwd = ""
    return cwd if os.access(cwd, os.W_OK) else os.path.expanduser("~")


def viewer_command(theme, path):
    """argv that opens ``path`` in the Dynamic Spectrum Viewer."""
    return [
        sys.executable, "-m", "solar_radio_image_viewer.pipeline.launch",
        "dynamic_spectrum_viewer", theme, path,
    ]


def viewer_env():
    """The environment for the viewer process: as the main window launches
    tools (no Qt plugin paths from other packages), the package importable."""
    env = os.environ.copy()
    for key in ("QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH"):
        env.pop(key, None)
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    parts = [p for p in env.get("PYTHONPATH", "").split(os.pathsep) if p]
    if root not in parts:
        env["PYTHONPATH"] = os.pathsep.join([root] + parts)
    return env


# ----------------------------------------------------------------------------
# Background work
# ----------------------------------------------------------------------------

_ALIVE = set()  # running threads, kept referenced until they end


class _Task(QThread):
    """``fn()`` on a thread; ``result`` carries its value, ``failed`` its error."""

    result = pyqtSignal(object)
    failed = pyqtSignal(object)
    note = pyqtSignal(object)  # for ``fn`` to say how it is going

    def __init__(self, fn):
        super().__init__()
        self._fn = fn
        _ALIVE.add(self)
        self.finished.connect(lambda: _ALIVE.discard(self))

    def run(self):
        try:
            value = self._fn()
        except BaseException as e:  # reported, never lost with the thread
            self.failed.emit(e)
        else:
            self.result.emit(value)


class _ServerScan(QThread):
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
        _ALIVE.add(self)
        self.finished.connect(lambda: _ALIVE.discard(self))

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


class LocalRunner(QThread):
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
        _ALIVE.add(self)
        self.finished.connect(lambda: _ALIVE.discard(self))

    def run(self):
        try:
            proc = subprocess.Popen(
                self.cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                errors="replace", bufsize=1, cwd=_safe_cwd(), start_new_session=(os.name != "nt"),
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


class _Fetch(QThread):
    """Downloads a finished job's result."""

    progress = pyqtSignal(object, object)
    result = pyqtSignal(object)
    failed = pyqtSignal(object)

    def __init__(self, remote, conn, handle, local_dir, include_plot):
        super().__init__()
        self.remote, self.conn, self.handle = remote, conn, handle
        self.local_dir, self.include_plot = local_dir, include_plot
        self.stop = False
        _ALIVE.add(self)
        self.finished.connect(lambda: _ALIVE.discard(self))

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


class _QuietHint(QLabel):
    """A hint in muted text, or in the colour of a tone, word-wrapped, that
    takes no room while it says nothing."""

    def __init__(self):
        super().__init__("")
        self.setObjectName("Hint")
        self.setWordWrap(True)
        self.setVisible(False)

    def setText(self, text, tone=None):
        super().setText(text)
        self.setObjectName("Hint" if tone is None else "")  # (whose colour would outrank the tone's)
        set_tone(self, tone)
        self.setVisible(bool(text))


class _SettingsTabs(QTabWidget):
    """The settings, a page to a tab. The tabs are as tall as the tallest page
    needs at their width, whichever is shown, so that what is under them keeps
    its place from tab to tab; in a window with less room the page scrolls."""

    LEAST_PAGE = 96  # pixels of a page that always show

    def __init__(self):
        super().__init__()
        self.pages = []

    def add_page(self, page, name):
        area = QScrollArea()
        area.setWidget(page)
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        area.setFocusPolicy(Qt.NoFocus)  # (its fields take the focus, not the page)
        self.pages.append(page)
        page.installEventFilter(self)
        self.addTab(area, name)

    def guard_wheel(self, fields):
        """The wheel over one of ``fields`` scrolls the page, and changes the
        field only while it has the focus."""
        for field in fields:
            field.setFocusPolicy(Qt.StrongFocus)  # (not taken by the wheel itself)
            field.installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.LayoutRequest and watched in self.pages:
            self.updateGeometry()  # (what the page holds has changed)
        elif event.type() == QEvent.Wheel and watched not in self.pages and not watched.hasFocus():
            event.ignore()  # it goes on to the page
            return True
        return super().eventFilter(watched, event)

    def show_field(self, field):
        """Bring the tab that ``field`` is on to the front, and the field into view."""
        for i, page in enumerate(self.pages):
            if page.isAncestorOf(field):
                self.setCurrentIndex(i)
                self.widget(i).ensureWidgetVisible(field)

    def _with_page(self, height):
        """The tabs' height round a page of ``height``."""
        areas = [self.widget(i).sizeHint().height() for i in range(self.count())]
        return super().sizeHint().height() - max(areas, default=0) + height

    def sizeHint(self):
        tallest = 0
        for page in self.pages:
            for child in page.findChildren(QWidget):
                child.ensurePolished()  # (its font is the stylesheet's)
            layout = page.layout()
            layout.activate()  # (a page not shown does not see to its changes itself)
            tallest = max(tallest, layout.totalHeightForWidth(self.width()) if layout.hasHeightForWidth()
                          else layout.totalSizeHint().height())
        return QSize(super().sizeHint().width(), self._with_page(tallest))

    def minimumSizeHint(self):
        return QSize(super().minimumSizeHint().width(), self._with_page(self.LEAST_PAGE))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self.updateGeometry()  # (texts wrap differently)


class DynamicSpectraDialog(QDialog):
    """Create a dynamic spectrum from Measurement Sets, here or on a server."""

    TITLE = "Create dynamic spectra"
    HOST_WIDTH = 260  # pixels for the name of a server, on its button
    MIN_SIZE = (840, 480)  # (what Auto stands for still fits the fields of the range)
    NO_DATA = "Choose the data first."  # (why Create waits, before anything is chosen)
    DEFAULT_PARTITION = "Default"  # (the cluster's own, when none is named)
    UV_TIP = ("Only baselines with lengths between these limits (in wavelengths) are "
              "used; 0 is no limit. The default, 130 to 500 λ, is tuned for LOFAR "
              "solar data: short baselines see the whole Sun, so they keep the total "
              "flux. For another array, set a range that fits its baselines or use all.")
    CONTAINER_TIP = ("What reads the data on the server: a Singularity or Apptainer image (.sif) with "
                     "python-casacore, or a Python that has it. Remembered for each server.")

    def __init__(self, parent=None, theme="dark"):
        super().__init__(parent)
        self.theme = theme
        self._remote_mod = None  # remote_dynspec, imported when first needed
        self._remote_error = ""
        self._conn = None
        self._conn_connecting = False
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
        self._tracker = None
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
        self._note = None  # (text, tone) an action wants shown under the progress line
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
        self._summary_rows = []  # [(name label, value label)] of the summary, reused
        self._reads = 0  # bytes the run under way reads, about
        self._params = {}
        self._p = {}
        self._final_status = False
        self._resume_handle = None
        self._connect_try = 0  # bumped by every silent connect and its Cancel
        self._scan_proc = None  # the local scan's process
        self._scan_doing = ""  # what the scan under way is at, for the clock
        self._scan_begun = time.monotonic()
        self._scan_clock = QTimer(self)
        self._scan_clock.timeout.connect(self._scan_tick)
        self._start_text = ""  # what the start under way is at, for the clock
        self._link = ViewerLink("create_dynamic_spectra", self)
        self._link.message.connect(self._on_link_message)
        self._viewer_opening = None  # the Activity of a viewer on its way
        self._viewer_timer = QTimer(self)
        self._viewer_timer.setSingleShot(True)
        self._viewer_timer.timeout.connect(self._viewer_started)
        self._setup_ui()
        self._load_settings()
        self._wire()
        set_hand_cursor(self)
        self._poll_timer = QTimer(self)
        self._poll_timer.timeout.connect(self._poll)
        self._tick_timer = QTimer(self)
        self._tick_timer.timeout.connect(self._tick)
        self._scan_timer = QTimer(self)
        self._scan_timer.setSingleShot(True)
        self._scan_timer.timeout.connect(self._scan_now)
        self.data_edit.setFocus()  # (what a new spectrum begins with)
        QTimer.singleShot(0, self._startup)

    # ---------------------------- building --------------------------------

    def _card(self, title):
        frame = QFrame()
        frame.setObjectName("Card")
        lay = QVBoxLayout(frame)
        lay.setContentsMargins(12, 10, 12, 12)
        lay.setSpacing(8)
        lay.addWidget(kicker(title))
        return frame, lay

    @staticmethod
    def _hint(text):
        label = QLabel(text)
        label.setObjectName("Hint")
        label.setWordWrap(True)
        label.setMinimumWidth(120)  # (it wraps; its own guess at a minimum is too wide)
        return label

    def _setup_ui(self):
        self.setAcceptDrops(True)
        self._show_title()
        self.resize(*self._default_size())
        self.setMinimumSize(*self.MIN_SIZE)
        outer = dialog_layout(self)

        # --- Run on
        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(QLabel("Run on"))
        self.local_btn = QPushButton("This computer")
        self.local_btn.setToolTip("The data is on this computer, or on a disk it can reach, and is read here.")
        self.server_btn = QPushButton("Server")  # (its tooltip: _update_connection_label)
        for b in (self.local_btn, self.server_btn):
            b.setCheckable(True)
        self.local_btn.setChecked(True)
        self.run_group = QButtonGroup(self)
        self.run_group.setExclusive(True)
        self.run_group.addButton(self.local_btn)
        self.run_group.addButton(self.server_btn)
        row.addWidget(segmented([self.local_btn, self.server_btn]))
        self.conn_spinner = Spinner(14)
        row.addWidget(self.conn_spinner)
        self.conn_label = ElidedLabel(role="Hint")
        row.addWidget(self.conn_label, 1)
        self.connect_btn = link_button("Connect…")
        row.addWidget(self.connect_btn)
        outer.addLayout(row)

        self.resume_bar = QFrame()
        self.resume_bar.setObjectName("Card")
        rl = QHBoxLayout(self.resume_bar)
        rl.setContentsMargins(12, 6, 12, 6)
        self.resume_label = QLabel("")
        self.resume_label.setWordWrap(True)
        rl.addWidget(self.resume_label, 1)
        self.resume_btn = QPushButton("Re-attach")
        self.resume_btn.setToolTip("Follow the job again, and fetch its result once it is there.")
        self.forget_btn = QPushButton("Forget")
        self.forget_btn.setToolTip("Do not offer this job again. It is not stopped, and what it made stays on the server.")
        rl.addWidget(self.resume_btn)
        rl.addWidget(self.forget_btn)
        self.resume_bar.setVisible(False)
        outer.addWidget(self.resume_bar)

        # --- Settings, in tabs; the log under them
        self.tabs = _SettingsTabs()
        self._pages = self.tabs.pages  # (what the run state disables, see _update_state)
        self._forms = []  # every label | field grid, so all the labels share one width

        def page(name):
            """A tab: two columns of titled sections. Returns (page, left, right)."""
            widget = QWidget()
            cols = QHBoxLayout(widget)
            cols.setContentsMargins(14, 12, 14, 12)
            cols.setSpacing(28)
            left, right = QVBoxLayout(), QVBoxLayout()
            for col in (left, right):
                col.setSpacing(8)
                cols.addLayout(col, 1)
            self.tabs.add_page(widget, name)
            return widget, left, right

        def form(lay, ranges=False):
            """A label | field grid; ``ranges`` adds "to" and a second
            field (label | from | to | to)."""
            grid = QGridLayout()
            grid.setHorizontalSpacing(10)
            grid.setVerticalSpacing(8)
            grid.setColumnStretch(1, 1)
            if ranges:
                grid.setColumnStretch(3, 1)
            lay.addLayout(grid)
            self._forms.append(grid)
            return grid

        def spin(lo, hi, value, decimals=1, suffix="", special=None, step=None):
            w = QDoubleSpinBox()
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
            w.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)  # (may shrink to fit, as a line edit does)
            return w

        def to_label():
            label = QLabel("to")
            label.setAlignment(Qt.AlignCenter)
            return label

        # ---- Data: what goes in, what comes out
        _, left, right = page("Data")
        left.addWidget(kicker("Measurement Sets"))
        drow = QHBoxLayout()
        self.data_edit = PathEdit()
        self.data_edit.setPlaceholderText("Folder or Measurement Sets")
        self.data_edit.setToolTip("A folder of Measurement Sets, one MS, or several separated by ;\n"
                                  "On this computer, they can be dropped on the window too.")
        self.data_edit.setClearButtonEnabled(True)
        self.data_edit.setAcceptDrops(False)  # (what is dropped on it is for the window)
        drow.addWidget(self.data_edit, 1)
        self.browse_btn = QPushButton("Browse…")
        self.browse_menu = QMenu(self)
        self.act_folder = self.browse_menu.addAction("Folder of Measurement Sets…")
        self.act_files = self.browse_menu.addAction("One or more Measurement Sets…")
        drow.addWidget(self.browse_btn)
        left.addLayout(drow)
        self.scan_label = QLabel("Choose the data to see what it holds.")
        self.scan_label.setObjectName("Hint")
        self.scan_label.setWordWrap(True)
        self.scan_spinner = Spinner(14)
        scan_row = QHBoxLayout()
        scan_row.setSpacing(6)
        scan_row.addWidget(self.scan_spinner, 0, Qt.AlignTop)
        scan_row.addWidget(self.scan_label, 1)
        left.addLayout(scan_row)
        self.summary_grid = QGridLayout()
        self.summary_grid.setHorizontalSpacing(12)
        self.summary_grid.setVerticalSpacing(4)
        self.summary_grid.setColumnStretch(1, 1)
        left.addLayout(self.summary_grid)
        left.addStretch()

        right.addWidget(kicker("Output"))
        orow = QHBoxLayout()
        self.output_edit = PathEdit()
        self.output_edit.setPlaceholderText("FITS file to write")
        orow.addWidget(self.output_edit, 1)
        self.output_browse_btn = QPushButton("Browse…")
        orow.addWidget(self.output_browse_btn)
        right.addLayout(orow)
        self.output_where = _QuietHint()
        right.addWidget(self.output_where)
        self.plot_check = QCheckBox("Also save a plot (PNG)")
        self.plot_check.setChecked(True)
        right.addWidget(self.plot_check)
        self.overwrite_check = QCheckBox("Replace existing files without asking")
        right.addWidget(self.overwrite_check)
        self.download_box = QWidget()
        dl = QVBoxLayout(self.download_box)
        dl.setContentsMargins(0, 0, 0, 0)
        dl.setSpacing(6)
        self.download_check = QCheckBox("Download the result to this computer when done")
        self.download_check.setChecked(True)
        dl.addWidget(self.download_check)
        drow2 = QHBoxLayout()
        self.download_edit = PathEdit()
        self.download_edit.setPlaceholderText("Folder on this computer")
        drow2.addWidget(self.download_edit, 1)
        self.download_browse_btn = QPushButton("Browse…")
        drow2.addWidget(self.download_browse_btn)
        dl.addLayout(drow2)
        right.addWidget(self.download_box)
        right.addStretch()

        # ---- Spectrum: its pixels, and which part of the data
        _, left, right = page("Spectrum")
        left.addWidget(kicker("Resolution"))
        grid = form(left)
        grid.addWidget(QLabel("Time bin"), 0, 0)
        self.binwidth_spin = spin(0.01, 3600.0, 1.0, 2, " s", step=0.5)
        grid.addWidget(self.binwidth_spin, 0, 1)
        self.step_hint = _QuietHint()
        grid.addWidget(self.step_hint, 1, 1)
        grid.addWidget(QLabel("Channels"), 2, 0)
        self.freqres_combo = QComboBox()
        for label, value in (
            ("Auto", "auto"), ("One per subband", "subband"), ("Every channel", "channel"),
        ):
            self.freqres_combo.addItem(label, value)
        grid.addWidget(self.freqres_combo, 2, 1)
        grid.addWidget(QLabel("Average"), 3, 0)
        self.chanavg_spin = QSpinBox()
        self.chanavg_spin.setRange(1, 65536)
        self.chanavg_spin.setSuffix(" channels")  # (what 1 says, and the tooltip: _average_changed)
        grid.addWidget(self.chanavg_spin, 3, 1)
        left.addStretch()

        right.addWidget(kicker("Range (optional)"))
        grid = form(right, ranges=True)
        grid.addWidget(QLabel("Frequency (MHz)"), 0, 0)
        self.startfreq_spin = spin(0, 1e5, 0, 3, special="Auto")
        grid.addWidget(self.startfreq_spin, 0, 1)
        grid.addWidget(to_label(), 0, 2)
        self.endfreq_spin = spin(0, 1e5, 0, 3, special="Auto")
        grid.addWidget(self.endfreq_spin, 0, 3)
        grid.addWidget(QLabel("Time (UTC)"), 1, 0)
        self.tstart_edit = QLineEdit()
        self.tstart_edit.setPlaceholderText("Auto")
        grid.addWidget(self.tstart_edit, 1, 1)
        grid.addWidget(to_label(), 1, 2)
        self.tend_edit = QLineEdit()
        self.tend_edit.setPlaceholderText("Auto")
        grid.addWidget(self.tend_edit, 1, 3)
        grid.addWidget(
            self._hint("One end alone is fine. Times as 13:20 or 2023-03-10T13:20."),
            2, 1, 1, 3,
        )
        right.addStretch()

        # ---- Visibilities: which correlations and baselines go in
        _, left, right = page("Visibilities")
        left.addWidget(kicker("Polarization"))
        grid = form(left)
        grid.addWidget(QLabel("Product"), 0, 0)
        self.pol_combo = QComboBox()  # (its products: _fill_products)
        grid.addWidget(self.pol_combo, 0, 1)
        self.pol_hint = self._hint("")
        grid.addWidget(self.pol_hint, 1, 1)
        left.addStretch()

        right.addWidget(kicker("Baselines"))
        grid = form(right, ranges=True)
        grid.addWidget(QLabel("UV range"), 0, 0)
        self.uvmin_spin = spin(0, 1e6, 130.0, 0, " λ", special="No limit")
        grid.addWidget(self.uvmin_spin, 0, 1)
        grid.addWidget(to_label(), 0, 2)
        self.uvmax_spin = spin(0, 1e6, 500.0, 0, " λ", special="No limit")
        grid.addWidget(self.uvmax_spin, 0, 3)
        self.uv_all_check = QCheckBox("Use all baselines (no UV cut)")
        self.autocorr_check = QCheckBox("Use only autocorrelations")
        uvhint = self._hint("130 to 500 λ suits LOFAR solar data.")
        uvhint.setToolTip(self.UV_TIP)  # (the why, where it is asked for; the fields': _uv_all_toggled)
        grid.addWidget(uvhint, 1, 1, 1, 3)
        grid.addWidget(self.uv_all_check, 2, 1, 1, 3)
        grid.addWidget(self.autocorr_check, 3, 1, 1, 3)
        right.addStretch()

        # ---- Processing: how it runs; on a server also as what
        self.processing_page, left, right = page("Processing")
        left.addWidget(kicker("Run"))
        grid = form(left)
        self.now_btn = QPushButton("Run now")
        self.now_btn.setToolTip("Starts at once, on the server's login node. That is shared with everybody: for small data.")
        self.slurm_btn = QPushButton("Slurm job")
        self.slurm_btn.setToolTip("Joins the queue of the cluster, and starts when it has room: for all but small data.")
        for b in (self.now_btn, self.slurm_btn):
            b.setCheckable(True)
        self.now_btn.setChecked(True)
        self.mode_group = QButtonGroup(self)
        self.mode_group.setExclusive(True)
        self.mode_group.addButton(self.now_btn)
        self.mode_group.addButton(self.slurm_btn)
        self.server_run_box = QWidget()  # (only on a server)
        sr = QGridLayout(self.server_run_box)
        sr.setContentsMargins(0, 0, 0, 0)
        sr.setHorizontalSpacing(10)
        sr.setVerticalSpacing(6)
        sr.setColumnStretch(1, 1)
        self._forms.append(sr)
        sr.addWidget(QLabel("Run as"), 0, 0)
        sr.addWidget(segmented([self.now_btn, self.slurm_btn]), 0, 1, Qt.AlignLeft)
        self.mode_reason = _QuietHint()
        sr.addWidget(self.mode_reason, 1, 1)
        grid.addWidget(self.server_run_box, 0, 0, 1, 2)
        grid.addWidget(QLabel("CPUs"), 1, 0)
        self.ncpu_spin = QSpinBox()  # (its range and what 0 says: _show_run_kind)
        grid.addWidget(self.ncpu_spin, 1, 1)
        grid.addWidget(QLabel("Read block"), 3, 0)
        self.chunk_spin = QSpinBox()
        self.chunk_spin.setRange(8, 65536)
        self.chunk_spin.setSuffix(" MB per CPU")
        self.chunk_spin.setValue(DEFAULT_CHUNK_MB)
        grid.addWidget(self.chunk_spin, 3, 1)
        left.addStretch()

        self.server_adv = QWidget()  # (only on a server)
        sv = QVBoxLayout(self.server_adv)
        sv.setContentsMargins(0, 0, 0, 0)
        sv.setSpacing(8)
        sv.addWidget(kicker("Server"))
        sg = form(sv)
        sg.addWidget(QLabel("Container"), 0, 0)
        self.container_edit = PathEdit()
        self.container_edit.setPlaceholderText("Auto")
        sg.addWidget(self.container_edit, 0, 1)
        self.runtime_label = _QuietHint()
        sg.addWidget(self.runtime_label, 1, 1)
        sg.addWidget(QLabel("Slurm partition"), 2, 0)
        self.partition_combo = QComboBox()
        self.partition_combo.setEditable(True)
        self._reset_partitions()
        sg.addWidget(self.partition_combo, 2, 1)
        sg.addWidget(QLabel("Slurm memory"), 3, 0)
        self.mem_spin = QSpinBox()
        self.mem_spin.setRange(0, 4096)
        self.mem_spin.setSuffix(" GB")
        self.mem_spin.setSpecialValueText("Default")
        sg.addWidget(self.mem_spin, 3, 1)
        sg.addWidget(QLabel("Slurm time limit"), 4, 0)
        self.time_edit = QLineEdit()  # (what an empty one means: _show_limit)
        sg.addWidget(self.time_edit, 4, 1)
        self.limit_hint = _QuietHint()
        sg.addWidget(self.limit_hint, 5, 1)
        right.addWidget(self.server_adv)
        right.addWidget(QWidget())  # (without a server the column stays, so the fields keep the width of the other tabs)
        right.addStretch()

        outer.addWidget(self.tabs)

        self.log_view = QPlainTextEdit()
        self.log_view.setObjectName("Console")
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(5000)
        self.log_view.setMinimumHeight(64)
        self.log_view.setPlaceholderText("The log of the run shows here.")
        outer.addWidget(self.log_view, 1)
        self._outer = outer

        # --- How a run is going and how it ended, over the whole width
        told = QVBoxLayout()
        told.setSpacing(6)
        self.progress_bar = QProgressBar()
        self.progress_bar.setObjectName("ThinProgress")
        self.progress_bar.setRange(0, 1000)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setVisible(False)
        told.addWidget(self.progress_bar)
        self.problem_label = QLabel("")
        self.status_label = QLabel("")
        for label in (self.problem_label, self.status_label):
            label.setWordWrap(True)
            label.setTextInteractionFlags(Qt.TextSelectableByMouse)  # paths can be copied
            label.setVisible(False)
            told.addWidget(label)
        outer.addLayout(told)

        # (given the window, which then knows the main button for its default)
        box, buttons = button_bar(
            primary=("Create dynamic spectrum", self._create),
            secondary=("Close", self.close),
            parent=self,
        )
        self.run_btn = buttons["Create dynamic spectrum"]
        self.close_btn = buttons["Close"]
        # Stop and Open come and go, so they sit beside the bar, not in it
        bottom = QHBoxLayout()
        self.stop_btn = QPushButton("Stop")  # (its text and tooltip: _enter)
        self.stop_btn.clicked.connect(self._stop)
        self.open_btn = QPushButton("Open in dynamic spectrum viewer")
        self.open_btn.setToolTip("Look at the spectrum, clean it and measure in it.")
        self.open_btn.clicked.connect(self._open_viewer)
        self.folder_btn = QPushButton("Show folder")
        self.folder_btn.setToolTip("Open the folder the files were saved in.")
        self.folder_btn.clicked.connect(self._show_folder)
        self.retry_btn = QPushButton()  # (its text: _offer_download)
        self.retry_btn.setToolTip("Copy the result to this computer, into the folder set on the Data tab.")
        self.retry_btn.clicked.connect(self._retry_download)
        # offered when the server stops answering about the job for good
        self.forget_job_btn = QPushButton("Forget job")
        self.forget_job_btn.setToolTip("Stop following this job. If it still runs, it goes on.")
        self.forget_job_btn.clicked.connect(self._forget_lost_job)
        self.keep_btn = QPushButton("Keep checking")
        self.keep_btn.setToolTip("Ask the server about the job again, for some minutes more.")
        self.keep_btn.clicked.connect(self._keep_checking)
        self.stop_btn.setVisible(False)
        self.open_btn.setVisible(False)
        self.folder_btn.setVisible(False)
        self.retry_btn.setVisible(False)
        self.forget_job_btn.setVisible(False)
        self.keep_btn.setVisible(False)
        bottom.addWidget(self.stop_btn)
        bottom.addWidget(self.forget_job_btn)
        bottom.addWidget(self.keep_btn)
        bottom.addWidget(self.open_btn)
        bottom.addWidget(self.folder_btn)
        bottom.addWidget(self.retry_btn)
        bottom.addStretch(1)
        self.log_toggle = link_button("Hide log")
        self.log_toggle.setToolTip("What a run reports: the data it reads, its warnings and its errors.")
        bottom.addWidget(self.log_toggle)
        bottom.addWidget(box)
        outer.addLayout(bottom)

        self._fields = {
            "data": self.data_edit, "output": self.output_edit,
            "binwidth": self.binwidth_spin, "uvmin": self.uvmin_spin,
            "uvmax": self.uvmax_spin, "startfreq": self.startfreq_spin,
            "endfreq": self.endfreq_spin, "tstart": self.tstart_edit,
            "tend": self.tend_edit, "chanavg": self.chanavg_spin,
            "chunkmb": self.chunk_spin, "time_limit": self.time_edit, "partition": self.partition_combo,
            "ncpu": self.ncpu_spin, "download_dir": self.download_edit,
        }
        order = [  # as drawn: each page down its left column, then its right one
            self.local_btn, self.server_btn, self.connect_btn, self.resume_btn, self.forget_btn,
            self.tabs.tabBar(),
            self.data_edit, self.browse_btn,
            self.output_edit, self.output_browse_btn, self.plot_check, self.overwrite_check,
            self.download_check, self.download_edit, self.download_browse_btn,
            self.binwidth_spin, self.freqres_combo, self.chanavg_spin,
            self.startfreq_spin, self.endfreq_spin, self.tstart_edit, self.tend_edit,
            self.pol_combo,
            self.uvmin_spin, self.uvmax_spin, self.uv_all_check, self.autocorr_check,
            self.now_btn, self.slurm_btn, self.ncpu_spin, self.chunk_spin,
            self.container_edit, self.partition_combo, self.mem_spin, self.time_edit,
            self.log_view, self.stop_btn, self.forget_job_btn, self.keep_btn, self.open_btn,
            self.folder_btn, self.retry_btn, self.log_toggle, self.close_btn, self.run_btn,
        ]
        for a, b in zip(order, order[1:]):
            self.setTabOrder(a, b)
        for button in self.findChildren(QPushButton):
            if button is not self.run_btn:
                button.setAutoDefault(False)  # Enter in a field is for the main button

        # The form's labels, as on every kicker form
        for label in self.tabs.findChildren(QLabel):
            if not label.objectName():
                label.setObjectName("Hint")
                set_tone(label, None)  # (sized by the rows, so polished already)

        # fields may shrink with the window (a spin box or combo box keeps its widest text by default)
        for field in self.tabs.findChildren(QAbstractSpinBox):
            field.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        for field in self.tabs.findChildren(QComboBox):
            field.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            field.setMinimumContentsLength(8)
        self.tabs.guard_wheel(self.tabs.findChildren(QAbstractSpinBox) + self.tabs.findChildren(QComboBox))

        # all the forms' labels share one width, so the fields start at one place on every tab
        labels = [
            g.itemAt(i).widget() for g in self._forms for i in range(g.count())
            if isinstance(g.itemAt(i).widget(), QLabel) and g.getItemPosition(i)[1] == 0
        ]
        for label in labels:
            label.ensurePolished()
        label_w = max(label.sizeHint().width() for label in labels)
        for g in self._forms:
            g.setColumnMinimumWidth(0, label_w)

        tips = {
            self.binwidth_spin: "The time between two samples of the spectrum; the data in between is averaged. "
                                "Longer bins make a smaller file with less noise.",
            self.pol_combo: "Stokes I, or one correlation of the data, as amplitudes. "
                            "Where one hand is flagged, Stokes I is the other alone.",
            self.freqres_combo: f"The frequency channels of the spectrum. Auto makes one per subband from {MANY_SUBBANDS} subbands "
                                f"on, else keeps the data's own (averaged, if there are more than {MAX_COLUMNS}).",
            self.chunk_spin: "How much data each CPU reads at a time. It takes about three times as much memory: "
                             "lower it if memory is short.",
            self.autocorr_check: "Make the spectrum from the autocorrelations alone: the total power each antenna "
                                 "measures by itself. No baseline is used, so there is no UV range to set.",
            self.container_edit: self.CONTAINER_TIP,
            self.output_edit: "The dynamic spectrum, a FITS file. A name alone is saved in the folder of the data.",
            self.plot_check: "An image of the spectrum, beside the FITS file and with its name.",
            self.overwrite_check: "Skips the question when the output is there already. "
                                  "Off again the next time the window opens.",
            self.download_check: "Copies the FITS file and its plot once the job has ended; they stay on the server too. "
                                 "Without it they are only there.",
            self.close_btn: "The settings are kept for the next time (Esc).",
        }
        for w, t in tips.items():
            w.setToolTip(t)
        self._slurm_tips = {  # (while they count: _show_run_kind)
            self.partition_combo: "The queue the job goes to, with the longest time it allows. "
                                  "A name that is not in the list can be typed.",
            self.mem_spin: "Memory for the whole job; Default asks for none, and gets what the cluster gives. "
                           "A run needs about three read blocks for each CPU.",
            self.time_edit: "Slurm ends the job after this long, finished or not. Auto is three times the "
                            "estimate, and 1 hour at least; to set it, type hours:minutes:seconds.",
        }

    def _wire(self):
        self.local_btn.clicked.connect(lambda: self._set_run_on("local"))
        self.server_btn.clicked.connect(lambda: self._set_run_on("server"))
        self.connect_btn.clicked.connect(self._connect_clicked)
        self.browse_btn.clicked.connect(self._browse_data)
        self.act_folder.triggered.connect(self._browse_folder)
        self.act_files.triggered.connect(self._browse_files)
        self.data_edit.textChanged.connect(self._data_changed)
        self.data_edit.returnPressed.connect(self._scan_soon)
        self.output_edit.textEdited.connect(lambda t: setattr(self, "_output_touched", bool(t.strip())))
        self.output_edit.editingFinished.connect(self._complete_output)
        self.download_edit.editingFinished.connect(self._complete_download)
        self.time_edit.textChanged.connect(self._show_limit)
        self.partition_combo.currentTextChanged.connect(self._show_limit)
        self.uv_all_check.toggled.connect(self._uv_all_toggled)
        self.autocorr_check.toggled.connect(self._uv_all_toggled)
        self.output_edit.textChanged.connect(self._update_output_hint)
        self.output_browse_btn.clicked.connect(self._browse_output)
        self.download_browse_btn.clicked.connect(self._browse_download)
        self.download_check.toggled.connect(self._download_toggled)
        for changed in (
            self.freqres_combo.currentIndexChanged, self.chanavg_spin.valueChanged,
            self.binwidth_spin.valueChanged, self.startfreq_spin.valueChanged,
            self.endfreq_spin.valueChanged, self.tstart_edit.textChanged, self.tend_edit.textChanged,
        ):
            changed.connect(self._plan_changed)
        self.ncpu_spin.valueChanged.connect(self._cpus_changed)
        self.pol_combo.currentIndexChanged.connect(self._product_chosen)
        self.log_toggle.clicked.connect(self._toggle_log)
        self.now_btn.clicked.connect(lambda: self._mode_chosen("direct"))
        self.slurm_btn.clicked.connect(lambda: self._mode_chosen("slurm"))
        self.container_edit.editingFinished.connect(self._container_changed)
        self.resume_btn.clicked.connect(self._resume)
        self.forget_btn.clicked.connect(self._forget_job)
        # A problem told is over as soon as any setting is changed (typing in a
        # spin box or the partition's field is typing in the line edit inside it)
        for page in self._pages:
            for w in page.findChildren(QLineEdit):
                w.textChanged.connect(self._clear_problem)
            for w in page.findChildren(QComboBox):
                w.currentIndexChanged.connect(self._clear_problem)
            for w in page.findChildren(QAbstractButton):
                if w.isCheckable():
                    w.toggled.connect(self._clear_problem)

    # ---------------------------- settings --------------------------------

    def _default_size(self):
        """The first size of the window: wide enough for the settings column
        without a scrollbar, and inside the screen."""
        width, height = 1000, 600
        screen = QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            width, height = min(width, avail.width() - 40), min(height, avail.height() - 60)
        return max(width, self.MIN_SIZE[0]), max(height, self.MIN_SIZE[1])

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
        self.uv_all_check.setChecked(bool(_get("uv_all", False, bool)))
        self.autocorr_check.setChecked(bool(_get("autocorr", False, bool)))
        self._uv_all_toggled()
        self._product = str(_get("pol", "I"))
        # Until data is read: the products of the kind of data used last
        self._fill_products(next((p for p in (CIRCULAR, STOKES) if self._product in p), LINEAR))
        i = self.freqres_combo.findData(_get("freqres", "auto"))
        self.freqres_combo.setCurrentIndex(max(0, i))
        self.chanavg_spin.setValue(num("chanavg", 1, int, 1, 65536))
        # (one number stood for both kinds of run on a server, where the Auto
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
        self._download_toggled(self.download_check.isChecked())
        self.mem_spin.setValue(num("slurm_mem", 0, int, 0, 4096))
        limit = str(_get("slurm_limit", ""))
        self.time_edit.setText(limit if _TIME_LIMIT.match(limit) else "")
        self._pref_run_on = _get("run_on", "local")
        self._pref_partition = str(_get("slurm_partition", ""))  # chosen once its server has listed it
        self._plan_changed()  # (what the resolution chosen leaves to set)

    def _save_settings(self):
        _put("binwidth", self.binwidth_spin.value())
        _put("uvmin", self.uvmin_spin.value())
        _put("uvmax", self.uvmax_spin.value())
        _put("uv_all", self.uv_all_check.isChecked())
        _put("autocorr", self.autocorr_check.isChecked())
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

    def _uv_all_toggled(self, on=None):
        """The UV limits are there to set unless every baseline is used, or
        none is (the autocorrelations alone)."""
        auto, every = self.autocorr_check.isChecked(), self.uv_all_check.isChecked()
        none = "An antenna with itself has no baseline, so there is no length to choose by."
        self.uv_all_check.setEnabled(not auto)
        self.uv_all_check.setToolTip(none if auto else "Every baseline counts, however short or long.")
        for w in (self.uvmin_spin, self.uvmax_spin):
            w.setEnabled(not auto and not every)
            w.setToolTip(none if auto else "Not used: every baseline counts." if every else self.UV_TIP)

    def _download_toggled(self, on):
        """The folder for the copies is there to set when copies are made."""
        for w, tip in ((self.download_edit, "The folder for the copies. A file that is there already is kept: "
                                            "the new one gets a number."),
                       (self.download_browse_btn, "Pick the folder on this computer.")):
            w.setEnabled(on)
            w.setToolTip(tip if on else "Nothing is downloaded, so there is no folder to choose.")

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
            said.append(f"Stokes I is the mean of {hands[0]} and {hands[1]}.")
        elif hands:
            said.append(f"Stokes I is {hands[0]} alone in this data.")
        self.pol_hint.setText(" ".join(said))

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
        text = f"Could not load the server module: {self._remote_error}"
        if "paramiko" in self._remote_error.lower():
            text += "\n\nRunning on a server needs the paramiko package (pip install paramiko)."
        return text

    def _set_run_on(self, kind, startup_params=None):
        if self._state != IDLE:
            self._sync_run_on_buttons()
            return
        if kind == self._last_view and (kind == "local" or self._conn is not None):
            return  # (what was entered and found there stays)
        if kind == "local":
            self._drop_connect_attempt()  # or its answer would bring the Server view back
        if kind == "server":
            if self._remote() is None:
                QMessageBox.warning(self, "Server not available", self._server_unavailable_text())
                kind = "local"
            elif self._conn is None:
                self._switch_view("server")
                if startup_params is not None:
                    self._connect_silently(startup_params)
                else:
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
        self._scanning = False
        server = kind == "server"
        (self.server_btn if server else self.local_btn).setChecked(True)
        self.server_run_box.setVisible(server)
        self.download_box.setVisible(server)
        self.server_adv.setVisible(server)
        self.browse_btn.setMenu(None if server else self.browse_menu)
        self.browse_btn.setToolTip("Pick a folder or a Measurement Set on the server." if server
                                   else "Pick a folder of Measurement Sets, or some of them.")
        self.output_browse_btn.setToolTip("Pick the folder on the server; the file keeps its name." if server
                                          else "Pick the folder and the name.")
        self.data_edit.blockSignals(True)
        self.data_edit.setText(str(_get("last_data_server" if server else "last_data_local", "")))
        self.data_edit.blockSignals(False)
        self._summary = None
        self._scan_error = ""
        self._output_touched = False
        self._outdir_redirected = False
        self._clear_recommendation()
        self._fill_summary(None)
        self._end_local_scan()
        if not self.data_edit.text():
            self._set_scan_text("Choose the data to see what it holds.")
        elif server and self._conn is None:
            self._set_scan_text("")  # read once connected
        else:
            self._scan_begun = time.monotonic()
            self._scan_wait("Reading the data…")
        self._show_run_kind()
        self._update_output_hint()
        self._update_state()

    def _update_connection_label(self):
        """The server connected to, and what the link at the end of the row does."""
        server, connected = self._is_server(), self._connected()
        connecting = server and self._conn_connecting
        silent = self._state == REMOTE and self._offline_since is not None  # (each look at the job calls it again)
        host = server_name(self._conn) if self._conn is not None else ""
        shown = self.server_btn.fontMetrics().elidedText(host, Qt.ElideMiddle, self.HOST_WIDTH)
        self.server_btn.setText(f"Server ({shown})" if host else "Server")
        self.server_btn.setToolTip(
            f"The data is on {host or 'a server, reached over SSH,'} and is read there. Only the result comes here.")
        self.conn_spinner.setVisible(connecting)
        self.conn_label.setFullText(
            "Connecting…" if connecting else "" if not server else "No answer" if silent
            else f"Connected as {self._conn.username}" if connected else "Connection lost" if host else "Not connected")
        text, tip = (
            ("Cancel", "Stop trying to connect.") if connecting
            else ("Connect…" if server else "Connect to a server…",
                  "Sign in to a server over SSH, to read the data that is there.") if not host
            else ("Change…", "Sign in to another server.") if connected and not silent
            else ("Sign in again…", "A lost connection is made again by itself when it is needed. If that fails, "
                                     "the server may want a password or a code."))
        self.connect_btn.setText(text)
        self.connect_btn.setToolTip(tip)
        self.connect_btn.setVisible(server or not host)  # (else the Server button leads there)
        self.connect_btn.setEnabled(self._state == IDLE or silent)

    def _connect_silently(self, params):
        """Reuse the main window's server (keys or agent; no password asked)."""
        self._conn_connecting = True
        self._connect_try += 1
        token = self._connect_try
        self._update_connection_label()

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

    def _connect_clicked(self):
        if self._conn_connecting:
            self._drop_connect_attempt()
            if self._is_server():
                self._set_scan_text("Cancelled. Use Connect… to sign in.")
                self._update_state()
                return
        self._connect_dialog()  # in the view of this computer the button says just this

    def _silent_failed(self, error):
        self._conn_connecting = False
        self._scan_timer.stop()  # (nothing to scan yet, and it would cover this)
        self._set_scan_text(
            f"Could not reuse the main window's server connection ({plain_error(error)}). "
            "Use Connect… to sign in.", "warning",
        )
        self._update_state()

    def _connect_dialog(self):
        if self._remote() is None:
            QMessageBox.warning(self, "Server not available", self._server_unavailable_text())
            return
        try:
            from ..remote import ConnectionDialog
        except ImportError as e:
            QMessageBox.warning(self, "Server not available", str(e))
            return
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
        elif self._conn is None and self._is_server():
            self._switch_view("local")
            self._scan_soon()

    def _signed_in_again(self, conn):
        """Go on following the job over a new connection to its server."""
        there, here = server_name(self._conn), server_name(conn)
        if here != there:
            QMessageBox.warning(self, "Another server", f"The job is on {there}, not on {here}: "
                                                        "sign in to that one to follow it.")
            _Task(conn.disconnect).start()
            return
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
        self._offer_resume()
        self._scan_soon()

    # ---------------------------- data and scan ---------------------------

    def _data_changed(self, _text=None):
        """The text of the Data field changed: whatever a scan of the old text
        reports is dropped (the token), and a new scan follows a pause."""
        self._scan_token += 1
        self._end_local_scan()
        self._summary = None
        self._scan_error = ""
        self._clear_recommendation()
        if self._mode() == "direct":
            self._mode_touched = False  # (Run now was chosen for the data of before, this may be too much)
        self._default_output = ""
        if not self._output_touched:
            self._show_output("")
        self._fill_summary(None)
        have = bool(self.data_edit.text().strip())
        self._scanning = have
        if have:
            self._scan_begun = time.monotonic()
            self._scan_wait("Reading the data…")
        else:
            self._set_scan_text("Choose the data to see what it holds.")
        self._clear_outcome()
        self._scan_timer.start(1000 if self._is_server() else 600)
        self._update_state()

    def _scan_soon(self):
        self._scan_timer.start(50)

    def _clear_recommendation(self):
        self._recommendation = None
        self.mode_reason.setText("")

    def _set_scan_text(self, text, tone=None):
        """Say how a scan ended, or what to do next: nothing is under way."""
        self._scan_doing = ""
        self._scan_clock.stop()
        self.scan_spinner.setVisible(False)
        self._show_scan_text(text, tone)

    def _show_scan_text(self, text, tone=None):
        self.scan_label.setText(text)
        self.scan_label.setObjectName("Hint" if tone is None else "")
        set_tone(self.scan_label, tone)
        self.scan_label.setVisible(bool(text))

    def _scan_wait(self, text):
        """Say what the scan is at: it turns, and counts the time, until
        _set_scan_text() says how it went."""
        self._scan_doing = text
        self.scan_spinner.setVisible(True)
        if not self._scan_clock.isActive():
            self._scan_clock.start(1000)
        self._scan_tick()

    def _scan_tick(self):
        waited = time.monotonic() - self._scan_begun
        clock = f" ({format_duration(waited)})" if waited >= SCAN_CLOCK_AFTER_S else ""
        self._show_scan_text(self._scan_doing + clock)

    def _scan_progress(self, token, done, total):
        if token == self._scan_token and total > 1:
            self._scan_wait(f"Reading the data… {done} of {total} Measurement Sets")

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
            self._set_scan_text("Choose the data to see what it holds.")
            self._update_state()
            return
        self._scanning = True
        self._scan_error = ""
        self._scan_again = self._scan_place() in self._scan_busy
        if self._scan_again:
            # one scan at a time in a place (each is a process, on the server a
            # container start on a shared node); this one follows when it is over
            self._end_local_scan()
            self._scan_wait("The server is still reading the data given before…" if self._is_server()
                            else "Reading the data…")
            self._update_state()
            return
        self._scan_begun = time.monotonic()
        self._update_state()
        if not self._is_server():
            self._scan_wait("Reading the data…")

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
            self._set_scan_text("Connect to a server to read data there.", "warning")
            self._update_state()
            return
        bad = [p for p in paths if not p.startswith("/")]
        if bad:
            self._scanning = False
            self._scan_error = "On the server, give the full path starting with /."
            self._set_scan_text(self._scan_error, "error")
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
        self._scan_wait(
            "Looking for the software on the server…" if self._runtime is None
            else "Reading the data on the server…"
        )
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
            self._scan_wait(f"Trying {posixpath.basename(path)} on the server ({number} of {total})…")
        elif name == "runtime":
            self._runtime = value
            self._show_runtime(value)
            self._scan_wait("Reading the data on the server…")
        elif name == "runtime_error" and not isinstance(value, self._remote().RuntimeUnavailable):
            self._scan_failed(token, value)
        elif name == "runtime_error":
            self._scanning = False
            self._runtime = None
            tried = getattr(value, "details", "") or str(value)
            fixes = "".join(f"{fix}.\n" for fix in getattr(value, "fixes", None) or [])
            self._scan_error = ("No software that can read Measurement Sets was found on the server.\n"
                                f"{fixes}The field for its path is on the Processing tab (Container).\n\nTried:\n{tried}")
            self._set_scan_text(self._scan_error, "error")
            self.runtime_label.setText("None that works was found: give the path of one here.", "warning")
            self._update_state()
        elif name == "summary":
            self._scan_done(token, value)
        elif name == "summary_error":
            self._scan_failed(token, value)
        elif name == "home":
            self._server_home = value if value != "/" else ""  # ("/" is what is said when it is not known)
        elif name == "outdir" and not value and self._server_home:
            self._fill_default_output(writable=False)
        elif name == "partitions":
            self._partitions_asked = True
            self._partitions = value
            self._fill_partitions(value)

    def _show_runtime(self, runtime):
        """What the server reads the data with, in the Container field: its
        placeholder, or under it when it is not what was asked for."""
        used = runtime.container if runtime.kind == "container" else runtime.python
        other = bool(self.container_edit.text().strip()) and not runtime.asked
        self.container_edit.setPlaceholderText(f"Auto ({posixpath.basename(used)})")
        self.container_edit.setToolTip(f"{self.CONTAINER_TIP}\nIn use: {used}")
        self.runtime_label.setText(f"This one does not work there; {used} is used instead." if other else "", "warning")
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
        self._set_scan_text("", None)
        self._fill_products(self._summary["corr"] or LINEAR)
        self._fill_default_output()
        self._plan_changed()
        self._update_state()

    def _scan_failed(self, token, error):
        if token != self._scan_token:
            return
        self._scanning = False
        self._summary = None
        self._scan_error = as_sentence(friendly_scan_error(plain_error(error), remote=self._is_server()))
        if self._is_server() and not self._connected():
            self._scan_error = self._scan_error.rstrip(".") + ".\nEnter in the field above tries again, or sign in again."
        self._set_scan_text(self._scan_error, "error")
        self._clear_recommendation()
        self._default_output = ""
        if not self._output_touched:
            self._show_output("")
        self._fill_summary(None)
        self._update_state()

    def _show_range(self, summary):
        """What Auto stands for at each end of the range, once the data is
        known: the ends of the data, which are on another tab."""
        lo, hi, first, last = (summary[k] if summary else None for k in ("fmin", "fmax", "tmin", "tmax"))
        for w, value, what, end in ((self.startfreq_spin, lo, "Lowest", "begins"), (self.endfreq_spin, hi, "Highest", "ends")):
            known = value is not None  # (four digits fit the field at the window's smallest)
            auto = f"Auto ({value:.{2 if value < 100 else 1 if value < 1000 else 0}f})" if known else "Auto"
            if w.specialValueText() != auto:
                w.setSpecialValueText(auto)
            w.setToolTip(f"{what} frequency to include. Auto is where the data {end}" + (f", {value:.3f} MHz." if known else "."))
        for w, value, what, end in ((self.tstart_edit, first, "First", "begins"), (self.tend_edit, last, "Last", "ends")):
            text = "" if value is None else mjd_seconds_to_text(value)
            w.setPlaceholderText(f"Auto ({text[11:]})" if text else "Auto")
            w.setToolTip(f"{what} time to include, in UTC. Auto is where the data {end}" + (f", {text}" if text else "")
                         + ". A time without a date is of the day of the data; MJD seconds can be given too.")

    def _fill_summary(self, summary):
        """The rows under the Data field: what the data is, what a run with
        the settings as they are makes of it, and how long that takes."""
        self._show_range(summary)
        rows, step, blank = [], 0, 0
        if summary:
            p = self._gather()
            rows = describe_summary(summary, p)
            step, blank = time_step(summary, p)
            run_time = self._run_time_text(summary, p)
            if run_time:
                rows.append(("Run time", run_time))
        while len(self._summary_rows) < len(rows):
            name = QLabel()
            name.setObjectName("Hint")
            name.setAlignment(Qt.AlignTop | Qt.AlignLeft)
            value = QLabel()
            value.setWordWrap(True)
            value.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self.summary_grid.addWidget(name, len(self._summary_rows), 0)
            self.summary_grid.addWidget(value, len(self._summary_rows), 1)
            self._summary_rows.append((name, value))
        for r, (name, value) in enumerate(self._summary_rows):
            label, text = rows[r] if r < len(rows) else ("", "")
            name.setText(label)
            value.setText(text)
            set_tone(value, "warning" if label in ("Skipped", "Overlap", "Blank") else None)
            value.setToolTip(self._row_tip(label, summary))
            name.setVisible(bool(label))
            value.setVisible(bool(label))
        if blank:
            self.step_hint.setText(f"The data is sampled every {step:.4g} s: a shorter bin leaves blanks.", "warning")
        else:
            self.step_hint.setText(f"The data is sampled every {step:.4g} s." if step else "")

    @staticmethod
    def _row_tip(label, summary):
        if label == "Skipped":
            return "\n".join(summary["failed"][:20]) + ("\n…" if len(summary["failed"]) > 20 else "")
        if label == "Overlap":
            names = summary["overlapping"]
            return ("A beam on another source or a copy in the same folder, most likely. To leave it out, give only "
                    "the Measurement Sets you want, separated by ;\n\n" + "\n".join(names[:20]) + ("\n…" if len(names) > 20 else ""))
        return {
            "Spectrum": "What the output will hold with the settings of the Spectrum tab.",
            "Blank": "Make the time bin longer, on the Spectrum tab.",
            "Run time": "A guess from the size of the data: it can take half as long, or twice.",
        }.get(label, "")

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
        self.chanavg_spin.setSpecialValueText("None" if channels == "channel" else "Auto")
        self.chanavg_spin.setToolTip({
            "auto": "How many neighbouring channels are averaged into one. Auto averages only "
                    f"when there would be more than {MAX_COLUMNS}.",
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
            allows = f"up to {format_duration(most)}" if most else "no time limit"
            if default:
                self.partition_combo.setItemText(0, f"{self.DEFAULT_PARTITION} ({name}, {allows})")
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
        said = []
        if self.output_edit.text().strip():
            if self._is_server():
                said.append(f"Saved on the server ({getattr(self._conn, 'host', '')}).")
            if self._outdir_redirected and not self._output_touched:
                said.append("The data folder is read-only, so the file goes to your home folder.")
        self.output_where.setText(" ".join(said))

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
            "local": f"Auto (all {local_cpu_count()})", "direct": f"Auto (up to {DIRECT_SERVER_CPUS})", "slurm": "",
        }[kind])
        spin.setSuffix(" requested" if kind == "slurm" else "")
        spin.setValue(self._cpus[kind])
        spin.blockSignals(False)
        spin.setToolTip({
            "local": "Processes working at once. Auto uses all the CPUs of this computer; "
                     "fewer leave some for other work.",
            "direct": f"Processes working at once, {DIRECT_SERVER_CPUS} at most: the login node is there for everybody.",
            "slurm": "CPUs asked from Slurm; the job uses all of them. More than 8, or than there "
                     "are Measurement Sets, hardly make it faster.",
        }[kind])
        for w, tip in self._slurm_tips.items():
            w.setEnabled(kind == "slurm")
            w.setToolTip(tip if kind == "slurm" else "Only a Slurm job uses this.")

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
            takes = rough_duration(est)
            self.mode_reason.setText(
                f"{'A Slurm job' if mode == 'slurm' else 'Running now'} is recommended: {why}. "
                f"{takes[0].upper()}{takes[1:]} on {cpus} CPU{'s' if cpus > 1 else ''}"
                f"{', once it starts' if self._mode() == 'slurm' else ''}."
            )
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
        self.time_edit.setPlaceholderText(f"Auto ({auto})")
        typed, most = time_limit_seconds(self.time_edit.text()), self._most_time()
        said = ""
        if typed is not None and most and typed > most:
            said = f"The partition allows {format_duration(most)} at most: the job may never start."
        elif typed is not None and self._recommendation and typed < time_limit_seconds(auto):
            said = f"Less than Auto, which the estimate asks for ({auto})."
        self.limit_hint.setText(said, "warning")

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

    def _toggle_log(self):
        self._show_log(not self.log_view.isVisible())

    def _show_log(self, show=True):
        """The log under the tabs; hidden, the tabs take its room."""
        self.log_view.setVisible(show)
        self.log_toggle.setText("Hide log" if show else "Show log")
        self._outer.setStretchFactor(self.tabs, 0 if show else 1)

    # ---------------------------- browsing --------------------------------

    def _browse_data(self):
        if self._is_server():
            self._browse_remote_folder()
        else:
            self.browse_menu.exec_(self.browse_btn.mapToGlobal(self.browse_btn.rect().bottomLeft()))

    def _start_dir(self):
        paths = self._paths()
        for p in paths:
            d = p if os.path.isdir(p) else os.path.dirname(p)
            if os.path.isdir(d):
                return d
        return str(_get("last_browse", os.path.expanduser("~")))

    def _browse_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Select the folder of Measurement Sets", self._start_dir())
        if d:
            _put("last_browse", d)
            self.data_edit.setText(d)

    def _browse_files(self):
        """One or more MS (they are folders: the dialog is told to pick several)."""
        dialog = QFileDialog(self, "Select Measurement Sets", self._start_dir())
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
        self.data_edit.setText("; ".join(paths))
        self.tabs.show_field(self.data_edit)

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
        autocorr = self.autocorr_check.isChecked()
        all_uv = self.uv_all_check.isChecked() or autocorr  # (no baseline, no length to cut by)
        freqres = self.freqres_combo.currentData()
        first, last = (self._summary["tmin"], self._summary["tmax"]) if self._summary else (None, None)
        return {
            "remote": server,
            "data": self._paths(),
            "output": self._output_path(),
            "binwidth": self.binwidth_spin.value(),
            "uvmin": 0.0 if all_uv else self.uvmin_spin.value(),  # 0 = no limit
            "uvmax": 0.0 if all_uv else self.uvmax_spin.value(),
            "autocorr": autocorr,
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
            return False, "One run at a time: this waits for the one under way."
        if self._is_server() and self._conn_connecting:
            return False, "Connecting to the server…"
        if self._is_server() and self._conn is None:
            return False, "Connect to a server first."
        if not self._paths():
            return False, self.NO_DATA
        if self._scanning:
            return False, "Reading the data…"
        if self._summary is None:
            return False, "The data could not be read (see the Data tab)."
        if self._is_server() and self._runtime is None:
            return False, "No software for reading the data was found on the server."
        return True, ""

    def _update_state(self):
        """The one place that decides what can be pressed, from the run state."""
        self._update_connection_label()  # (a connection can drop at any time)
        ok, reason = self._can_create()
        # (what is the matter with the data is told under its field already)
        footer = reason if self._is_server() and self._conn is None else ""
        self.run_btn.setEnabled(ok)
        self.run_btn.setToolTip(reason or "Make it with the settings as they are (Enter).")
        busy = self._state != IDLE
        for page in self._pages:  # (the tabs can still be looked through)
            page.setEnabled(not busy)
        self.data_edit.setClearButtonEnabled(not busy)  # (its cross does not grey)
        self.local_btn.setEnabled(not busy)
        self.server_btn.setEnabled(not busy)
        self.resume_bar.setVisible(not busy and self._resume_handle is not None)
        if not busy and not self._final_status:
            self._set_status(footer)

    def _show_problems(self, problems):
        errors = [p for p in problems if p[2] == "error"]
        shown = errors or problems
        if not shown:
            self._clear_problem()
            return
        self.problem_label.setText("\n".join(p[1] for p in shown))
        set_tone(self.problem_label, "error" if errors else "warning")
        self.problem_label.setVisible(True)
        if errors:
            self._final_status = False  # (how the last run ended would read as part of it)
            self._show_title()
            self.progress_bar.setVisible(False)
            self._set_status("")
            widget = self._fields.get(errors[0][0])
            if widget is not None:
                self.tabs.show_field(widget)
                widget.setFocus()

    def _clear_problem(self, *_):
        self.problem_label.setVisible(False)

    # ---------------------------- running ---------------------------------

    def _create(self):
        if self._state != IDLE:  # a second click, Enter, ...: one start at a time
            return
        p = self._gather()
        problems = validate_params(p, self._summary)
        self._show_problems(problems)
        if any(level == "error" for _, _, level in problems):
            return
        ok, reason = self._can_create()
        if not ok:
            self._set_status(reason)
            return
        self._save_settings()
        self._run_token += 1
        token = self._run_token
        self._clear_outcome()
        self._submitting = False
        self._enter(STARTING)
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setVisible(True)
        self._check_output(token, p)

    def _check_output(self, token, p):
        """Look where the output is to go (not on the GUI thread, a network
        filesystem can be slow), and go on from there."""
        self._set_status("Checking the output location…")

        def failed(e):
            why = plain_error(e).rstrip(".")
            self._start_failed(token, f"Could not reach the server: {why}.\nTry again, or sign in again." if p["remote"]
                               else f"Could not check the output location: {why}.")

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
        problem = check_local_output(p["output"])
        return {"problem": problem, "exists": [] if problem else [
            path for path in self._output_files(p) if os.path.exists(path)]}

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
            names = "\n".join(path.basename(f) for f in exists)
            where = "on the server" if p["remote"] else "on this computer"
            them = "them" if len(exists) > 1 else "it"
            self.progress_bar.setVisible(False)  # the question waits for the user, not for work
            self._set_status("The output already exists.")
            reply = QMessageBox.question(
                self, "Replace the output?",
                f"Already in {path.dirname(p['output'])} {where}:\n\n{names}\n\nReplace {them}?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            )
            if token != self._run_token or self._state != STARTING:
                return
            if reply != QMessageBox.Yes:
                self._cancel_start("Not started: the output already exists.")
                self.tabs.show_field(self.output_edit)  # (where it can be given another name)
                self.output_edit.setFocus()
                return
            p["overwrite"] = True
        self._begin(p)

    def _offer_folder(self, token, p, problem):
        """The output's folder is not there: make it, if that was meant."""
        folder = (posixpath if p["remote"] else os.path).dirname(p["output"])
        self.progress_bar.setVisible(False)  # the question waits for the user, not for work
        self._set_status("The output folder does not exist.")
        reply = QMessageBox.question(
            self, "Make the folder?",
            f"This folder does not exist {'on the server' if p['remote'] else 'on this computer'}:\n\n{folder}\n\nMake it?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if token != self._run_token or self._state != STARTING:
            return
        if reply != QMessageBox.Yes:
            self._cancel_start("")
            self._show_problems([("output", problem, "error")])
            return
        self.progress_bar.setVisible(True)
        self._set_status("Making the folder…")
        remote, conn = self._remote(), self._conn
        task = _Task(lambda: remote.make_folder(conn, folder) if p["remote"] else os.makedirs(folder, exist_ok=True))
        task.result.connect(lambda _: self._check_output(token, p))
        task.failed.connect(lambda e: self._start_failed(token, f"The folder could not be made: {plain_error(e)}"))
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
        self._clear_outcome()
        self._reset_run_view()
        self.log_view.clear()
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setVisible(True)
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
            self._set_status("Starting…")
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
        self._start_text = "Submitting to the server…" if slurm else "Starting on the server…"
        self._set_status(self._start_text)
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
        told = isinstance(e, FileExistsError) or text.startswith("could not ")  # (what went wrong, on its own)
        return as_sentence(text) if told else f"Could not start the job: {text}"

    def _clear_outcome(self):
        """How the last run ended makes way for other data or a new run (its
        log stays until that starts)."""
        self._final_status = False
        self._show_title()
        self.progress_bar.setVisible(False)
        self.open_btn.setVisible(False)
        self.folder_btn.setVisible(False)
        if self.retry_btn.isVisibleTo(self):  # its result is still on the server
            self.retry_btn.setVisible(False)
            self._offer_resume()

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
        self._show_lost_buttons(False)

    def _start_failed(self, token, text):
        if token != self._run_token or self._closed:
            return
        self._submitting = False
        self._fail_start(text)

    def _fail_start(self, text):
        self._final_status = True
        self._leave()
        self.progress_bar.setVisible(False)
        self._set_status(text, "error")
        self._log("Error: " + text)
        self._show_log(True)
        self._run_ended("Failed")

    def _cancel_start(self, text):
        """Give up before the run exists (Stop pressed, or the output not to be replaced)."""
        self._run_token += 1  # whatever the check or the submit reports later is dropped
        self._submitting = False
        self._final_status = True
        self._leave()
        self.progress_bar.setVisible(False)
        self._set_status(text)
        self._show_title()

    def _enter(self, state):
        self._state = state
        self.stop_btn.setVisible(state != IDLE)
        self.stop_btn.setText("Cancel" if state == STARTING else "Stop")
        self.stop_btn.setToolTip({
            LOCAL: "End the run. It leaves no output.", REMOTE: "End the job on the server. It leaves no output.",
            DOWNLOADING: "End the download. The result stays on the server.",
        }.get(state, "Do not start the run."))
        self.stop_btn.setEnabled(True)
        self._show_lost_buttons(False)
        self.close_btn.setText("Close")
        if state in (STARTING, LOCAL, REMOTE):
            self._tick_timer.start(1000)
        else:
            self._tick_timer.stop()
        self._update_state()

    def _leave(self):
        self._state = IDLE
        self._poll_timer.stop()
        self._tick_timer.stop()
        self._stopping = False
        self.stop_btn.setVisible(False)
        self._show_lost_buttons(False)
        self._update_state()
        self._offer_resume()  # (the others that were left on the server)

    def _log(self, text):
        self.log_view.appendPlainText(text)

    def _set_status(self, text, tone=None):
        self.status_label.setText(text)
        self.status_label.setVisible(bool(text))
        set_tone(self.status_label, tone)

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
            self._finish_fail("Stopped.", cancelled=True)
        elif self._runlog.errors:
            self._finish_fail(friendly_job_error(self._runlog.errors[-1]))
        elif code < 0:
            why = f"the run was killed by signal {-code}"
            self._finish_fail(f"{as_sentence(why)}. {failure_hint(why)}".strip())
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
        self._tick()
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
                    self._set_status(text, None if ok else "warning")

        task = _Task(lambda: remote.cancel(conn, handle))
        task.result.connect(lambda ok: done(bool(ok)))
        task.failed.connect(lambda e: done(False, plain_error(e)))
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
        self._offline_why = plain_error(error)
        if self._silent_for() >= self.GIVE_UP_S and self._poll_timer.interval() != self.SILENT_POLL_MS:
            self._poll_timer.setInterval(self.SILENT_POLL_MS)
            self._log(f"No answer from the server for {format_duration(self._silent_for())} ({self._offline_why}). "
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
            self._log(f"The server answers again, after {format_duration(self._silent_for())}.")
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
            self._show_lost_buttons(False)
            reason = (status.reason or "").strip()
            self._job_state = state
            self._slurm_reason = "" if reason.lower() in ("none", "n/a") else reason
        if state == "PENDING":
            self.progress_bar.setRange(0, 0)
        elif state == "RUNNING":
            self._progress_update()
        elif state in _TERMINAL:
            self._progress_update()
            self._remote_done(status)
            return
        self._tick()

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
        self._show_lost_buttons(True)
        QApplication.alert(self)  # (it waits for an answer now)
        self._log(f"Checking stopped: the job's state could not be read for {format_duration(waited)} "
                  f"({self._unknown_reason}).")

    def _show_lost_buttons(self, on):
        self.forget_job_btn.setVisible(bool(on))
        self.keep_btn.setVisible(bool(on))

    def _keep_checking(self):
        if self._state != REMOTE or self._handle is None:
            return
        self._gave_up = False
        self._unknown_since = time.monotonic()
        self._show_lost_buttons(False)
        self._log("Checking again.")
        self._poll_timer.start(2000)
        self._tick()
        self._poll()

    def _forget_lost_job(self):
        handle = self._handle
        if self._state != REMOTE or handle is None:
            return
        self._forget_persisted(handle)
        self._finish_fail(
            f"Stopped tracking job {handle.job_id}: its state could not be read ({self._unknown_reason}). "
            "If it still runs on the server, it is not stopped.", cancelled=True)

    def _remote_done(self, status):
        self._poll_timer.stop()
        self._ended = time.monotonic()
        handle = self._handle
        if status.state == "DONE":
            path = status.result_path or self._runlog.result or handle.out_fits
            self._remote_result = path
            late_stop = self._stop_requested and self._stop_unconfirmed is not None
            if late_stop:
                self._log("The job finished: " + self._unconfirmed_note())
            if self._p["download"]:
                self._download(path)
            else:
                self._forget_persisted(handle)
                self._finish_ok(path, remote=True)
                if late_stop:
                    self._set_status(self.status_label.text() + "\n" + self._unconfirmed_note(),
                                     self.status_label.property("tone"))
        elif status.state == "CANCELLED" and self._stop_requested:
            self._forget_persisted(handle)
            self._finish_fail("Stopped.", cancelled=True)
        elif status.state == "FAILED" and self._stop_requested and self._stop_unconfirmed is None:
            # Stop was pressed and not refused: the engine reporting a failure is
            # what a kill looks like
            self._forget_persisted(handle)
            self._finish_fail("Stopped.", cancelled=True)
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
            why = re.sub(r"^([A-Z_]+): ([^;]+)", r"\2 (\1)", reason)
            if "TIMEOUT" in reason.upper() and 0 < log.done < log.total:
                hint = f"It was {100 * log.done / log.total:.0f}% through. {hint}"
        else:
            said = log.errors[-1] if log.errors else reason
            why, hint = friendly_job_error(said), failure_hint(said)
        if not hint:
            return as_sentence(why)
        return f"{as_sentence(why).rstrip('.')}.\n{hint}"

    def _unconfirmed_note(self):
        return ("Stop was pressed, but the server never confirmed it (%s), so this is the job's own "
                "final state." % self._stop_unconfirmed)

    def _download(self, remote_path):
        self._remote_result = remote_path
        self._enter(DOWNLOADING)
        self._show_title("Downloading")
        self._set_status("Downloading the result…")
        self.progress_bar.setVisible(True)
        self.progress_bar.setRange(0, 0)  # the first bytes can be a while: the connection may be busy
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
            if self.progress_bar.maximum() == 0:
                self.progress_bar.setRange(0, 1000)
            self.progress_bar.setValue(int(1000 * done / total))
            self._set_status(f"Downloading: {format_size(done)} of {format_size(total)}")

    def _downloaded(self, paths, remote_path):
        self._fetch = None
        if self._closed:
            return
        self._forget_persisted(self._handle)
        fits = next((p for p in paths if p.lower().endswith((".fits", ".fit", ".fts"))), None)
        for p in paths:
            self._log("Downloaded: " + p)
        self._finish_ok(fits or (paths[0] if paths else remote_path), remote=not fits)

    def _download_failed(self, error):
        self._fetch = None
        if self._closed:
            return
        cancelled = type(error).__name__.lstrip("_") == "Cancelled"
        where = self._remote_result or getattr(self._handle, "out_fits", "")
        self._finish_fail(
            f"Download stopped. The result is still on the server: {where}" if cancelled
            else f"The result is on the server ({where}), but the download failed: {plain_error(error).rstrip('.')}.\n"
                 "Retry download tries again, into the folder set on the Data tab.",
            cancelled=cancelled,
        )
        self._offer_download("Download" if cancelled else "Retry download")

    def _offer_download(self, text):
        """The result is on the server only: the button that fetches it."""
        self.retry_btn.setText(text)
        self.retry_btn.setVisible(bool(self._handle is not None and self._remote_result))

    def _retry_download(self):
        if self._state != IDLE or self._handle is None or not self._remote_result:
            return
        self.retry_btn.setVisible(False)
        self._final_status = False
        self._p["download_dir"] = self._download_dir() or self._p.get("download_dir", "")
        self._log("Downloading the result.")
        self._download(self._remote_result)

    def _stop(self):
        if self._state == STARTING:
            note = ("Cancelled. A job that was already being submitted is being stopped on the server."
                    if self._submitting else "Cancelled before the job started.")
            self._cancel_start(note)
        elif self._state == LOCAL and self._runner is not None:
            self._begin_local_stop()
        elif self._state == REMOTE and self._handle is not None:
            if self._stopping:
                return  # a stop (or its host-key question) is already under way
            reply = QMessageBox.question(
                self, "Stop the job",
                "Stop the job on the server? It leaves no output, and a new run starts from the beginning.",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            )
            if reply != QMessageBox.Yes or self._state != REMOTE:
                return
            self.stop_btn.setEnabled(False)
            self._stopping = True
            self._stop_requested = True
            self._stop_unconfirmed = None
            self.progress_bar.setRange(0, 0)
            self._tick()
            self._cancel_job(self._handle, retried=False)
        elif self._state == DOWNLOADING and self._fetch is not None:
            self._begin_download_stop()

    def _begin_local_stop(self):
        self._stopping = True
        self._stop_requested = True
        self.stop_btn.setEnabled(False)
        self.progress_bar.setRange(0, 0)  # a percentage standing still would mislead
        self._runner.cancel()
        self._tick()

    def _begin_download_stop(self):
        self._fetch.stop = True
        self._stopping = True
        self.stop_btn.setEnabled(False)
        self.progress_bar.setRange(0, 0)
        self._set_status("Stopping the download…")

    def _cancel_job(self, handle, retried):
        remote, conn = self._remote(), self._conn
        self._stop_task = task = _Task(lambda: remote.cancel(conn, handle))
        task.result.connect(lambda ok, h=handle: self._stop_answered(h, ok, ""))
        task.failed.connect(lambda e, h=handle, r=retried: self._stop_failed(h, e, r))
        task.start()

    @staticmethod
    def _unknown_key_in(error):
        """The UnknownHostKey behind ``error`` (a RemoteError chains the cause), or None."""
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
            self._stop_answered(handle, False, self._stop_error_text(error, key, retried, handle))
            return
        node = (getattr(handle, "node", "") or key.hostname)
        if not self._confirm_node_key(node, key):
            self._stop_answered(handle, False, self._declined_text(node))
            return
        if handle is not self._handle or self._state != REMOTE:
            return  # the job ended or the window moved on while the question was open: trust nothing
        try:
            trust_host_key(key.hostname, key.key)  # only after the explicit click
        except Exception as e:
            self._stop_answered(handle, False, f"the key of {node} could not be saved: {plain_error(e)}")
            return
        self._log(f"Trusted the host key of {node}; stopping the job there.")
        self._cancel_job(handle, retried=True)

    @staticmethod
    def _declined_text(node):
        return (f"the job runs on login node {node} and its key was not trusted, so it was not "
                f"stopped. It is still tracked: reconnect until this session lands on {node}, or "
                f"connect to {node} directly, then press Stop again")

    def _stop_error_text(self, error, key, retried, handle):
        if key is not None:
            node = getattr(handle, "node", "") or key.hostname
            return (f"the key of {node} ({key.fingerprint}) is still not trusted. It is still tracked: "
                    f"reconnect until this session lands on {node}, or connect to {node} directly, "
                    "then press Stop again")
        return plain_error(error)

    def _node_key_box(self, node, key):
        """The question about an unknown job-node host key, shown like the connection
        dialog shows an unknown server (not yet run)."""
        key_type = key.key.get_name()
        kind = next((k for k in ("ed25519", "ecdsa") if k in key_type), "rsa")
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle("Unknown server")
        box.setText(
            f"SolarViewer does not know the server {key.hostname} yet.\n\n"
            f"Its {key_type} key fingerprint is:\n{key.fingerprint}\n\n"
            "Continue only if this matches the server's fingerprint (on the "
            f"server: ssh-keygen -lf /etc/ssh/ssh_host_{kind}_key.pub).")
        box.setInformativeText(
            f"Why you are asked: the job runs on the login node {node} only, and this connection is "
            f"on another one, so the job can only be stopped by connecting to {node} itself. "
            "Nothing is trusted unless you click the first button.")
        yes = box.addButton("Trust this key and stop the job", QMessageBox.AcceptRole)
        box.addButton("Cancel", QMessageBox.RejectRole)
        box.setDefaultButton(box.buttons()[-1])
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
        self.stop_btn.setEnabled(True)
        text = "Could not confirm that the job stopped" + (f": {why}" if why else "") + "; check it on the server."
        self._log(text)
        self._note = (text, "warning")
        self._tick()

    # --- progress display

    def _progress_update(self):
        log = self._runlog
        if log.total > 0:
            self._tracker.update(log.done, log.total)
        if self._stopping or 0 < log.total <= log.done:
            self.progress_bar.setRange(0, 0)  # what comes now has no percentage
        elif log.total > 0:
            if self.progress_bar.maximum() == 0:
                self.progress_bar.setRange(0, 1000)
            self.progress_bar.setValue(int(1000 * (self._tracker.fraction() or 0)))
        self._tick()

    def _run_status(self):
        """(text, tone) of a running job, composed from everything known: the
        one place the status line is written while a run is going."""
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
        parts = []
        if self._stopping:
            parts.append("Stopping…")
        elif pending:
            parts.append("Waiting in the Slurm queue" + (f" ({self._slurm_reason})" if self._slurm_reason else ""))
        elif stage:
            parts.append(stage)
        elif log.total > 0:
            parts.append(f"{100 * log.done / log.total:.0f}%" + (" when last seen" if lost else ""))
        elif not known:  # (picked up again, and not answered for yet)
            parts += [] if silent or self._gave_up else ["Asking the server about the job…"]
        elif remote:
            parts.append("Running on the server, preparing the data")
        else:
            parts.append("Starting…")
        if known:
            parts.append(f"elapsed {format_clock(elapsed)}")
        if log.total > 0 and goes_on and not pending:
            eta = self._tracker.eta() if self._tracker else None
            if eta is not None and eta >= 1:  # (0 while work is left: it takes longer than it seemed)
                parts.append(f"about {format_duration(eta)} left")
        if log.warnings and not self._stopping:
            parts.append(f"{len(log.warnings)} warning{'s' if len(log.warnings) > 1 else ''} in the log")
        lines = [" · ".join(parts)] if parts else []
        tone = None
        if remote and goes_on:
            lines.append(f"You can close this window: the job {'stays in the queue' if pending else 'goes on'}, "
                         "and is offered here the next time.")
        if silent:
            gone = self._silent_for()
            again = f"asked again every {self.SILENT_POLL_MS // 1000} s" if gone >= self.GIVE_UP_S else "still trying"
            lines.append(f"No answer from the server{f' for {format_duration(gone)}' if gone >= 10 else ''} "
                         f"({self._offline_why}); {again}."
                         + (" The job does not need this connection: it "
                            f"{'stays in the queue' if pending else 'goes on'}." if known and not self._stopping else ""))
            tone = "warning"
        elif remote and self._unknown_reason:
            if self._unknown_node:
                # the job runs on the other login node: it is not affected by what
                # this connection cannot see
                job, here = self._unknown_node
                lines.append(f"Cannot read the job's state: the job runs on login node {job}, this one "
                             f"is {here}; the job itself is not affected; still checking.")
                idle = time.monotonic() - self._last_progress
                if idle >= self.STALE_HINT_S:
                    lines.append(f"No progress for {int(idle // 60)} min: the log has not changed. "
                                 f"Connect to {job} to see or stop the job.")
            elif self._gave_up:
                lines.append(f"Cannot find the job: {self._unknown_reason}. Checking has stopped; the job "
                             "may be gone. Forget job, or Keep checking; it is also offered here the next time.")
            else:
                lines.append(f"Cannot read the job's state: {self._unknown_reason}. Still checking; the "
                             "job may have ended or been removed.")
            tone = "warning"
        if self._note:
            lines.append(self._note[0])
            tone = self._note[1] or tone
        return "\n".join(lines), tone

    def _tick(self):
        if self._state == STARTING and self._submitting:
            elapsed = time.monotonic() - self._started
            self._set_status(f"{self._start_text} · elapsed {format_clock(elapsed)}")
        if self._state not in (LOCAL, REMOTE):
            return
        self._set_status(*self._run_status())
        self._update_connection_label()
        log = self._runlog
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

    # --- ending

    def _finish_ok(self, path, remote=False):
        self._final_status = True
        self._leave()
        self.progress_bar.setRange(0, 1000)
        self.progress_bar.setValue(1000)
        self._result_path = None if remote else path
        plot = plot_path_for(path, remote) if (self._p or {}).get("saveplot") else ""
        if plot and not remote and not os.path.exists(plot):
            plot = ""
        text, tone = done_text(
            self._runlog, self._took(), path, plot, server=getattr(self._conn, "host", "") if remote else "")
        self._set_status(text, tone)
        self._log(text)
        if tone == "warning":
            self._show_log(True)
        self._run_ended("Done")
        for button in (self.open_btn, self.folder_btn):
            button.setVisible(not remote)
        self.open_btn.setEnabled(not remote)
        if remote:
            self._offer_download("Download")
        else:
            self.open_btn.setFocus()

    def _took(self):
        """How long the run took (s), or None: of a Slurm job the work alone,
        without its wait in the queue; never the download, which may be asked
        for much later."""
        if (self._p or {}).get("mode") == "slurm" or getattr(self._handle, "mode", "") == "slurm":
            return self._runlog.info.get("seconds")
        return (self._ended or time.monotonic()) - self._started if self._started else None

    def _finish_fail(self, text, cancelled=False):
        self._final_status = True
        self._leave()
        self.progress_bar.setVisible(False)
        text = as_sentence(text)
        self._set_status(text if cancelled else "Failed. " + text, None if cancelled else "error")
        self._show_title()
        if cancelled or not self._runlog.errors:  # (else the log has it in the engine's words)
            self._log(text)
        if not cancelled:
            self._show_log(True)
            self._run_ended("Failed")

    def _run_ended(self, how):
        """A run takes long enough to do something else meanwhile: the title
        says how it ended, and the window asks to be looked at."""
        self._show_title(how)
        QApplication.alert(self)

    def _show_title(self, how=""):
        self.setWindowTitle(f"{how} · {self.TITLE}" if how else self.TITLE)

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
        self.resume_bar.setVisible(False)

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
        if self.retry_btn.isVisibleTo(self):  # (which fetches the result of the last run)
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
        extra = f", and {len(alive) - 1} more" if len(alive) > 1 else ""

        def say(stands):
            self.resume_label.setText(f"An earlier job {stands}: {name}{self._age_text(handle)}{extra}.")

        def answered(status):
            if handle is self._resume_handle and status.state in self.JOB_STANDS:
                share = f", {100 * status.done / status.total:.0f}% done" if status.state == "RUNNING" and status.total else ""
                say(self.JOB_STANDS[status.state] + share)

        say("is on this server")
        self._update_state()
        remote = self._remote()
        task = _Task(lambda: remote.poll(conn, handle, 0))
        task.result.connect(answered)
        task.start()

    JOB_STANDS = {"PENDING": "waits in the queue", "RUNNING": "is running", "DONE": "has finished",
                  "FAILED": "has failed", "CANCELLED": "was cancelled"}

    def _resume(self):
        handle = getattr(self, "_resume_handle", None)
        if handle is None or self._state != IDLE:
            return
        if getattr(handle, "host", None) != getattr(self._conn, "host", None):
            self._hide_resume()
            return
        self._hide_resume()
        self._clear_outcome()
        self._clear_problem()
        self._run_token += 1
        self._runlog = RunLog()
        self._tracker = ProgressTracker()
        self._started = time.monotonic()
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
        self.log_view.clear()
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setVisible(True)
        self._enter(REMOTE)
        self._log(f"Re-attached to the job on {self._where(handle)}")
        self._tick()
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
            QMessageBox.warning(self, "Open in viewer", "The result file is not available on this computer.")
            return
        path = os.path.abspath(path)
        # SolarViewer shows it in its one viewer window; without SolarViewer, a viewer of its own
        if not self._link.send({"open_spectrum": path}):
            try:
                subprocess.Popen(
                    viewer_command(self.theme, path), start_new_session=True, env=viewer_env(), cwd=_safe_cwd(),
                )
            except Exception as e:
                show_error(self, "The viewer could not be started", plain_error(e), repr(e))
                return
        # A second press would start a second viewer before the first is up
        self.open_btn.setEnabled(False)
        self._viewer_opening = begin_activity("Opening the viewer…", self, blocking=False)
        self._viewer_timer.start(VIEWER_START_MS)

    def _show_folder(self):
        folder = os.path.dirname(os.path.abspath(self._result_path))
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(folder)):
            QMessageBox.warning(self, "Show folder", f"The folder could not be opened: {folder}")

    def _viewer_started(self):
        self._viewer_timer.stop()
        if self._viewer_opening is not None:
            self._viewer_opening.finish()
            self._viewer_opening = None
            self.open_btn.setEnabled(True)

    def _on_link_message(self, message):
        """The theme follows SolarViewer's. Its "close" is not for this
        window: a run may be going, and goes on without SolarViewer."""
        theme = message.get("theme")
        if theme in ("dark", "light") and theme != self.theme:
            self.theme = theme
            theme_manager.set_theme(theme)
            apply_theme()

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
        """Esc and the window's close go the same way as the Close button."""
        if self._closing:
            super().reject()
        else:
            self.close()

    def _confirm_close(self):
        """Whether the window may close; what a close has to stop is stopped."""
        if self._state == LOCAL:
            reply = QMessageBox.question(
                self, "Stop and close?",
                "The run on this computer ends with this window, and leaves no output. Stop it and close?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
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
        starting = self._state == STARTING  # (else Cancel was pressed, and the thread stops the job)
        label = "Waiting for the server to start the job…" if starting else "Stopping the job on the server…"
        if not all(self._waited_for(task, label, SUBMIT_WAIT_MS) for task in tasks):
            return False
        if any(task.isRunning() for task in tasks):
            reply = QMessageBox.question(
                self, "No answer from the server",
                "The server has not said whether the job started. If it did, it runs on, and this "
                "window will not know of it next time. Close anyway?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            )
            return reply == QMessageBox.Yes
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
        self._viewer_started()
        self._save_settings()
        self._closing = True
        try:
            super().closeEvent(event)  # (QDialog's calls reject(), which hides)
        finally:
            self._closing = False

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.ActivationChange:
            self._update_connection_label()  # (it may have dropped while the computer slept)

    def showEvent(self, event):
        super().showEvent(event)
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
                self._cancel_start("Cancelled when the window was closed.")
            elif self._state == DOWNLOADING and self._fetch is not None and getattr(self._fetch, "stop", False):
                self._fetch = None
                self._finish_fail("Stopped.", cancelled=True)
            elif self._state == LOCAL and (self._runner is None or not self._runner.isRunning()):
                self._runner = None  # the close stopped the run
                self._finish_fail("Stopped.", cancelled=True)


def main():
    """The command createds."""
    from ..ui.app import create_app
    from ..utils.command_line import command

    for key in ["QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH"]:
        if key in os.environ:
            del os.environ[key]

    parser = command("Create dynamic spectra from Measurement Sets, on this computer or on a server")
    parser.add_argument("data", nargs="*", help="Measurement Sets on this computer, or a folder of them")
    args = parser.parse_args()

    app = create_app(args.theme)
    dialog = DynamicSpectraDialog(theme=theme_manager.current_theme)
    dialog.show()
    if args.data:  # (once the window shows what it was left with)
        QTimer.singleShot(0, lambda: dialog.take_data([os.path.abspath(typed_path(p)) for p in args.data]))
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
