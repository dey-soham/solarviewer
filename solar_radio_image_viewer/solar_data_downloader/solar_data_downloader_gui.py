#!/usr/bin/env python3
"""
The side of "Get data" with the images of the Sun (the window, and what this side
shares with the radio spectra, is ui.download_window). The form says which
instrument, one image or a range of time, and where to; beside it stands what that
will get, as the archive answers, which turns into progress and a log once the
download runs. The download itself and the preparation of the files are
solar_data_downloader's; this module only drives them.
"""

import json
import logging
import os
import queue
import re
import signal
import subprocess
import sys
import threading
import time
from collections import Counter
from contextlib import suppress
from datetime import date, datetime, timedelta

try:
    from PyQt5.QtCore import QSize, Qt, QThread, QUrl, pyqtSignal
    from PyQt5.QtGui import QColor, QDesktopServices, QIcon, QPainter, QPixmap
    from PyQt5.QtWidgets import QApplication, QCheckBox, QLineEdit, QPushButton
except ImportError:
    print("Error: PyQt5 is required. Please install it with:")
    print("  pip install PyQt5")
    sys.exit(1)

from ..utils.sizes import size_text
from ..utils.words import counted, roughly, shortened
from . import solar_data_downloader as sdd  # the backend; the worker names its functions
from ..ui.controls import Switch
from ..ui.download_parts import LinkText, SteadyCombo, abandon, escaped, in_colour, role_label
from ..ui.download_window import (
    AROUND,
    CANCELLED,
    IMAGES,
    IN_FUTURE,
    DownloadSide,
    apart_text,
    aside,
    facts,
    first_up,
    link,
    show_get_data,
    times_text,
    window_text,
)
from ..ui.geometry import bring_forward
from ..ui.styles import set_tone, theme_manager
from ..ui.timeline import EPOCH
from ..ui.widgets import segmented
from ..utils.own_process import working_folder
from ..utils.reasons import capital, not_installed, why_failed
from ..utils.typed_times import TYPE_A_TIME
from ..utils.whole_files import halves_of

try:
    import sunpy  # noqa: F401 (availability check)
    import drms  # noqa: F401 (availability check)
    import astropy  # noqa: F401 (availability check)
except ImportError as e:  # the viewer's menu says so; it must not end the viewer
    raise ImportError(not_installed((e.name or "sunpy").split(".")[0])) from e

logger = logging.getLogger(__name__)


# ------------------------------------------------------------------ catalog
# Instruments served only through Fido (no JSOC export)
FIDO_ONLY_INSTRUMENTS = ["IRIS", "SOHO", "GOES SUVI", "STEREO", "GONG"]
# Instruments whose files are kept as the archive sends them (nothing to prepare)
UNPREPARED_INSTRUMENTS = ["GONG"]

# Colour of each channel's dot: the usual rendering colours of the
# instruments, by wavelength in Å or LASCO detector
CHANNEL_COLORS = {
    "94": "#6fbf8a",
    "131": "#5fb6c8",
    "171": "#e0b23a",
    "193": "#c8a040",
    "195": "#c8a040",
    "211": "#c17ad9",
    "284": "#e0c060",
    "304": "#d96a5a",
    "335": "#5a86d6",
    "1600": "#9397ab",
    "1700": "#75798c",
    "4500": "#cfd3e5",
    "1330": "#d96a5a",
    "1400": "#5fb6c8",
    "2796": "#c17ad9",
    "2832": "#cfd3e5",
    "C2": "#d96a5a",
    "C3": "#5a86d6",
}

# One image every so often, in place of all that there are: words, seconds
CADENCES = [("1 min", 60), ("5 min", 300), ("15 min", 900), ("hour", 3600)]
NEAREST_TO_IMAGE = "Nearest to my image"
# The nearest is looked for in stretches of this many seconds, five images long
# or more: that with the moment, the one before and the one after
BLOCKS = [60 * minutes for minutes in (5, 10, 15, 30, 60, 120, 180, 360, 720, 1440)]
IRIS_WAIT = timedelta(minutes=10)  # from a moment to the next exposure of an observation, at most
# How long the exposures of one image take, by what is counted (a second is less
# than there is between any two)
HOLDS = {"sequence": timedelta(minutes=3), "observation": IRIS_WAIT}


class Source:
    """One row of the instrument dropdown and what the summary needs to
    know about it."""

    def __init__(
        self,
        label,
        instrument,
        slug,
        first,
        last=None,
        about="",
        shows="",
        name=None,
        alone="",
        channels=(),
        channel_param="wavelength",
        channel_name="Channel",
        native=None,
        size_mb=None,
        prepared="",
        description="",
        output="",
        params=None,
        default_channel="",
        default_cadence=None,
        process_seconds=0.5,
        unit=("image", "images"),
        variable=False,
        changed=None,
        routes=None,
    ):
        self.label = label  # "SDO · AIA"
        self.name = name or label.split(" · ")[-1]  # "AIA"
        self.instrument = instrument  # the backend's instrument name
        self.slug = slug  # the folder name: "aia" (the channel is appended)
        self.first, self.last = first, last  # the days its images begin and, for one that has, end
        self.shows = shows  # what one gets it for, in a few words
        self.about = about  # what its images show
        self.alone = alone  # what the only channel shows, for one that has no more
        self.channels = list(channels)  # (label, value, the line it is taken in, what it shows)
        self.channel_param = channel_param
        self.channel_name = channel_name
        self.native = native  # seconds between images: a number, a dict by channel, or None
        self.size_mb = size_mb  # per downloaded file (or sequence)
        self.prepared = prepared  # "AIA level 1.5": what preparing gives
        self.description = description  # what preparing does: a text, or one by channel (None: the others)
        self.output = output  # the summary's Output line
        self.params = params or {}
        self.default_channel = default_channel
        self.default_cadence = default_cadence
        self.process_seconds = process_seconds
        self.unit = unit  # what is counted: images, sequences or observations
        self.variable = variable  # True, or the channels whose native cadence changed over the mission
        self.changed = changed or {}  # channel -> (the day its native cadence became another, the seconds since)
        self.routes = routes or {}  # channel -> "jsoc" or "vso" where only one of them has it

    def is_variable(self, channel):
        return self.variable is True or (isinstance(self.variable, (tuple, list, set)) and channel in self.variable)

    def route(self, channel):
        """'vso' or 'jsoc' when only one of them serves ``channel``, None
        when the form chooses."""
        if channel in self.routes:
            return self.routes[channel]
        return "vso" if self.instrument in FIDO_ONLY_INSTRUMENTS else None

    def native_seconds(self, channel, day=None):
        """Seconds between the images of ``channel``, on ``day`` where they
        changed over the mission."""
        since, seconds = self.changed.get(channel, (None, None))
        if since is not None and day is not None and day >= since:
            return seconds
        if isinstance(self.native, dict):
            return self.native.get(channel)
        return self.native

    def description_of(self, channel):
        if isinstance(self.description, dict):
            return self.description.get(channel, self.description[None])
        return self.description

    def years(self):
        return f"{self.first.year}–{self.last.year}" if self.last else f"since {self.first.year}"


# Each EUV and UV passband: its main ion with the temperature that this is of
# (Lemen et al. 2012, Table 1; 195 and 284 Å from the EIT and EUVI papers), and
# what one sees in it
EUV_SHOWS = {
    "94": ("Fe XVIII, 6.3 MK", "hot plasma of flares"),
    "131": ("Fe VIII and XXI, 0.4 and 10 MK", "flares"),
    "171": ("Fe IX, 0.6 MK", "quiet corona and its loops"),
    "193": ("Fe XII and XXIV, 1.6 and 20 MK", "corona and hot flares"),
    "195": ("Fe XII, 1.6 MK", "corona"),
    "211": ("Fe XIV, 2 MK", "corona of active regions"),
    "284": ("Fe XV, 2 MK", "corona of active regions"),
    "304": ("He II, 0.05 MK", "chromosphere and prominences"),
    "335": ("Fe XVI, 2.5 MK", "active regions"),
    "1330": ("C II", "chromosphere"),
    "1400": ("Si IV", "transition region"),
    "1600": ("C IV + continuum, 0.1 MK", "upper photosphere, flare ribbons"),
    "1700": ("continuum, 5000 K", "photosphere"),
    "2796": ("Mg II k", "chromosphere"),
    "2832": ("Mg II wing", "photosphere"),
    "4500": ("continuum, 5000 K", "photosphere in white light"),
}
FIELD, WHITE = "magnetic field along the line of sight", "sunspots in white light"
MOTION = "motions along the line of sight"


def _wavelengths(*values):
    return [(f"{v} Å", v, *EUV_SHOWS[v]) for v in values]


def _stereo(craft, detector):
    label = f"STEREO-{craft} · {detector}"
    where = "from ahead of the Earth" if craft == "A" else "from behind the Earth"
    # (STEREO-B was lost on 2014-10-01)
    common = dict(
        name=f"STEREO-{craft} {detector}", first=date(2006, 12, 4), last=date(2014, 9, 27) if craft == "B" else None,
        params={"spacecraft": craft, "stereo_instrument": detector},
    )
    if detector == "EUVI":
        return Source(
            label,
            "STEREO",
            f"euvi_{craft.lower()}",
            **common,
            shows=f"corona in ultraviolet light, {where}",
            about="The disk and low corona, 1.6″ per pixel",
            channels=_wavelengths("171", "195", "284", "304"),
            # as in 2024 (A) and 2012 (B); the programme changed many times
            native={"171": 150, "195": 150, "284": 600, "304": 150} if craft == "A" else {"171": 7200, "195": 300, "284": 7200, "304": 600},
            size_mb=8.4,
            prepared="level 1",
            description="Level 1: on-board processing undone, bias, filter and flat field corrected, in counts per second, north up",
            output="Level 1 FITS, counts per second",
            process_seconds=2.0,
            variable=True,
        )
    field = "1.4 to 4 solar radii" if detector == "COR1" else "2.5 to 15 solar radii"
    return Source(
        label,
        "STEREO",
        f"{detector.lower()}_{craft.lower()}",
        **common,
        shows=f"{'inner' if detector == 'COR1' else 'outer'} corona and mass ejections, {where}",
        about=f"The corona in white light, {field}",
        alone=f"corona from {field}",
        native=300 if detector == "COR1" else 900,
        size_mb=6.3,
        prepared="level 1",
        description="SECCHI level 1: three images through a polarizer become one of the total brightness, north up. "
                    "The month's background is in the same file (second HDU)",
        output="Level 1 FITS, mean solar brightness, with background",
        unit=("sequence", "sequences"),
        process_seconds=4.0,
    )


SOURCES = [
    Source(
        "SDO · AIA",
        "AIA",
        "aia",
        first=date(2010, 5, 13),
        shows="corona and all below it, in ultraviolet light",
        about="The whole disk and low corona, 0.6″ per pixel",
        channels=_wavelengths("94", "131", "171", "193", "211", "304", "335", "1600", "1700", "4500"),
        default_channel="171",
        native={**{w: 12 for w in ("94", "131", "171", "193", "211", "304", "335")}, "1600": 24, "1700": 24, "4500": 3600},
        size_mb=12,
        prepared="AIA level 1.5",
        description="Level 1.5: the pointing brought up to date, north up, the Sun in the middle, 0.6″ per pixel",
        output="Level 1.5 FITS, ready to open",
        default_cadence=300,
        process_seconds=3.0,
    ),
    Source(
        "SDO · HMI",
        "HMI",
        "hmi",
        first=date(2010, 5, 1),
        shows="magnetic field, and the photosphere in white light",
        about="The whole disk in Fe I 6173 Å, 0.5″ per pixel",
        channels=[
            ("Magnetogram · 45 s", "M_45s", "", FIELD),
            ("Continuum · 45 s", "Ic_45s", "", WHITE),
            ("Doppler velocity · 45 s", "V_45s", "", MOTION),
            ("Magnetogram · 720 s", "M_720s", "", FIELD),
            ("Continuum · 720 s", "Ic_720s", "", WHITE),
            ("Flat continuum · 720 s", "Ic_noLimbDark_720s", "", "sunspots, limb darkening removed"),
            ("Doppler velocity · 720 s", "V_720s", "", MOTION),
        ],
        channel_param="series",
        channel_name="Series",
        native={"M_45s": 45, "Ic_45s": 45, "V_45s": 45, "M_720s": 720, "Ic_720s": 720, "Ic_noLimbDark_720s": 720, "V_720s": 720},
        routes={series: "jsoc" for series in ("M_720s", "Ic_720s", "Ic_noLimbDark_720s", "V_720s")},
        size_mb=16,
        prepared="north up",
        description="Turned north up, the Sun in the middle. Pixels (0.504″) and values as observed",
        output="North-up FITS, ready to open",
        default_cadence=300,
        process_seconds=3.0,
    ),
    Source(
        "IRIS · SJI",
        "IRIS",
        "iris_sji",
        name="IRIS SJI",
        first=date(2013, 7, 20),
        shows="small fields in fine detail, in ultraviolet light",
        about="Slit-jaw images of the small field IRIS pointed at, 0.17″ per pixel",
        channels=[*_wavelengths("1330", "1400", "2796", "2832"), ("All channels", None, "", "photosphere to transition region")],
        size_mb=None,
        prepared="single images",
        description="One file per exposure, with its own time and pointing, in counts per second, north up",
        output="One FITS per exposure",
        unit=("observation", "observations"),
    ),
    Source(
        "SOHO · EIT",
        "SOHO",
        "eit",
        first=date(1996, 1, 15),
        shows="corona in ultraviolet light",
        about="The whole disk and low corona, 2.6″ per pixel",
        channels=_wavelengths("171", "195", "284", "304"),
        default_channel="195",
        # 195 Å every 12 min (CME watch) until mid-2010, four a day in the
        # other channels; two a day in each after that
        native={"171": 21600, "195": 720, "284": 21600, "304": 21600},
        changed={channel: (date(2010, 8, 1), 43200) for channel in ("171", "195", "284", "304")},
        size_mb=2.1,
        prepared="level 1",
        description="Level 1 where the archive has it: corrected for dark current, flat field, the grid's shadow, "
                    "lost sensitivity and exposure time. North up",
        output="Level 1 FITS, ready to open",
        params={"soho_instrument": "EIT"},
        variable=True,
    ),
    Source(
        "SOHO · LASCO",
        "SOHO",
        "lasco",
        first=date(1996, 1, 15),
        shows="outer corona and mass ejections",
        about="The corona in white light, 1.5 to 30 solar radii",
        channels=[("C2", "C2", "", "corona from 1.5 to 6 solar radii"), ("C3", "C3", "", "corona from 3.7 to 30 solar radii")],
        channel_param="detector",
        channel_name="Detector",
        native={"C2": 720, "C3": 720},
        size_mb=2.1,
        prepared="level 1",
        description="NRL level 1: in units of the mean solar brightness, distortion removed, north up. "
                    "The background, light scattered by dust, is in the same file (second HDU)",
        output="Level 1 FITS, mean solar brightness, with background",
        params={"soho_instrument": "LASCO"},
        process_seconds=3.0,
    ),
    Source(
        "SOHO · MDI",
        "SOHO",
        "mdi",
        first=date(1996, 5, 1),
        last=date(2011, 4, 11),
        shows="magnetic field, and the photosphere in white light",
        about="The whole disk in Ni I 6768 Å, 2″ per pixel",
        channels=[
            ("Magnetogram · 96 min", "M_96m", "", FIELD),
            ("Continuum · 6 h", "Ic_6h", "", WHITE),
            ("Magnetogram · 1 min", "magnetogram", "", "magnetic field, on some days"),
            ("Continuum · 12 min", "continuum", "", "white light, on some days"),
        ],
        channel_param="physobs",
        channel_name="Product",
        native={"M_96m": 5760, "Ic_6h": 21600, "magnetogram": 60, "continuum": 720},
        size_mb=2.1,
        prepared="north up",
        description={
            "M_96m": "Level 1.8.2 magnetograms, turned north up, the Sun in the middle",
            "Ic_6h": "Intensity images, turned north up, the Sun in the middle",
            None: "Turned north up, the Sun in the middle. The VSO is searched hour by hour, so a long range takes a while",
        },
        output="North-up FITS, ready to open",
        params={"soho_instrument": "MDI"},
        variable=("magnetogram", "continuum"),
        routes={"M_96m": "jsoc", "Ic_6h": "jsoc", "magnetogram": "vso", "continuum": "vso"},
    ),
    Source(
        "GOES · SUVI",
        "GOES SUVI",
        "suvi",
        first=date(2017, 2, 1),
        shows="corona in ultraviolet light, to 1.6 solar radii",
        about="The disk and corona to 1.6 solar radii, 2.5″ per pixel",
        channels=_wavelengths("94", "131", "171", "195", "284", "304"),
        default_channel="171",
        native=240,
        size_mb=6.3,
        prepared="level 2",
        description="The image put first in its file, where other programs look for it. Exposures turned north up",
        output="FITS, ready to open",
    ),
    _stereo("A", "EUVI"),
    _stereo("A", "COR1"),
    _stereo("A", "COR2"),
    _stereo("B", "EUVI"),
    _stereo("B", "COR1"),
    _stereo("B", "COR2"),
    # GONG is hidden for now: NSO's server could not be reached to verify it.
    # download_gong and the GONG handling below are kept; uncomment to offer it.
    # Source(
    #     "NSO · GONG",
    #     "GONG",
    #     "gong",
    #     first=date(2006, 9, 1),
    #     about="The line-of-sight field of the whole Sun",
    #     channels=[("Synoptic magnetogram", "LOS_magnetic_field", "", "Carrington map, gauss")],
    #     channel_param="physobs",
    #     channel_name="Product",
    #     native=3600,
    #     size_mb=0.2,
    #     prepared="as sent",
    #     description="Carrington maps of the line-of-sight field, already in gauss, kept as the archive sends them",
    #     output="Synoptic FITS, Gauss, as the archive sends them",
    # ),
]
# Seconds between SUVI images from one satellite: level 2 composites, and the
# level 1b exposures of each channel (on average; they come in pairs)
SUVI_NATIVE = {"2": 240, "1b": {"94": 40, "131": 80, "171": 120, "195": 35, "284": 120, "304": 60}}
COUNT_TIMEOUT_S = 600  # an MDI day is searched hour by hour
THROUGHPUT_MB_S = {"vso": 1.5, "jsoc": 4.0}
JSOC_STAGING_S = 60
SETTINGS_GROUP = "SolarDownloader"
# The missions' first and last days are not to the day those of the archive:
# this near to them it is asked all the same
ARCHIVE_SLACK = timedelta(days=90)


# Runs one downloader function in a separate process: argv[1] is the folder
# holding the package, argv[2] what download_request gave, as JSON. Its
# last line is what came of it: the files, or why there are none
_DOWNLOAD_SCRIPT = """
import json, os, sys
sys.path.insert(0, sys.argv[1])
from solar_radio_image_viewer.solar_data_downloader import solar_data_downloader as sdd
from solar_radio_image_viewer.utils.whole_files import WRITER

os.environ[WRITER] = str(os.getpid())
request = json.loads(sys.argv[2])
try:
    files = getattr(sdd, request["function"])(**request["kwargs"])
    print("DOWNLOADED_FILES:" + json.dumps(files), flush=True)
except Exception as e:
    if isinstance(e, sdd.ArchiveError):
        reason = str(e)
    else:
        import traceback
        traceback.print_exc()
        reason = f"{type(e).__name__}: {e}"
    print("DOWNLOAD_FAILED:" + json.dumps(reason), flush=True)
    sys.exit(1)
"""


# parfive's bar of a single file ("a.fits:  45%|####5     | 2.70M/6.00M [00:10<00:12, ..."): its
# name, how much of it is here, and of how much, if the archive said that ("a.fits: 2.70MB [00:10, ...")
_SINGLE_BAR = re.compile(r"(.+?): +(?:\d+%\|.*?\| )?([\d.]+)([kMG]?)(?:/([\d.]+)([kMG]?)|B) \[")
_TIMES = {"": 1, "k": 1e3, "M": 1e6, "G": 1e9}


def _result_line(line):
    """("files" or "failure", what it says) of the last line of
    _DOWNLOAD_SCRIPT, (None, None) of any other line."""
    for start, kind in (("DOWNLOADED_FILES:", "files"), ("DOWNLOAD_FAILED:", "failure")):
        if line.startswith(start):
            return kind, json.loads(line[len(start):])
    return None, None


class DownloadWorker(QThread):
    """Runs the download in a separate process and streams its output."""

    progress = pyqtSignal(str)  # a status line
    done = pyqtSignal(list)  # the files, when done
    error = pyqtSignal(str)  # when it failed

    def __init__(self, download_params: dict):
        super().__init__()
        self.params = download_params
        self._cancelled = False

    def cancel(self):
        """Cancel the download."""
        self._cancelled = True

    def run(self):
        """Run the download process, relaying its status lines and progress."""
        def to_terminal(stream, text):
            """The terminal sees everything (unless it was closed)."""
            try:
                stream.write(text)
                stream.flush()
            except (AttributeError, OSError, ValueError):
                pass

        process = None
        try:
            # The download runs in a separate process; what it calls travels
            # as an argument, never as Python source
            function, kwargs = download_request(self.params)
            request = json.dumps({"function": function, "kwargs": kwargs})
            self.progress.emit("Starting the download…")
            process = subprocess.Popen(
                [sys.executable, "-u", "-c", _DOWNLOAD_SCRIPT, _package_parent(), request],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                bufsize=0,
                cwd=working_folder(),
                start_new_session=True,  # with its worker processes, stopped as one
            )

            # One thread per pipe hands over what arrives (works on every
            # platform, unlike select() on pipes)
            chunks = queue.Queue()

            def pump(stream, name):
                for chunk in iter(lambda: stream.read(4096), b""):
                    chunks.put((name, chunk))
                chunks.put((name, None))

            for stream, name in ((process.stdout, "out"), (process.stderr, "err")):
                threading.Thread(target=pump, args=(stream, name), daemon=True).start()

            files, failure = [], None
            stdout_buffer = ""
            stderr_buffer = ""
            last_stderr = ""
            whole, coming = 0, {}  # files that are here, and how much is of those on their way: (here, of)

            def stdout_line(line):
                nonlocal files, failure
                if line:
                    to_terminal(sys.stdout, line + "\n")
                kind, said = _result_line(line)
                if kind == "files":
                    files = said
                elif kind == "failure":
                    failure = said
                elif "NO DATA FOUND" in line:
                    self.progress.emit("The archive has none for this time")
                elif line and not set(line) <= set("=-") and "`.errors`" not in line:  # (parfive's count: ours follows)
                    self.progress.emit(line)

            def stderr_line(line):
                """One of parfive's bars (they end in \\r or \\n): that of all the files says
                how many are here, and those of the single ones how much, till there is one."""
                nonlocal last_stderr, whole
                clean_line = re.sub(r"\x1b\[[0-9;]*m", "", line).strip()
                match = re.search(r"Files Downloaded:\s*(\d+)%.*?(\d+)/(\d+)", clean_line)
                single = _SINGLE_BAR.match(clean_line)
                if match:
                    pct, completed, total = match.groups()
                    whole = int(completed)
                    self.progress.emit(f"Downloading: {completed}/{total} files ({pct}%)")
                elif single and not whole:
                    name, here, unit, of, of_unit = single.groups()
                    coming[name] = float(here) * _TIMES[unit], float(of or 0) * _TIMES[of_unit or ""]
                    here, of = map(sum, zip(*coming.values()))
                    self.progress.emit(f"Arriving: {here:.0f}/{of:.0f} bytes")
                elif clean_line.startswith("Warning: "):  # the calibrations say theirs here
                    self.progress.emit(clean_line)
                elif clean_line and "%" not in clean_line:
                    last_stderr = clean_line

            open_pipes = 2
            while open_pipes:
                if self._cancelled:
                    _stop_process(process)
                    self._remove_unfinished(process)
                    self.error.emit(CANCELLED)
                    return
                try:
                    name, chunk = chunks.get(timeout=0.1)
                except queue.Empty:
                    continue
                if chunk is None:
                    open_pipes -= 1
                    continue
                text = chunk.decode("utf-8", errors="replace")
                if name == "out":
                    stdout_buffer += text
                    while "\n" in stdout_buffer:
                        line, stdout_buffer = stdout_buffer.split("\n", 1)
                        stdout_line(line.strip())
                else:
                    to_terminal(sys.stderr, text)  # (as it is, for live progress bars)
                    stderr_buffer += text
                    while "\r" in stderr_buffer or "\n" in stderr_buffer:
                        sep = "\r" if "\r" in stderr_buffer else "\n"
                        line, stderr_buffer = stderr_buffer.split(sep, 1)
                        stderr_line(line)

            process.wait()
            if stdout_buffer.strip():
                stdout_line(stdout_buffer.strip())

            if process.returncode != 0:
                self._remove_unfinished(process)
                if failure is None and process.returncode < 0:  # out of memory, mostly
                    failure = f"The download was ended by the system ({signal.Signals(-process.returncode).name})"
                self.error.emit(failure or stderr_buffer.strip() or last_stderr or "The download ended without saying why")
                return

            self.progress.emit(f"Download complete: {counted(len(files), 'file')}")
            self.done.emit(files)

        except Exception as e:
            if process is not None:
                _stop_process(process)
                self._remove_unfinished(process)
            logger.exception("The download could not be run")
            self.error.emit(capital(why_failed(e)))

    def _remove_unfinished(self, process):
        """A process ended while it wrote an image has left its half."""
        for path in halves_of(process.pid, self.params.get("output_dir") or ""):
            with suppress(OSError):
                os.remove(path)


def _stop_process(process):
    """End the download process and the worker processes it started (they
    would otherwise wait on, orphaned), and wait for it."""
    try:
        if os.name == "posix":
            os.killpg(process.pid, signal.SIGTERM)  # its own group: start_new_session
        else:
            process.terminate()
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL) if os.name == "posix" else process.kill()
        process.wait()
    except ProcessLookupError:
        pass  # it had just ended


def _package_parent():
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class ArchiveCount(QThread):
    """Asks the archive which images the form would download: the download
    function's dry run (the search alone, nothing fetched) in a separate
    process, like the download itself."""

    answered = pyqtSignal(str, object)  # the request key; the ISO times, None when the archive did not answer

    def __init__(self, key, params):
        super().__init__()
        self.key = key
        self.params = params
        self.process = None
        self.stopped = False
        self.failure = ""  # why the archive did not answer, where that is known

    def stop(self):
        self.stopped = True
        if self.process is not None and self.process.poll() is None:
            self.process.kill()

    def run(self):
        times = None
        try:
            function, kwargs = download_request(self.params)
            request = json.dumps({"function": function, "kwargs": dict(kwargs, dry_run=True)})
            self.process = subprocess.Popen(
                [sys.executable, "-u", "-c", _DOWNLOAD_SCRIPT, _package_parent(), request],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                cwd=working_folder(),
            )
            if self.stopped:
                self.process.kill()
            out, _ = self.process.communicate(timeout=COUNT_TIMEOUT_S)
            for line in out.decode("utf-8", errors="replace").splitlines():
                kind, said = _result_line(line)
                if kind == "files":
                    times = said
                elif kind == "failure":
                    self.failure = said
        except Exception:  # a timeout, or the process could not start
            if self.process is not None and self.process.poll() is None:
                self.process.kill()
            times = None
        if not self.stopped:
            self.answered.emit(self.key, times)


def download_request(params):
    """The downloader function to call for the form's ``params`` and its
    keyword arguments."""
    instrument = params.get("instrument")
    common = dict(
        start_time=params["start_time"],
        end_time=params["end_time"],
        output_dir=params["output_dir"],
        skip_calibration=params.get("skip_calibration", False),
        sample=params.get("sample"),
        keep_originals=params.get("keep_originals", False),
    )

    if instrument == "AIA":
        aia = dict(
            common,
            wavelength=str(params["wavelength"]),
            apply_psf=params.get("apply_psf", False),
            apply_degradation=params.get("apply_degradation", True),
            apply_exposure_norm=params.get("apply_exposure_norm", True),
        )
        if params.get("use_fido", True):
            return "download_aia_with_fido", aia
        return "download_aia", dict(aia, email=params.get("email") or None)
    if instrument == "HMI":
        hmi = dict(common, series=str(params["series"]))
        if params.get("use_fido", True) and "720" not in hmi["series"]:
            return "download_hmi_with_fido", hmi
        return "download_hmi", dict(hmi, email=params.get("email") or None)
    if instrument == "IRIS":
        return "download_iris", dict(common, obs_type="SJI", wavelength=params.get("wavelength"))
    if instrument == "SOHO" and params.get("soho_instrument") == "MDI" and params.get("physobs") in sdd.MDI_SERIES:
        return "download_mdi", dict(common, series=params["physobs"], email=params.get("email") or None)
    if instrument == "SOHO":
        return "download_soho", dict(
            common,
            instrument=str(params["soho_instrument"]),
            wavelength=params.get("wavelength"),
            detector=params.get("detector"),
            physobs=params.get("physobs"),
        )
    if instrument == "GOES SUVI":
        return "download_goes_suvi", dict(
            common, wavelength=params.get("wavelength"), level=str(params.get("level", "2"))
        )
    if instrument == "STEREO":
        return "download_stereo", dict(
            common,
            spacecraft=str(params.get("spacecraft", "A")),
            instrument=str(params.get("stereo_instrument", "EUVI")),
            wavelength=params.get("wavelength"),
        )
    if instrument == "GONG":
        return "download_gong", dict(common)
    raise ValueError(f"Unknown instrument: {instrument}")


# ------------------------------------------------------------------ helpers
def _dot_icon(color, size=10):
    """A round dot of ``color`` as an icon (a channel's colour), as faint while
    it is greyed as the words beside it: Qt's own idea of that stands out."""
    ratio = QApplication.instance().devicePixelRatio()
    dot = QIcon()
    for mode, strength in ((QIcon.Normal, 1.0), (QIcon.Disabled, 0.4)):
        pixmap = QPixmap(round(size * ratio), round(size * ratio))
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setOpacity(strength)
        painter.setBrush(QColor(color))
        painter.drawEllipse(0, 0, size, size)
        painter.end()
        dot.addPixmap(pixmap, mode)
    return dot


def _cadence_text(seconds):
    if seconds < 60:
        return f"{int(seconds)} s"
    if seconds < 3600 or (seconds < 7200 and seconds % 3600):  # (96 min, not 1.6 h)
        m = seconds / 60.0
        return f"{int(m)} min" if m == int(m) else f"{m:.1f} min"
    h = seconds / 3600.0
    return f"{int(h)} h" if h == int(h) else f"{h:.1f} h"


# ------------------------------------------------------------------- the side
class SolarSide(DownloadSide):
    """Images of the Sun from the archives of the solar missions."""

    SETTINGS_GROUP = SETTINGS_GROUP
    OPEN_TEXT = "Open in SolarViewer"
    OPEN_TIP = "Open the image, of several the one nearest to yours, in a tab of its own;\nthe keys ] and [ step through the others"
    RESULTS = ("image", "images")
    DETAILS = ("Taken", "Files")
    PATTERNS = ("*.fits", "*.fts")
    STOP_WAIT_MS = 2000  # (it ends the download process on its way out)

    def __init__(self, viewer=None, image=None):
        super().__init__(viewer, image)
        self._chosen = {}  # source slug -> {"channel", "cadence", "archive"} as last chosen
        self._instead = None  # a window that has images, where the form's can have none
        self._answers = {}  # request key -> the times the archive has, of days gone by
        self._first_question, self._further = None, 0  # which of the stretches the nearest is looked for in
        self._picked = None  # (the moment asked for, an image picked by hand)
        self.timeline.picked.connect(self.pick)
        self._begin()
        self._build_form()
        self.choose_source(self._setting("instrument", SOURCES[0].slug))
        self._ready()

    # ------------------------------------------------------------ the form
    def _build_form(self):
        self.instrument_combo = SteadyCombo("Instrument")
        for source in SOURCES:
            self.instrument_combo.add(source.label, source.slug, f"{source.shows} · {source.years()}", source.about)
        self.instrument_combo.setMaxVisibleItems(len(SOURCES))
        self.instrument_combo.currentIndexChanged.connect(self.on_instrument_changed)
        # (what there is to know of a channel stands under it, or under the instrument
        # itself where there is nothing else to choose)
        self.instrument_note, self.channel_note = self._note_of_two_lines(), self._note_of_two_lines()
        self.add_row("Instrument", self.instrument_combo, note=self.instrument_note)

        self.channel_combo = SteadyCombo("Channel")
        self.channel_combo.setIconSize(QSize(10, 10))
        self.channel_combo.setMaxVisibleItems(12)
        self.channel_combo.currentIndexChanged.connect(self.on_channel_changed)
        self.channel_label = self.add_row("Channel", self.channel_combo, note=self.channel_note)

        self.level = segmented(["Composites", "Exposures"], stretch=True)  # (of SUVI)
        for button, tip in zip(self.level.findChildren(QPushButton), (
            "Level 2: several exposures made into one image, one every 4 min",
            "Level 1b: the single exposures, short and long",
        )):
            button.setToolTip(tip)
        self.level.choose(1 if self._setting("suvi_level", "2") == "1b" else 0)
        self.level.chosen.connect(self.on_channel_changed)
        self.level_label = self.add_row("Level", self.level)

        self.when = segmented([NEAREST_TO_IMAGE, "A time range"], stretch=True)
        self.when_buttons = self.when.findChildren(QPushButton)
        self.when_buttons[0].setToolTip("One image: the one taken nearest to this time")
        self.when_buttons[1].setToolTip("All that was taken between two times, or one every so often")
        self.when.choose(1 if self.image is None else self._when_for_image())
        self.when.chosen.connect(self._when_picked)
        self.add_row("When, UTC", self.when, wide=True)

        self.at_edit = self.time_field("At", self._at_edited)
        self.at_note = LinkText("Hint")
        self.at_label = self.add_row("At", self.at_edit, note=self.at_note)
        self.at_note.linkActivated.connect(self._summary_link)
        self._range_fields()
        self.start_label = self.add_row("From", self.start_edit)
        self.end_label = self.add_row("To", self.end_edit, note=self.range_note)
        self.cadence_combo = SteadyCombo("How often")
        self.cadence_combo.activated.connect(self._cadence_picked)
        self.cadence_label = self.add_row("How often", self.cadence_combo)
        # (yesterday without an image: the archives hold nothing yet for the hour to come)
        middle = datetime.utcnow().replace(minute=0, second=0, microsecond=0) - timedelta(days=1) + AROUND
        self._show_time(self.at_edit, middle)
        self._show_times(middle - AROUND, middle + AROUND)
        self._take_image_time()
        self._show_when()
        self.add_folder()

        self._build_preparing()
        self._build_archive()

    def _build_preparing(self):
        """What is done to the images for SolarViewer, and for every program that
        compares them."""
        self.processing = self.add_block("Prepare for SolarViewer", "prepare")
        self.calibrate_checkbox = Switch("Prepare the images")
        self.calibrate_checkbox.setChecked(self._setting("prepare", True))
        self.calibrate_checkbox.toggled.connect(self.update_summary)
        self.processing.body.addWidget(self.calibrate_checkbox)
        self.processing_desc = role_label(role="Hint")
        self.processing_desc.setWordWrap(True)
        self.processing.body.addWidget(self.processing_desc)
        self.degradation_checkbox = QCheckBox("Make up for sensitivity lost since launch")
        self.degradation_checkbox.setToolTip("Degradation correction: a channel sees the Sun fainter from year to year")
        self.exposure_norm_checkbox = QCheckBox("Counts per second")
        self.exposure_norm_checkbox.setToolTip("Divide by the exposure time, so that images compare")
        self.psf_checkbox = QCheckBox("Sharpen, about a minute per image")
        self.psf_checkbox.setToolTip("Deconvolution with the instrument's point spread function (PSF):\ntakes the light scattered in the telescope back to where it is from")
        self.keep_originals_checkbox = QCheckBox("Keep the files as downloaded, too")
        self.keep_originals_checkbox.setToolTip("Leave the files as the archive sent them next to the prepared ones")
        self._options = {  # setting -> (its box, at first, what is said when it is not as at first)
            "degradation": (self.degradation_checkbox, True, "sensitivity as is"),
            "exposure": (self.exposure_norm_checkbox, True, "plain counts"),
            "psf": (self.psf_checkbox, False, "sharpened"),
            "keep_originals": (self.keep_originals_checkbox, False, "originals kept"),
        }
        for key, (box, default, _said) in self._options.items():
            box.setChecked(self._setting(key, default))
            box.toggled.connect(self.update_summary)
            self.processing.body.addWidget(box)

    def _build_archive(self):
        """Where the images come from, for those that two archives have."""
        self.archive_block = self.add_block("Archive", "archive")
        self.archives = segmented(["VSO", "JSOC"], stretch=True)
        self.source_buttons = self.archives.findChildren(QPushButton)
        self.archives.chosen.connect(self._archive_picked)
        self.source_hint = role_label(role="Hint")
        self.source_hint.setWordWrap(True)
        self.archive_block.add_row("From", self.archives, note=self.source_hint)
        self.email_input = QLineEdit(self._setting("email", ""))
        self.email_input.setPlaceholderText("registered at JSOC")
        self.email_input.setToolTip("Kept in this computer's settings, and sent to JSOC alone")
        self.email_input.setAccessibleName("Email address registered at JSOC")
        self.email_input.textChanged.connect(self.update_summary)
        register = LinkText("Hint")
        register.setText(link("register", "Register an address"))
        register.setToolTip(sdd.JSOC_REGISTER)
        register.linkActivated.connect(self._summary_link)
        self.email_label = self.archive_block.add_row("Email", self.email_input, note=register)

    # ------------------------------------------------------------- state
    @property
    def source(self):
        return SOURCES[self.instrument_combo.currentIndex()]

    def choose_source(self, slug):
        """Show the instrument ``slug`` (the first when there is none such)."""
        index = next((i for i, source in enumerate(SOURCES) if source.slug == slug), 0)
        if index != self.instrument_combo.currentIndex():
            self.instrument_combo.setCurrentIndex(index)
        else:
            self.on_instrument_changed(index)

    def channel(self):
        """The chosen channel's value (wavelength, series, detector...)."""
        return self.channel_combo.currentData()

    def nearest(self):
        """Whether one image is asked for, that nearest to a moment."""
        return self.when.index() == 0

    def moment(self):
        """That moment, None where the field is no time."""
        return self.time_in(self.at_edit)

    def cadence_seconds(self):
        """One image every so many seconds, None: every image there is."""
        return None if self.nearest() else self.cadence_combo.currentData()

    def suvi_level(self):
        return "1b" if self.level.index() else "2"

    def native_seconds(self):
        if self.source.instrument == "GOES SUVI":
            native = SUVI_NATIVE[self.suvi_level()]
            return native.get(str(self.channel())) if isinstance(native, dict) else native
        start = self._asked()[0]
        return self.source.native_seconds(self.channel(), start.date() if start else None)

    def use_jsoc(self):
        route = self.source.route(self.channel())
        return route == "jsoc" or (route is None and self.archives.index() == 1)

    def archive_name(self):
        return "JSOC" if self.use_jsoc() else ("NOAA" if self.source.instrument == "GOES SUVI" else "the VSO")

    def prepares(self):
        return self.calibrate_checkbox.isChecked() and self.source.instrument not in UNPREPARED_INSTRUMENTS

    def _asked(self):
        """(start, end) of what the form asks for: a moment is both."""
        return (self.moment(),) * 2 if self.nearest() else self.range_times()

    def taken(self):
        """When the one image was taken that a download will get: that nearest to
        the moment asked for, or one that was picked instead. None till the archive
        has said what there is, or if it has none."""
        found, moment = self.found(), self.moment()
        if not found or moment is None:
            return None
        if self._of_observation():
            return moment  # (the first exposure from then on)
        if self._picked is not None and self._picked[0] == moment and self._picked[1] in found:
            return self._picked[1]
        return min(found, key=lambda when: abs(when - moment))

    def _of_observation(self):
        """Whether IRIS was at work at the moment asked for: the archive lists its
        observations, of hours each, not their images."""
        return self.source.unit[0] == "observation" and self.nearest() and not self._further

    def times(self):
        """(start, end) of what a download asks for, None where a field is no time
        or it is not known yet which image is the nearest."""
        if not self.nearest():
            return self.range_times()
        taken = self.taken()
        return (None, None) if taken is None else (taken, taken + HOLDS.get(self.source.unit[0], timedelta(seconds=1)))

    def middle(self):
        return self._asked()

    def output_dir(self):
        """The folder for this download: base / date / instrument_channel."""
        date = (self.times()[0] or self._asked()[0] or datetime.utcnow()).strftime("%Y-%m-%d")
        channel = self.channel()
        slug = self.source.slug + (f"_{channel}".lower() if channel else "")
        if self.source.instrument == "GOES SUVI":
            slug += f"_l{self.suvi_level()}"
        return os.path.join(self.base_dir, date, slug)

    def request_name(self):
        """What is downloaded, in a few words: "AIA 171 Å"."""
        channel = self.channel_combo.currentText().split(" · ")[0] if self.source.channels else ""
        if channel[1:2].islower() and not channel.startswith("Doppler"):  # (a word, "Magnetogram", not a name like C2)
            channel = channel[0].lower() + channel[1:]
        return f"{self.source.name} {channel}".strip()

    def kept_settings(self):
        values = {
            "instrument": self.source.slug, "prepare": self.calibrate_checkbox.isChecked(),
            "suvi_level": self.suvi_level(), "email": self.email_input.text().strip(),
        }
        if self.image is not None or self.nearest():  # (without an image the range is no choice of the user's)
            values["when"] = "nearest" if self.nearest() else "range"
        values.update({key: box.isChecked() for key, (box, *_) in self._options.items()})
        for slug, chosen in self._chosen.items():
            values.update({f"{slug}/{key}": value for key, value in chosen.items()})
        return values

    def _remember(self, key, value):
        """``value`` was chosen for this instrument: it is there again when
        the instrument is."""
        self._chosen.setdefault(self.source.slug, {})[key] = str(value)

    def _remembered(self, key):
        source = self.source.slug
        return self._chosen.get(source, {}).get(key) or self._setting(f"{source}/{key}", "")

    # ---------------------------------------------------------- the image's time
    def _take_image_time(self):
        if self.image is not None:
            if "at" not in self._by_hand:
                self._show_time(self.at_edit, self.image.time)
            if "range" not in self._by_hand:
                self._show_times(self.image.time - AROUND, self.image.time + AROUND)

    def go_to(self, moment, until=None):
        moment = moment.replace(microsecond=0)
        if until is not None:
            self.when.choose(1)
            self.set_window(moment, until.replace(microsecond=0))
            return
        if self.image is not None and moment == self.image.time:
            self._by_hand.clear()
            self._take_image_time()
        else:
            self._by_hand.update(("at", "range"))
            self._show_time(self.at_edit, moment)
            self._show_times(moment - AROUND, moment + AROUND)
            self.when.choose(self._when_for_image())
        self.update_summary()

    def _at_edited(self, _text):
        self._by_hand.add("at")
        self.update_summary()

    def set_window(self, start, end):
        self.when.choose(1)
        super().set_window(start, end)

    def _when_for_image(self):
        return 0 if self._setting("when", "nearest") == "nearest" else 1

    def _when_picked(self, _number):
        self._by_hand.add("when")
        self._show_when()
        self.update_summary()

    def _show_when(self):
        for label, shown in ((self.at_label, self.nearest()), *((label, not self.nearest()) for label in (
                self.start_label, self.end_label, self.cadence_label))):
            self.show_row(label, shown)

    # ------------------------------------------------------------- events
    def on_instrument_changed(self, index):
        source = self.source
        self._updating = True
        self.channel_combo.clear()
        for label, value, line, shows in source.channels:
            only = "only at JSOC" if source.routes.get(value) == "jsoc" else ""
            colour = CHANNEL_COLORS.get(str(value))
            self.channel_combo.add(label, value, " · ".join(filter(None, (line, shows, only))), icon=colour and _dot_icon(colour))
        self.show_row(self.channel_label, bool(source.channels))
        self.instrument_note.setVisible(not source.channels)
        self.channel_label.setText(source.channel_name)
        self.channel_combo.setAccessibleName(source.channel_name)
        wanted = self._remembered("channel") or source.default_channel
        values = [str(value) for _label, value, *_ in source.channels]
        self.channel_combo.setCurrentIndex(values.index(wanted) if wanted in values else 0)
        self.show_row(self.level_label, source.instrument == "GOES SUVI")
        self.processing.setVisible(source.instrument not in UNPREPARED_INSTRUMENTS)
        # the choice of the archive shows for instruments that JSOC serves
        self.archive_block.setVisible(source.instrument not in FIDO_ONLY_INSTRUMENTS or "jsoc" in source.routes.values())
        self._choose_archive(self._remembered("archive") == "jsoc")
        for box in (self.psf_checkbox, self.degradation_checkbox, self.exposure_norm_checkbox):
            box.setVisible(source.instrument == "AIA")
        self._updating = False
        self.on_channel_changed()

    def on_channel_changed(self, index=None):
        if self._updating:
            return
        source = self.source
        self._remember("channel", self.channel())
        # a series only one of the VSO and JSOC serves (HMI 720 s, MDI 96 min: JSOC)
        route = source.route(self.channel())
        only = f"{self.request_name()} is only at "
        tips = ("Virtual Solar Observatory: no account needed",
                "JSOC exports for an email address registered there: the only source of the HMI 720 s\n"
                "and MDI 96 min series, and the way to the others when the VSO does not deliver")
        for button, tip, usable, other in zip(self.source_buttons, tips, (route != "jsoc", route != "vso"), ("JSOC", "the VSO")):
            button.setEnabled(usable)
            button.setToolTip(tip if usable else only + other)
        self._choose_archive(route == "jsoc" if route is not None else self._remembered("archive") == "jsoc")
        self._show_archive()

    def _choose_archive(self, jsoc):
        self.source_buttons[1 if jsoc else 0].setChecked(True)

    def _archive_picked(self, number):
        self._remember("archive", "jsoc" if number else "vso")
        self._show_archive()

    def _show_archive(self):
        """The archive's block says what it asks for. It opens where nothing can
        be downloaded without it: only JSOC has this series, and no address is
        there."""
        jsoc = self.use_jsoc()
        self.archive_block.set_aside("JSOC, for a registered address" if jsoc else "VSO, no account needed")
        only = "Only JSOC has this series. " if self.source.route(self.channel()) == "jsoc" else ""
        self.source_hint.setText(
            f"{only}It asks for an email address registered there, and takes about a minute longer" if jsoc
            else "The Virtual Solar Observatory searches the missions' archives")
        self.archive_block.show_row(self.email_label, jsoc)
        if jsoc and self.archive_block.isVisibleTo(self) and not self._address():
            self.archive_block.set_open(True, remember=False)
        self.update_summary()

    def _address(self):
        """The address for JSOC, "" where there is none that can be one."""
        email = self.email_input.text().strip()
        return email if sdd.EMAIL.fullmatch(email) else ""

    def _cadence_picked(self, _number):
        self._remember("cadence", self.cadence_seconds())
        self.update_summary()

    def _show_cadences(self):
        """How often the channel is taken, and the cadences that thin it out:
        the others would change nothing."""
        source, native = self.source, self.native_seconds()
        variable = source.is_variable(self.channel())
        about = "about " if variable else ""
        choices = [("Every image" + (f", {about}{_cadence_text(native)} apart" if native else ""), None)]
        choices += [(f"One every {text}", seconds) for text, seconds in CADENCES
                    if not native or variable or seconds > native]
        if choices != [(self.cadence_combo.itemText(i), self.cadence_combo.itemData(i)) for i in range(self.cadence_combo.count())]:
            wanted = self._remembered("cadence") or str(source.default_cadence)
            self.cadence_combo.clear()
            for text, seconds in choices:
                self.cadence_combo.addItem(text, seconds)
            self.cadence_combo.setCurrentIndex(next((i for i, (_text, seconds) in enumerate(choices) if str(seconds) == wanted), 0))
        line, shows = next((rest for _label, value, *rest in source.channels if value == self.channel()), ("", source.alone))
        taken = f"{about}every {_cadence_text(native)}" if native else ""
        for note in (self.instrument_note, self.channel_note):
            note.setText(facts(" · ".join(filter(None, (first_up(shows), taken, source.years())))))
            note.setToolTip(" · ".join(filter(None, (line, source.about))))

    # ------------------------------------------------------------ summary
    def found(self):
        """The times of what the archive has for its question, in order; None
        till it has said."""
        if self._found is None or self._found[0] != self._count_key:
            return None
        return self._found[1]

    def estimate(self, found=None):
        """What the form asks for: count, size and time, None where it
        cannot be known (IRIS: one cube per observation). ``found``, the
        times the archive holds, replaces the count worked out from the
        cadence."""
        source = self.source
        start, end = self.range_times() if not self.nearest() else (self.moment(), self.moment())
        window = (end - start).total_seconds() if start and end else None
        native = self.native_seconds()
        cadence = self.cadence_seconds()
        step = max(cadence or 0, native or 0)
        count = size = seconds = None
        if self.nearest():
            count = 1 if window is not None else None
        elif window is not None and window > 0:
            if found is not None:
                count = len(found)
            elif step and source.size_mb is not None:
                count = int(window // step) + 1
        if count is not None and source.size_mb is not None:
            size = count * source.size_mb
            rate = THROUGHPUT_MB_S["jsoc" if self.use_jsoc() else "vso"]
            seconds = size / rate + (JSOC_STAGING_S if self.use_jsoc() else 0)
            if self.calibrate_checkbox.isChecked():
                per_file = source.process_seconds
                if source.instrument == "AIA" and self.psf_checkbox.isChecked():
                    per_file *= 20
                seconds += count * per_file / 2.0  # two at a time
        native_count = native_size = None
        if count is not None and source.size_mb is not None and native and cadence and cadence > native:
            native_count = int(window // native) + 1
            native_size = native_count * source.size_mb
        return dict(
            window=window, count=count, files=count, size_mb=size, seconds=seconds, native=native,
            native_count=native_count, native_size_mb=native_size, start=start, end=end,
        )

    def _show_form(self):
        """What the form says of itself: whose time it has, the cadences, the
        folder and what is done to the images."""
        image = self.image
        self.when_buttons[0].setText(
            NEAREST_TO_IMAGE if image is not None and self.moment() == image.time else "Nearest to a time")
        for note, own, back in (
            (self.at_note, image is not None and self.moment() == image.time, "Back to your image"),
            (self.range_note, image is not None and "range" not in self._by_hand, "Around your image"),
        ):
            if own:
                name = shortened(image.name)
                note.setText(escaped(f"The time of your image, {name}" if note is self.at_note else f"Around your image, {name}"))
            elif image is not None:
                note.setText(link("back", f"{back}, {image.time:%H:%M:%S}"))
            else:
                note.setText(link("flare", "Find a day with a flare"))
        self._show_cadences()
        self.folder_field.show_folder(self.base_dir, self.output_dir()[len(self.base_dir):])
        on = self.calibrate_checkbox.isChecked()
        level = f"level {self.suvi_level()}" if self.source.instrument == "GOES SUVI" else self.source.prepared
        changed = [said for box, default, said in self._options.values() if on and not box.isHidden() and box.isChecked() != default]
        self.processing.set_aside(
            "off" if not on else f"{len(changed)} changes" if len(changed) > 1 else changed[0] if changed else level)
        self.processing_desc.setText(self.source.description_of(self.channel()) if on else "The files stay as the archive sends them")
        for box, *_ in self._options.values():
            box.setEnabled(on)

    def _why_nothing(self, slack=ARCHIVE_SLACK):
        """(why there can be no image in the window, when to look instead or
        None); ("", None) when the archive has to say: also less than
        ``slack`` from the mission's first and last day."""
        start, end = self._asked()
        source = self.source
        if start > datetime.utcnow():
            return IN_FUTURE, None
        if end.date() < source.first - slack:
            other = datetime.combine(source.first + timedelta(days=365), start.time())
            return f"{source.name}'s images begin in {source.first:%Y-%m}", (other, other + (end - start))
        if source.last is not None and start.date() > source.last + slack:
            other = datetime.combine(source.last - timedelta(days=60), start.time())
            return f"{source.name} took its last images on {source.last:%Y-%m-%d}", (other, other + (end - start))
        return "", None

    def _time_problem(self):
        """What is wrong with the time, or ""; its field is marked."""
        if not self.nearest():
            return self._range_problem()
        good = self.moment() is not None
        set_tone(self.at_edit, None if good else "error")
        self._say_how(self.at_note, "" if good else TYPE_A_TIME)
        return "" if good else "The time cannot be read"

    def update_summary(self, *args):
        if self._updating:
            return
        self._show_form()
        if self._phase == "running" or self._show_ended():
            return
        unit = self._unit_said()
        bad = self._time_problem()
        why, self._instead = self._why_nothing() if not bad else ("", None)
        self._put_question(None if bad or why else self._question())
        found = self.found()
        est = self._estimate = self.estimate(found)
        count, size = est["count"], est["size_mb"]

        # the count: the archive's once it has answered, the one the cadence
        # gives until then
        about = ["size varies"] if size is None else [f"about {size_text(1e6 * size)}", roughly(est["seconds"])]
        tone = None
        if bad:
            head, said, tone = counted(1, *unit) if self.nearest() else unit[1].capitalize(), escaped(bad), "warning"
        elif why:
            head, said, tone = f"No {unit[1]}", escaped(why) + self._instead_link(), "warning"
        elif found is not None and not found:
            head, said, tone = f"No {unit[1]}", self._none_text(est), "warning"
        elif count is None:
            head, said = unit[1].capitalize(), escaped(about[0].capitalize())
        else:
            guess = found is None and not self.nearest()
            head = ("≈ " if guess else "") + counted(count, *unit)
            said = escaped(" · ".join(about) + (", by an estimate" if self._failed and guess else ""))
        self._say_count(head, first_up(said), tone, asking=self._asking())
        self._show_details(est, found, bad or why)
        self._show_timeline(est, found, bool(bad or why))

        nothing = bad or why or (f"{first_up(self.archive_name())} has none for this time" if found is not None and not found else "")
        needed = "" if nothing else self._needed()
        self._show_note(est, nothing)
        some = found or self.nearest() and not nothing
        self._offer(f"Download {counted(count, *unit)}" if some and count else "Download",
                    nothing or needed or self._folder_problem(), beside=bool(needed))

    def _unit_said(self):
        """What is counted: of three exposures through a polarizer one image is
        made, unless they are kept as they are."""
        source = self.source
        return self.RESULTS if self.nearest() or source.unit[0] == "sequence" and self.prepares() else source.unit

    def _none_text(self, est):
        """The archive has no image for the time: why, where that is known,
        and what may help."""
        why, self._instead = self._why_nothing(timedelta(0))
        if why:
            return escaped(why) + self._instead_link()
        start, end = self._stretch() if self.nearest() else self.range_times()
        text = f"{first_up(self.archive_name())} has none " + (
            f"on {window_text(start, end)}" if self.nearest() else "in this time range")
        if end > datetime.utcnow() - timedelta(days=3):
            text += ". The newest may not be there yet"
        ways = [link("jsoc", "Ask JSOC")] if self._other_archive() else []
        if not self.nearest() and est["window"] < 86399 and (
                self.source.is_variable(self.channel()) or (est["native"] or 0) > est["window"]):
            ways.append(link("day", "Try the whole day"))
        return escaped(text) + (". " + "\u00a0· ".join(ways) if ways else "")

    def _other_archive(self):
        """Whether JSOC may have what the VSO has not, or does not say."""
        return self.source.route(self.channel()) is None and not self.use_jsoc()

    def _instead_link(self):
        return f". {link('instead', f'Go to {self._instead[0]:%Y-%m-%d}')}" if self._instead else ""

    def _show_details(self, est, found, impossible):
        """When the images were taken, and what they are."""
        source = self.source
        if impossible or found is not None and not found:
            taken = ""
        elif self.nearest():
            taken = self._taken_text()
        else:
            cadence, native = self.cadence_seconds(), est["native"]
            often = f"one every {_cadence_text(cadence)}" if cadence else f"every {source.unit[0]}"
            if found and len(found) > 1:
                gaps = sorted((b - a).total_seconds() for a, b in zip(found, found[1:]))
                often += "" if cadence else f", about {_cadence_text(round(gaps[len(gaps) // 2]))} apart"
                taken = escaped(times_text(found[0], found[-1])) + aside(often)
            elif found:
                taken = f"{found[0]:%Y-%m-%d %H:%M:%S}"
            else:
                often += f", {'usually ' if source.is_variable(self.channel()) else ''}{_cadence_text(native)} apart" if native and not cadence else ""
                taken = escaped(first_up(often))
        self._put("Taken", taken)
        what = source.output if self.prepares() else "FITS, as the archive sends them"
        self._put("Files", "" if impossible or found is not None and not found else escaped(what) + aside(f"from {self.archive_name()}"))
        start, end = self.times()
        if impossible or start is None:
            self._here_key = None
            self._put("Already here", "")
        else:
            near = timedelta(seconds=min((est["native"] or 4) / 2, 30)) if self.nearest() else timedelta(0)
            self._look_in_folder(start - near, end + near)

    def _taken_text(self):
        """When the one image was taken, and how far that is from the moment that
        was asked for."""
        taken, moment = self.taken(), self.moment()
        if taken is None:
            return "" if self._failed else in_colour(f"Asking {self.archive_name()} for the nearest…", theme_manager.palette["text_3"])
        if self._of_observation():
            return escaped(f"The first from {moment:%Y-%m-%d %H:%M:%S} on")
        whose = "your image" if self.image is not None and moment == self.image.time else f"{moment:%H:%M:%S}"
        apart = apart_text((taken - moment).total_seconds(), whose).replace(" ", "\u00a0")  # (never in two lines)
        text = f"{taken:%Y-%m-%d %H:%M:%S}" + aside(apart)
        if self._picked is not None and self._picked == (moment, taken):
            text += aside("") + link("nearest", "Take the nearest")
        return text

    def _show_timeline(self, est, found, impossible):
        """The images across the time; of those round a moment the one that a
        download gets."""
        shown = not impossible and (bool(found) if found is not None else bool(est["count"] and est["native"]))
        shown = shown and not self._of_observation() and not (self._failed and self.nearest())
        self.timeline.setVisible(shown)
        if not shown:
            return
        self.timeline.set_range(*(self._stretch() if self.nearest() else self.range_times()))
        self.timeline.set_mark(self.image.time if self.image is not None else None, "your image")
        if found is None:
            self.timeline.expect(max(self.cadence_seconds() or 0, est["native"]))
        else:
            self.timeline.set_times(found, found.index(self.taken()) if self.nearest() else None)

    def pick(self, number):
        """The image ``number`` of those on the line of time, in the place of the
        nearest."""
        self._picked = self.moment(), self.found()[number]
        self.update_summary()

    def _needed(self):
        """What the form still needs before a download, or ""."""
        missing, begun = self.use_jsoc() and not self._address(), self.email_input.text().strip()
        set_tone(self.email_input, "error" if missing and begun else None)
        return f"The email address for JSOC is {'not complete' if begun else 'missing'}" if missing else ""

    def _show_note(self, est, nothing):
        """What every image would be, or that what is asked cannot be saved."""
        trouble = text = "" if nothing else self._folder_trouble(est["size_mb"])
        if not trouble and self._failed and self._other_archive():
            text = escaped("JSOC has these images, too. ") + link("jsoc", "Ask JSOC")
        elif not trouble and not nothing and est["native_count"]:
            size = size_text(1e6 * est["native_size_mb"]).replace(" ", "\u00a0")  # (never "3.5" / "GB")
            text = escaped(f"Every image, {_cadence_text(est['native'])} apart, would be about "
                           f"{est['native_count']:,} · {size}. ") + link("native", "Use every image")
        self._say_note(text, "warning" if trouble else None)

    def _summary_link(self, target):
        if target == "native":
            self.cadence_combo.setCurrentIndex(0)
            self._cadence_picked(0)
        elif target == "day":
            day = datetime.combine(self.range_times()[0].date(), datetime.min.time())
            self.set_window(day, day + timedelta(days=1) - timedelta(seconds=1))
        elif target == "instead" and self.nearest():
            self._by_hand.add("at")
            self._show_time(self.at_edit, self._instead[0])
            self.update_summary()
        elif target == "instead":
            self.set_window(*self._instead)
        elif target == "back":
            self._by_hand.discard("at" if self.nearest() else "range")
            self._take_image_time()
            self.update_summary()
        elif target == "nearest":
            self._picked = None
            self.update_summary()
        elif target == "jsoc":
            self.archive_block.set_open(True, remember=False)
            self.source_buttons[1].click()
        elif target == "flare":
            self.window().open_solar_activity()
        elif target == "register":
            QDesktopServices.openUrl(QUrl(sdd.JSOC_REGISTER))
        else:
            super()._summary_link(target)

    # ------------------------------------------------------ archive count
    def _stretches(self):
        """Where to look for the image nearest to the moment: (start, end), and
        some twelve times as far where there is none. They begin and end at round
        times, so that another moment close by is no other question."""
        moment = self.moment()
        if self.source.unit[0] == "observation":
            return [(moment, moment + IRIS_WAIT), (moment - timedelta(days=1), moment + timedelta(days=1))]
        near = next((block for block in BLOCKS if block >= 5 * (self.native_seconds() or 60)), BLOCKS[-1])
        far = next((block for block in BLOCKS if block >= 12 * near), BLOCKS[-1])
        stretches = []
        for block in sorted({near, far}):
            begin = EPOCH + (moment - EPOCH) // timedelta(seconds=block) * timedelta(seconds=block)
            stretches.append((begin - timedelta(seconds=block), begin + 2 * timedelta(seconds=block)))
        return stretches

    def _stretch(self):
        return self._stretches()[self._further]

    def _question(self):
        """What decides which images the archive returns, as a string; None
        while the time is none."""
        if not self.nearest():
            start, end = self.range_times()
            return None if start is None or end is None or end <= start else self._key(start, end)
        if self.moment() is None:
            return None
        first = self._key(*self._stretches()[0])
        if first != self._first_question:
            self._first_question, self._further = first, 0
        return self._key(*self._stretch())

    def _key(self, start, end):
        function, kwargs = download_request(self._parameters(start, end, self.cadence_seconds()))
        for name in ("output_dir", "skip_calibration", "keep_originals", "apply_psf", "apply_degradation", "apply_exposure_norm", "email"):
            kwargs.pop(name, None)
        return json.dumps([function, kwargs], sort_keys=True, default=str)

    def _put_question(self, key):
        super()._put_question(key)
        if self._found is None and key in self._answers:
            self._found = key, self._answers[key]
            self._count_timer.stop()

    def ask_again(self):
        self._answers.pop(self._count_key, None)
        super().ask_again()

    def look_again(self):
        if self._count_key not in self._answers:
            super().look_again()

    def _ask_archive(self):
        key = self._count_key
        if key is None or self._found is not None or not self.isVisible():
            return
        self._stop_count()
        asked = self._stretch() if self.nearest() else self.range_times()
        self._count_worker = ArchiveCount(key, self._parameters(*asked, self.cadence_seconds()))
        self._count_worker.answered.connect(self._archive_answered)
        self._count_worker.start()

    def _archive_answered(self, key, times):
        """``times`` (ISO) of the images the archive has, None when it did not
        answer."""
        if key != self._count_key:
            return
        further = times is not None and not times and self.nearest() and self._further + 1 < len(self._stretches())
        if times is None:
            self._not_answered(key, self.archive_name(), getattr(self._count_worker, "failure", ""))
        elif further:
            self._further += 1
        else:
            # (read once: a week of AIA is 50,000 images, and every change of the form asks for them)
            self._found, self._found_at = (key, sorted(map(datetime.fromisoformat, times))), time.time()
            if times and self._asked()[1] < datetime.utcnow() - timedelta(days=2):  # (nothing is added there any more)
                self._answers[key] = self._found[1]
        self.update_summary()
        if further:
            self._ask_archive()
        self._go_on_if_known()

    def _stop_count(self):
        super()._stop_count()
        if self._count_worker is not None:
            self._count_worker.stop()
            abandon(self._count_worker)  # it ends once its process has
            self._count_worker = None

    def _waits(self):
        return "Looking for the nearest image" if self.nearest() and self.taken() is None else ""

    # ----------------------------------------------------------- download
    def get_download_parameters(self) -> dict:
        """What the download needs, from the form."""
        return self._parameters(*self.times(), IRIS_WAIT.total_seconds() * 2 if self._one_exposure() else self.cadence_seconds())

    def _one_exposure(self):
        """Of an observation of IRIS only one image is asked for."""
        return self.source.unit[0] == "observation" and self.nearest()

    def _parameters(self, start, end, sample):
        source = self.source
        use_fido = not self.use_jsoc()
        params = {
            "instrument": source.instrument,
            "start_time": start.strftime("%Y.%m.%d %H:%M:%S"),
            "end_time": end.strftime("%Y.%m.%d %H:%M:%S"),
            "output_dir": self.output_dir(),
            "use_fido": use_fido,
            "email": self.email_input.text().strip() if not use_fido else None,
            "sample": sample,
            "skip_calibration": not self.prepares(),
            "keep_originals": self.keep_originals_checkbox.isChecked(),
            "apply_psf": self.psf_checkbox.isChecked(),
            "apply_degradation": self.degradation_checkbox.isChecked(),
            "apply_exposure_norm": self.exposure_norm_checkbox.isChecked(),
        }
        params.update(source.params)
        if source.channels:
            params[source.channel_param] = self.channel()
        if source.instrument == "GOES SUVI":
            params["level"] = self.suvi_level()
        return params

    def _make_worker(self, params):
        worker = DownloadWorker(params)
        worker.progress.connect(self.update_progress)
        worker.done.connect(self.download_finished)
        worker.error.connect(self.download_error)
        return worker

    def _begin(self):
        self._arrived = 0  # files that were here before the last try
        self._transferred = False  # whether all that the archive sends is here
        self._lost = self._unprepared = 0  # files that did not arrive, that could not be prepared
        self._why_lost = []
        self._warnings = Counter()  # what else went wrong, and how often

    def _progress_facts(self):
        size_mb = self._fetched * (self.source.size_mb or 0)
        facts = [f"about {size_text(1e6 * size_mb)}"] if size_mb else []
        prepared = self._processed - self._unprepared
        if self.calibrate_checkbox.isChecked() and prepared:
            facts.append(f"{prepared:,} prepared")
        return facts

    def _making(self):
        return "Preparing the images" if self.prepares() else ""

    def update_progress(self, message):
        """A status line from the download: read for its figures, then
        logged, newest on top."""
        if message.startswith("Waiting for the JSOC export"):
            self._waiting_for = "JSOC is making the files ready…"
        m = re.match(r"Found (\d+) files?", message)
        if m:
            self._total = int(m.group(1))
            self._waiting_for = ""
        m = re.match(r"Retrying \d+ failed downloads? .*; (\d+) files? (?:is|are) here", message)
        if m:
            self._arrived = int(m.group(1))
        if self._transferred and re.match(r"(Downloading|Arriving): \d", message):
            return  # (of a table that the calibration gets, not of an image)
        m = re.match(r"Downloading: (\d+)/(\d+) files", message)
        if m:  # the progress bars are figures, not log lines (another try counts from 0)
            self._fetched, self._total = self._arrived + int(m.group(1)), self._arrived + int(m.group(2))
            self._render_progress()
            return
        m = re.match(r"Arriving: (\d+)/(\d+) bytes", message)
        if m:
            self.update_coming(int(m.group(1)), int(m.group(2)))
            return
        m = re.match(r"Successfully downloaded (\d+) files?", message)
        if m:
            self._fetched, self._transferred = int(m.group(1)), True
        whole, status = message, ""
        m = re.match(r"\[(\d+)/\d+\] ", message)
        if m:  # one of the files is done with
            self._processed = int(m.group(1))
        m = re.match(r"\[\d+/\d+\] Processed .+? -> (.+)", message)
        if m:
            message, status = m.group(1).split(", ")[0], "prepared"
        m = re.match(r"\[\d+/\d+\] Warning: could not process (.+?): (.*)", message)
        if m:
            self._unprepared += 1
            message, status = f"{m.group(1)}: {m.group(2)}", "not prepared"
        self._note_trouble(whole)
        self._render_progress()
        self._log(message.replace("...", "…"), status, whole=whole)  # (the terminal's dots: as elsewhere in the window)

    def _note_trouble(self, message):
        """What a line of the download says went wrong, for its end."""
        m = re.match(r"WARNING: (\d+) files? failed to download", message)
        if m:
            self._lost, self._transferred = int(m.group(1)), True
        elif "DISABLED (aiapy" in message:
            self._warnings["aiapy is not installed: the images are as downloaded (pip install aiapy)"] += 1
        elif re.match(r"(- )?Warning: ", message):  # (without the file it is about: they are counted)
            said = re.sub(r"^(\S+\.f(it|t)s\S*:? )+", "", message.split("Warning: ", 1)[1])
            self._warnings[first_up(said)] += 1
        elif message.startswith("- ") and self._lost:  # (the lines after the count)
            self._why_lost.append(message[2:])

    def _trouble(self):
        """What went wrong in a download that has ended, in sentences."""
        said = []
        if self._lost:
            reasons = self._why_lost
            if len(reasons) == 1:  # (it is that of all of them)
                reasons = [re.sub(r" \(\d+ files\)$", "", reasons[0])]
            why = f" ({'; '.join(reasons)})" if reasons else ""
            said.append(f"{counted(self._lost, 'file')} did not arrive{why}")
        if self._unprepared:
            said.append(f"{counted(self._unprepared, 'file')} could not be prepared: kept as downloaded")
        for text, n in self._warnings.most_common(2):
            said.append(text + (f" ({n} times)" if n > 1 else ""))
        if len(self._warnings) > 2:
            said.append("More warnings in the log")
        return ". ".join(said)

    def download_finished(self, files):
        files = sorted(files)  # (as the viewer steps through the folder)
        trouble = self._trouble()
        if not files:
            self._nothing_came(self._none_text(self._estimate))
            return
        self._fetched = max(self._fetched, len(files))
        if self.calibrate_checkbox.isChecked():
            self._processed = max(self._processed, len(files))
        self._succeeded(files, trouble)

    # --------------------------------------------------- in the main window
    def _show_in_viewer(self, path):
        """In a tab of its own. Where it is of another instrument than the image it
        was got for, the main window offers there to put it on that one."""
        from ..core.put_it import is_of_another  # (of the main window: there is one)

        there = self._pane_of(path)
        if there is not None:  # (not once more)
            self._bring_up(there)
            return
        mine = self._my_pane()
        if mine is not None and is_of_another(mine, path):
            self.viewer.open_path(path, tab=mine, chosen=True)
            self.together_label.hide()
        else:
            self.viewer.open_path(path, new_tab=True)
        self.viewer.raise_()

    def _pane_of(self, path):
        """The pane of the main window that has the file ``path``, None if none."""
        panes = self.viewer.all_panes() if hasattr(self.viewer, "all_panes") else ()
        return next((pane for pane in panes if pane.current_image_data is not None and pane.source_path() == path), None)

    def _my_pane(self):
        """That of the image which data is got for, None if it is not open."""
        return self._pane_of(self.image.path) if self.image is not None else None

    def _bring_up(self, pane):
        pane.page.set_active_pane(pane)
        self.viewer.tab_widget.setCurrentWidget(pane.page)
        bring_forward(self.viewer, stays=True)

    def _together(self):
        """An image of the Sun belongs with a radio image, and one of the corona
        with one of the disk: they can be one picture."""
        pane = self._my_pane()
        kind = pane.image_kind() if pane is not None else ""
        if not kind or kind == ("corona" if self.source.name.split()[-1] in ("LASCO", "COR1", "COR2") else "euv"):
            return ""
        which = "it" if len(self.files) == 1 else "the nearest one"
        return link("together", f"Put {which} on top of your {'radio ' if kind == 'radio' else ''}image") + escaped(
            f", {shortened(self.image.name)}")

    def _show_together(self):
        pane = self._my_pane()
        if pane is not None and self.files:
            self._bring_up(pane)
            pane.put_on_top(self._nearest_to_image(self.files))


if __name__ == "__main__":
    show_get_data(IMAGES)
