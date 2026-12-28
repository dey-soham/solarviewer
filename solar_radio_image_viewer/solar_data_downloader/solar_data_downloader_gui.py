#!/usr/bin/env python3
"""
The Solar Data Downloader window. The left column holds the decisions in the
order they are made (instrument, time range, where to save, processing); the
right column says what those decisions will get, as the archive answers, and
turns into progress and a log once the download runs (ui.download_window has
what this window shares with the radio one). The download itself and the
preparation of the files are solar_data_downloader's; this module only drives
them.
"""

import os
import re
import signal
import subprocess
import sys
import time
from collections import Counter
from datetime import date, datetime, timedelta
from glob import escape, glob

try:
    from PyQt5.QtCore import QRect, Qt, QThread, QSize, QUrl, pyqtSignal
    from PyQt5.QtGui import QColor, QDesktopServices, QFontMetrics, QIcon, QPainter, QPixmap
    from PyQt5.QtWidgets import (
        QApplication,
        QCheckBox,
        QHBoxLayout,
        QLineEdit,
        QSizePolicy,
        QVBoxLayout,
        QWidget,
    )
except ImportError:
    print("Error: PyQt5 is required. Please install it with:")
    print("  pip install PyQt5")
    sys.exit(1)

from . import solar_data_downloader as sdd  # the backend; the worker names its functions
from ..ui.download_parts import (
    SteadyCombo,
    _duration_text,
    _escape,
    _label,
    _muted,
    _segments,
    _short_home,
    _size_text,
    _switch,
    abandon,
)
from ..ui.download_window import (
    CANCELLED,
    IN_FUTURE,
    DownloadWindow,
    LinkText,
    facts,
    link,
    plural,
    show_downloader,
    window_text,
)
from ..ui.styles import FONT_CAPTION, SPACE_L, SPACE_M, SPACE_S, set_tone, text_font, theme_manager
from ..ui.widgets import kicker, kicker_row
from ..utils.whole_files import UNFINISHED

try:
    import sunpy  # noqa: F401 (availability check)
    import drms  # noqa: F401 (availability check)
    import astropy  # noqa: F401 (availability check)
except ImportError as e:  # the viewer's menu says so; it must not end the viewer
    raise ImportError(
        f"Missing required package: {e.name}. Install with: pip install sunpy drms astropy "
        "(and aiapy for AIA level 1.5)"
    ) from e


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

# The cadence segments: label, seconds (None = every image the archive has)
CADENCE_SEGMENTS = [("Every image", None), ("1 min", 60), ("5 min", 300), ("15 min", 900), ("1 h", 3600)]
CADENCE_VALUES = [seconds for _, seconds in CADENCE_SEGMENTS]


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
        name=None,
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
        self.about = about  # what its images show
        self.channels = list(channels)  # (label, value, ion or note)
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
        return f"{self.first:%Y-%m} to " + (f"{self.last:%Y-%m}" if self.last else "now")


# The main ion of each EUV/UV passband and the temperature it shows
# (Lemen et al. 2012, Table 1; 195 and 284 Å from the EIT and EUVI papers)
EUV_IONS = {
    "94": "Fe XVIII · 6.3 MK",
    "131": "Fe VIII, XXI · 0.4, 10 MK",
    "171": "Fe IX · 0.6 MK",
    "193": "Fe XII, XXIV · 1.6, 20 MK",
    "195": "Fe XII · 1.6 MK",
    "211": "Fe XIV · 2 MK",
    "284": "Fe XV · 2 MK",
    "304": "He II · 0.05 MK",
    "335": "Fe XVI · 2.5 MK",
    "1600": "C IV + continuum · 0.1 MK",
    "1700": "continuum · 5000 K",
    "4500": "continuum · 5000 K",
}


def _wavelengths(*values):
    return [(f"{v} Å", v, EUV_IONS.get(v, "")) for v in values]


def _stereo(craft, detector):
    label = f"STEREO-{craft} · {detector}"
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
            about="The disk and low corona, 1.6″ per pixel",
            channels=_wavelengths("171", "195", "284", "304"),
            # as in 2024 (A) and 2012 (B); the programme changed many times
            native={"171": 150, "195": 150, "284": 600, "304": 150} if craft == "A" else {"171": 7200, "195": 300, "284": 7200, "304": 600},
            size_mb=8.4,
            prepared="level 1",
            description="On-board processing undone · bias, filter and flat corrected · counts/s · north up · the cadence changed over the mission",
            output="Level 1 FITS, counts/s",
            process_seconds=2.0,
            variable=True,
        )
    field = "1.4 to 4 R☉" if detector == "COR1" else "2.5 to 15 R☉"
    return Source(
        label,
        "STEREO",
        f"{detector.lower()}_{craft.lower()}",
        **common,
        about=f"The white-light corona, {field}",
        native=300 if detector == "COR1" else 900,
        size_mb=6.3,
        prepared="level 1",
        description="Three polarizer images → total brightness (SECCHI level 1) · north up · monthly background in a second HDU",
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
        about="The whole disk and low corona, 0.6″ per pixel",
        channels=_wavelengths("94", "131", "171", "193", "211", "304", "335", "1600", "1700", "4500"),
        default_channel="171",
        native={**{w: 12 for w in ("94", "131", "171", "193", "211", "304", "335")}, "1600": 24, "1700": 24, "4500": 3600},
        size_mb=12,
        prepared="AIA level 1.5",
        description="Pointing update · registration (north up, 0.6″/px, Sun-centred) · degradation correction · counts/s",
        output="Level 1.5 FITS, ready to open",
        default_cadence=300,
        process_seconds=3.0,
    ),
    Source(
        "SDO · HMI",
        "HMI",
        "hmi",
        first=date(2010, 5, 1),
        about="The whole disk in Fe I 6173 Å, 0.5″ per pixel",
        channels=[
            ("Magnetogram", "M_45s", "45 s"),
            ("Continuum", "Ic_45s", "45 s"),
            ("Doppler velocity", "V_45s", "45 s"),
            ("Magnetogram", "M_720s", "720 s · JSOC"),
            ("Continuum", "Ic_720s", "720 s · JSOC"),
            ("Continuum, no limb darkening", "Ic_noLimbDark_720s", "720 s · JSOC"),
            ("Doppler velocity", "V_720s", "720 s · JSOC"),
        ],
        channel_param="series",
        channel_name="Series",
        native={"M_45s": 45, "Ic_45s": 45, "V_45s": 45, "M_720s": 720, "Ic_720s": 720, "Ic_noLimbDark_720s": 720, "V_720s": 720},
        routes={series: "jsoc" for series in ("M_720s", "Ic_720s", "Ic_noLimbDark_720s", "V_720s")},
        size_mb=16,
        prepared="north up",
        description="Turned north up and Sun-centred · pixels and values as observed (0.504″)",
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
        about="Slit-jaw images of the small field IRIS pointed at, 0.17″ per pixel",
        channels=[("1330 Å", "1330", "C II"), ("1400 Å", "1400", "Si IV"), ("2796 Å", "2796", "Mg II k"), ("2832 Å", "2832", "Mg II wing"), ("All channels", None, "")],
        size_mb=None,
        prepared="one file per exposure",
        description="One file per exposure · its own time and pointing · counts/s · north up",
        output="One FITS per exposure",
        unit=("observation", "observations"),
    ),
    Source(
        "SOHO · EIT",
        "SOHO",
        "eit",
        first=date(1996, 1, 15),
        about="The whole disk and low corona, 2.6″ per pixel",
        channels=_wavelengths("171", "195", "284", "304"),
        default_channel="195",
        # 195 Å every 12 min (CME watch) until mid-2010, four a day in the
        # other channels; two a day in each after that
        native={"171": 21600, "195": 720, "284": 21600, "304": 21600},
        changed={channel: (date(2010, 8, 1), 43200) for channel in ("171", "195", "284", "304")},
        size_mb=2.1,
        prepared="level 1",
        description="Level 1 where SDAC has it (dark, flat, grid, degradation, exposure) · north up",
        output="Level 1 FITS, ready to open",
        params={"soho_instrument": "EIT"},
        variable=True,
    ),
    Source(
        "SOHO · LASCO",
        "SOHO",
        "lasco",
        first=date(1996, 1, 15),
        about="The white-light corona, 1.5 to 30 R☉",
        channels=[("C2", "C2", "1.5–6 R☉"), ("C3", "C3", "3.7–30 R☉")],
        channel_param="detector",
        channel_name="Detector",
        native={"C2": 720, "C3": 720},
        size_mb=2.1,
        prepared="level 1",
        description="Calibrated to mean solar brightness (NRL level 1) · distortion removed · north up · F corona background in a second HDU",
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
        about="The whole disk in Ni I 6768 Å, 2″ per pixel",
        channels=[
            ("Magnetogram", "M_96m", "96 min · JSOC"),
            ("Continuum", "Ic_6h", "6 h · JSOC"),
            ("Magnetogram", "magnetogram", "1 min where taken · VSO"),
            ("Continuum", "continuum", "12 min where taken · VSO"),
        ],
        channel_param="physobs",
        channel_name="Product",
        native={"M_96m": 5760, "Ic_6h": 21600, "magnetogram": 60, "continuum": 720},
        size_mb=2.1,
        prepared="north up",
        description={
            "M_96m": "Level 1.8.2 magnetograms · turned north up and Sun-centred",
            "Ic_6h": "Intensity images · turned north up and Sun-centred",
            None: "Turned north up and Sun-centred · the VSO is searched hour by hour, so long windows take a while",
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
        about="The disk and corona to 1.6 R☉, 2.5″ per pixel",
        channels=_wavelengths("94", "131", "171", "195", "284", "304"),
        default_channel="171",
        native=240,
        size_mb=6.3,
        prepared="level 2 composites",
        description="Image into the primary HDU · level 1b exposures turned north up",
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
    #     channels=[("Synoptic magnetogram", "LOS_magnetic_field", "Carrington map · Gauss · hourly")],
    #     channel_param="physobs",
    #     channel_name="Product",
    #     native=3600,
    #     size_mb=0.2,
    #     prepared="as sent",
    #     description="Carrington maps of the line-of-sight field, already in Gauss · kept as the archive sends them · NSO's server is not always reachable",
    #     output="Synoptic FITS, Gauss, as the archive sends them",
    # ),
]
# Seconds between SUVI images from one satellite: level 2 composites, and the
# level 1b exposures of each channel (on average; they come in pairs)
SUVI_NATIVE = {"2": 240, "1b": {"94": 40, "131": 80, "171": 120, "195": 35, "284": 120, "304": 60}}
COUNT_TIMEOUT_S = 600  # an MDI day is searched hour by hour
THROUGHPUT_MB_S = {"vso": 1.5, "jsoc": 4.0}
JSOC_STAGING_S = 60
FOUND_FORMAT = "%Y-%m-%dT%H:%M:%S"  # of the times the archive's answer lists
SETTINGS_GROUP = "SolarDownloader"
# The missions' first and last days are not to the day those of the archive:
# this near to them it is asked all the same
ARCHIVE_SLACK = timedelta(days=90)


# Runs one downloader function in a separate process: argv[1] is the folder
# holding the package, argv[2] the JSON request from _download_request. Its
# last line is what came of it: the files, or why there are none
_DOWNLOAD_SCRIPT = """
import json, sys
sys.path.insert(0, sys.argv[1])
from solar_radio_image_viewer.solar_data_downloader import solar_data_downloader as sdd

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


def _result_line(line):
    """("files" or "failure", what it says) of the last line of
    _DOWNLOAD_SCRIPT, (None, None) of any other line."""
    import json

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
        import json
        import queue
        import threading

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
            function, kwargs = self._download_request()
            request = json.dumps({"function": function, "kwargs": kwargs})
            self.progress.emit("Starting the download…")
            process = subprocess.Popen(
                [sys.executable, "-u", "-c", _DOWNLOAD_SCRIPT, _package_parent(), request],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                bufsize=0,
                cwd=_launch_cwd(),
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
            last_progress_update = time.time()
            last_stderr = ""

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
                    self.progress.emit("No data found for this query")
                elif line and not set(line) <= set("=-") and "`.errors`" not in line:  # (parfive's count: ours follows)
                    self.progress.emit(line)

            def stderr_line(line):
                """A parfive progress update (lines end in \\r or \\n)."""
                nonlocal last_progress_update, last_stderr
                clean_line = re.sub(r"\x1b\[[0-9;]*m", "", line).strip()
                if clean_line.startswith("Warning: "):  # the calibrations say theirs here
                    self.progress.emit(clean_line)
                    return
                if clean_line and "%" not in clean_line:
                    last_stderr = clean_line
                current_time = time.time()
                if current_time - last_progress_update <= 0.5:
                    return
                match = re.search(r"Files Downloaded:\s*(\d+)%.*?(\d+)/(\d+)", clean_line)
                if "Files Downloaded:" in clean_line and match:
                    pct, completed, total = match.groups()
                    self.progress.emit(f"Downloading: {completed}/{total} files ({pct}%)")
                    last_progress_update = current_time
                    return
                match = re.search(r"(\d+)%", clean_line)
                if match:
                    self.progress.emit(f"Downloading... {match.group(1)}%")
                    last_progress_update = current_time

            open_pipes = 2
            while open_pipes:
                if self._cancelled:
                    _stop_process(process)
                    self._remove_unfinished()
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
                self._remove_unfinished()
                if failure is None and process.returncode < 0:  # out of memory, mostly
                    failure = f"The download was ended by the system ({signal.Signals(-process.returncode).name})"
                self.error.emit(failure or stderr_buffer.strip() or last_stderr or "The download ended without saying why")
                return

            self.progress.emit(f"Download complete: {len(files)} files")
            self.done.emit(files)

        except Exception as e:
            if process is not None:
                _stop_process(process)
                self._remove_unfinished()
            self.error.emit(str(e))

    def _download_request(self):
        return download_request(self.params)

    def _remove_unfinished(self):
        """A process ended while it wrote an image has left its half."""
        folder = self.params.get("output_dir")
        for path in glob(os.path.join(escape(folder), f"*{UNFINISHED}*")) if folder else ():
            try:
                os.remove(path)
            except OSError:
                pass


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


def _launch_cwd():
    return os.getcwd() if os.access(os.getcwd(), os.W_OK) else os.path.expanduser("~")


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
        import json

        times = None
        try:
            function, kwargs = download_request(self.params)
            request = json.dumps({"function": function, "kwargs": dict(kwargs, dry_run=True)})
            self.process = subprocess.Popen(
                [sys.executable, "-u", "-c", _DOWNLOAD_SCRIPT, _package_parent(), request],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                cwd=_launch_cwd(),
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


def _first_up(text):
    return text[:1].upper() + text[1:]


class TimesFound(QWidget):
    """The times of the images found, in columns: as many as its room holds,
    and how many more there are."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.times = []
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._font = text_font(FONT_CAPTION)

    def show_times(self, times):
        self.times = list(times)
        self.update()

    def cells(self):
        """[(text, rect)] that fit."""
        if not self.times:
            return []
        metrics = QFontMetrics(self._font)
        form = "%H:%M:%S" if self.times[0].date() == self.times[-1].date() else "%m-%d %H:%M:%S"
        step, line = metrics.horizontalAdvance(self.times[0].strftime(form)) + SPACE_M, metrics.lineSpacing() + 2
        columns = max((self.width() + SPACE_M) // step, 1)
        room = columns * (self.height() // line)
        texts = [t.strftime(form) for t in self.times[:room]]
        if room and len(self.times) > room:
            texts[-1] = f"+ {len(self.times) - room + 1:,}"
        return [(text, QRect(i % columns * step, i // columns * line, step, line)) for i, text in enumerate(texts)]

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setFont(self._font)
        painter.setPen(QColor(theme_manager.palette["text_3"]))
        for text, rect in self.cells():
            painter.drawText(rect, Qt.AlignLeft | Qt.AlignVCenter, text)
        painter.end()


# ------------------------------------------------------------------- dialog
class SolarDataViewerGUI(DownloadWindow):
    """The Solar Data Downloader window."""

    SETTINGS_GROUP = SETTINGS_GROUP
    OPENS_IN = "SolarViewer"
    OPEN_TEXT = "Open in SolarViewer"
    OPEN_TIP = "Show the first image in a tab of its own;\nthe keys ] and [ step through the others"
    RESULTS = ("image", "images")
    SUMMARY_ROWS = ("Instrument", "Time range", "Cadence", "Output")
    PATTERNS = ("*.fits", "*.fts")
    STOP_WAIT_MS = 2000  # (it ends the download process on its way out)

    def __init__(self, parent=None, initial_datetime=None):
        super().__init__("Download solar data", parent if hasattr(parent, "open_path") else None, initial_datetime)
        self._chosen = {}  # source slug -> {"channel", "cadence", "archive"} as last chosen
        self._instead = None  # a window that has images, where the form's can have none
        self._begin()
        self._assemble()
        self.choose_source(self._setting("instrument", SOURCES[0].slug))
        self._ready()

    # ------------------------------------------------------------ the form
    def _build_form(self):
        self.form = QWidget()
        layout = QVBoxLayout(self.form)
        layout.setContentsMargins(SPACE_L, SPACE_L, SPACE_L, SPACE_L)
        layout.setSpacing(SPACE_L)

        # Instrument: its channel, and the archive the images come from
        block = QVBoxLayout()
        block.setSpacing(SPACE_S)
        block.addWidget(kicker("Instrument"))
        row = QHBoxLayout()
        row.setSpacing(SPACE_S)
        self.instrument_combo = SteadyCombo("Instrument")
        for i, source in enumerate(SOURCES):
            years = f" · {source.first.year}–{source.last.year}" if source.last else ""
            self.instrument_combo.addItem(source.label + years)
            self.instrument_combo.setItemData(i, f"{source.about} · {source.years()}", Qt.ToolTipRole)
        self.instrument_combo.setMaxVisibleItems(len(SOURCES))
        self.instrument_combo.setToolTip("The instrument the images come from")
        self.instrument_combo.currentIndexChanged.connect(self.on_instrument_changed)
        row.addWidget(self.instrument_combo, 1)
        self.channel_combo = SteadyCombo("Channel")
        self.channel_combo.setIconSize(QSize(10, 10))
        self.channel_combo.setMaxVisibleItems(12)
        self.channel_combo.currentIndexChanged.connect(self.on_channel_changed)
        row.addWidget(self.channel_combo, 1)
        block.addLayout(row)
        self.instrument_note = _label("", "Meta")
        self.instrument_note.setWordWrap(True)
        block.addWidget(self.instrument_note)
        row = QHBoxLayout()
        row.setSpacing(SPACE_S)
        row.addWidget(self._row_name("Archive"))
        self.source_group, self.source_buttons = _segments(["VSO", "JSOC export"])
        self.source_buttons[0].setChecked(True)
        for button in self.source_buttons:
            button.clicked.connect(lambda _=False, b=button: self._pick(self.source_buttons, b, self._archive_picked))
        row.addWidget(self.source_group)
        self.level_group, self.level_buttons = _segments(["Level 2", "Level 1b"])  # (of SUVI, which has one archive)
        self.level_buttons[1 if self._setting("suvi_level", "2") == "1b" else 0].setChecked(True)
        self.level_buttons[0].setToolTip("Composites of several exposures, one every 4 min")
        self.level_buttons[1].setToolTip("The single exposures, short and long")
        for button in self.level_buttons:
            button.clicked.connect(lambda _=False, b=button: self._pick(self.level_buttons, b, self.on_channel_changed))
        row.addWidget(self.level_group)
        self.source_hint = _label("", "Hint")
        # (the row keeps its height when the VSO/JSOC choice is hidden, so
        # the form below does not move with the instrument)
        self.source_hint.setMinimumHeight(self.source_group.sizeHint().height())
        row.addWidget(self.source_hint)
        self.email_input = QLineEdit(self._setting("email", ""))
        self.email_input.setPlaceholderText("email registered at JSOC")
        self.email_input.setToolTip(f"JSOC exports only for addresses registered at\n{sdd.JSOC_REGISTER}\nKept in this computer's settings")
        self.email_input.setAccessibleName("Email address registered at JSOC")
        self.email_input.textChanged.connect(self.update_summary)
        self.email_input.hide()
        row.addWidget(self.email_input, 1)
        row.addStretch()
        block.addLayout(row)
        layout.addLayout(block)

        # Time range
        block = QVBoxLayout()
        block.setSpacing(SPACE_S)
        head, _ = kicker_row("Time range", "UTC")
        block.addWidget(head)
        half = timedelta(minutes=30)
        if self.initial_datetime is not None:  # around the image's time
            middle = self.initial_datetime.replace(microsecond=0)
        else:  # yesterday: the archives hold nothing yet for the hour to come
            middle = datetime.utcnow().replace(minute=0, second=0, microsecond=0) - timedelta(days=1) + half
        block.addLayout(self._time_fields(middle - half, middle + half))
        row = QHBoxLayout()
        row.setSpacing(SPACE_S)
        row.addWidget(self._row_name("Cadence"))
        self.cadence_group, self.cadence_buttons = _segments([text for text, _ in CADENCE_SEGMENTS])
        for button in self.cadence_buttons:
            button.clicked.connect(lambda _=False, b=button: self._pick(self.cadence_buttons, b, self._cadence_picked))
        row.addWidget(self.cadence_group)
        row.addStretch()
        block.addLayout(row)
        layout.addLayout(block)

        # Save to
        block = QVBoxLayout()
        block.setSpacing(SPACE_S)
        block.addWidget(kicker("Save to"))
        block.addLayout(self._folder_row())
        layout.addLayout(block)

        # Processing (hidden for the sources whose files are kept as sent)
        self.processing_group = QWidget()
        block = QVBoxLayout(self.processing_group)
        block.setContentsMargins(0, 0, 0, 0)
        block.setSpacing(SPACE_S)
        block.addWidget(kicker("Processing"))
        self.calibrate_checkbox = _switch(self._setting("prepare", True))
        self.calibrate_checkbox.setAccessibleName("Prepare for SolarViewer")
        self.calibrate_checkbox.setToolTip("Off: the files stay as the archive sends them")
        self.calibrate_checkbox.toggled.connect(self.on_calibration_changed)
        block.addWidget(self._processing_card(self.calibrate_checkbox))
        self.processing_title.setToolTip(self.calibrate_checkbox.toolTip())
        self.psf_checkbox = QCheckBox("PSF deconvolution")
        self.psf_checkbox.setToolTip("Sharpen with the instrument's point spread function.\nSlow: about a minute per image")
        self.degradation_checkbox = QCheckBox("Degradation correction")
        self.degradation_checkbox.setToolTip("Make up for the channel's loss of sensitivity since launch")
        self.exposure_norm_checkbox = QCheckBox("Normalize to counts/s")
        self.exposure_norm_checkbox.setToolTip("Divide by the exposure time, so that images compare")
        self.keep_originals_checkbox = QCheckBox("Keep downloaded files")
        self.keep_originals_checkbox.setToolTip("Leave the files as the archive sent them next to the prepared ones")
        self._options = {
            "psf": (self.psf_checkbox, False), "degradation": (self.degradation_checkbox, True),
            "exposure": (self.exposure_norm_checkbox, True), "keep_originals": (self.keep_originals_checkbox, False),
        }
        for i, (key, (box, default)) in enumerate(self._options.items()):
            box.setObjectName("SmallCheck")
            box.setChecked(self._setting(key, default))
            box.toggled.connect(self.update_summary)
            self.options_grid.addWidget(box, i // 2, i % 2)
        layout.addWidget(self.processing_group)
        layout.addStretch()
        return self.form

    @staticmethod
    def _row_name(text):
        label = _label(text, "Label")
        label.setFixedWidth(60)
        return label

    # ------------------------------------------------------ the side column
    def _build_summary(self):
        page, layout = self._summary_head()
        layout.addWidget(self._timeline_box())
        self.times_view = TimesFound()
        layout.addWidget(self.times_view, 1)
        self.note_label = LinkText("Meta")
        self.note_label.linkActivated.connect(self._summary_link)
        layout.addWidget(self.note_label)
        return page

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
        return self.channel_combo.currentData() if self.channel_combo.count() else None

    def cadence_seconds(self):
        for button, seconds in zip(self.cadence_buttons, CADENCE_VALUES):
            if button.isChecked():
                return seconds
        return None

    def suvi_level(self):
        return "2" if self.level_buttons[0].isChecked() else "1b"

    def native_seconds(self):
        if self.source.instrument == "GOES SUVI":
            native = SUVI_NATIVE[self.suvi_level()]
            return native.get(str(self.channel())) if isinstance(native, dict) else native
        start = self.times()[0]
        return self.source.native_seconds(self.channel(), start.date() if start else None)

    def use_jsoc(self):
        route = self.source.route(self.channel())
        return route == "jsoc" or (route is None and self.source_buttons[1].isChecked())

    def archive_name(self):
        return "JSOC" if self.use_jsoc() else ("NOAA" if self.source.instrument == "GOES SUVI" else "the VSO")

    def times(self):
        """(start, end) as datetimes, None where a field does not parse."""
        return self.range_times()

    def output_dir(self):
        """The folder for this download: base / date / instrument_channel."""
        start, _ = self.times()
        date = (start or datetime.utcnow()).strftime("%Y-%m-%d")
        channel = self.channel()
        slug = self.source.slug + (f"_{channel}".lower() if channel else "")
        if self.source.instrument == "GOES SUVI":
            slug += f"_l{self.suvi_level()}"
        return os.path.join(self.base_dir, date, slug)

    def request_name(self):
        """What is downloaded, in a few words: "AIA 171 Å"."""
        channel = self.channel_combo.currentText().split(" · ")[0] if self.source.channels else ""
        if channel[1:2].islower():  # (a word, "Magnetogram", not a name like C2)
            channel = channel[0].lower() + channel[1:]
        return f"{self.source.name} {channel}".strip()

    def kept_settings(self):
        values = {
            "instrument": self.source.slug, "prepare": self.calibrate_checkbox.isChecked(),
            "suvi_level": self.suvi_level(), "email": self.email_input.text().strip(),
        }
        values.update({key: box.isChecked() for key, (box, _) in self._options.items()})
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

    # ------------------------------------------------------------- events
    def on_instrument_changed(self, index):
        source = self.source
        self._updating = True
        self.channel_combo.clear()
        for label, value, note in source.channels:
            text = f"{label} · {note}" if note else label
            color = CHANNEL_COLORS.get(str(value))
            if color:
                self.channel_combo.addItem(_dot_icon(color), text, value)
            else:
                self.channel_combo.addItem(text, value)
        self.channel_combo.setVisible(bool(source.channels))
        self.channel_combo.setToolTip(source.channel_name)
        wanted = self._remembered("channel") or source.default_channel
        values = [str(value) for _, value, _ in source.channels]
        self.channel_combo.setCurrentIndex(values.index(wanted) if wanted in values else (0 if values else -1))
        self.level_group.setVisible(source.instrument == "GOES SUVI")
        self.processing_group.setVisible(source.instrument not in UNPREPARED_INSTRUMENTS)
        # the VSO/JSOC choice shows for instruments JSOC serves
        jsoc_anywhere = source.instrument not in FIDO_ONLY_INSTRUMENTS or "jsoc" in source.routes.values()
        self.source_group.setVisible(jsoc_anywhere)
        self._pick(self.source_buttons, self.source_buttons[1 if self._remembered("archive") == "jsoc" else 0])
        cadence = self._remembered("cadence") or str(source.default_cadence)
        index = next((i for i, seconds in enumerate(CADENCE_VALUES) if str(seconds) == cadence), 0)
        self._pick(self.cadence_buttons, self.cadence_buttons[index])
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
        channel = f"{self.request_name()} is only at "
        tips = ("Virtual Solar Observatory: no account needed",
                "JSOC exports for an email address registered there: the only source of the HMI 720 s\n"
                "and MDI 96 min series, and the way to the others when the VSO does not deliver")
        for button, tip, usable, other in zip(self.source_buttons, tips, (route != "jsoc", route != "vso"), ("JSOC", "the VSO")):
            button.setEnabled(usable)
            button.setToolTip(tip if usable else channel + other)
        if route is not None:
            self._pick(self.source_buttons, self.source_buttons[1 if route == "jsoc" else 0])
        self.on_source_changed()

    def _show_cadences(self):
        """How often the channel is taken, and the cadences that thin it out:
        the others would change nothing."""
        source, native = self.source, self.native_seconds()
        variable = source.is_variable(self.channel())
        about = "typically " if variable else ""
        self.cadence_buttons[0].setToolTip(
            f"Every image the archive has: {about}one every {_cadence_text(native)}" if native else "Every image the archive has"
        )
        for button, seconds in zip(self.cadence_buttons[1:], CADENCE_VALUES[1:]):
            usable = not native or variable or seconds > native
            button.setEnabled(usable)
            button.setToolTip(f"One image every {_cadence_text(seconds)}, of those the archive has" if usable
                              else f"{source.name} takes one every {_cadence_text(native)}: use Every image")
        chosen = [b for b in self.cadence_buttons if b.isChecked()]
        if not chosen or not chosen[0].isEnabledTo(self.form):  # (all of the form is disabled during a download)
            self._pick(self.cadence_buttons, self.cadence_buttons[0])
        taken = f"{about}one every {_cadence_text(native)}" if native else ""
        self.instrument_note.setText(facts(" · ".join(part for part in (source.about, taken, source.years()) if part)))

    def _archive_picked(self):
        self._remember("archive", "jsoc" if self.source_buttons[1].isChecked() else "vso")
        self.on_source_changed()

    def _cadence_picked(self):
        self._remember("cadence", self.cadence_seconds())
        self.update_summary()

    def on_source_changed(self):
        jsoc = self.use_jsoc()
        one_archive = not self.source_group.isVisibleTo(self)
        name = self.archive_name().rsplit(" ", 1)[-1]  # (without "the")
        self.source_hint.setText(f"{name} · no account needed" if one_archive else "No account needed")
        self.source_hint.setVisible(not jsoc)
        self.email_input.setVisible(jsoc)
        self.update_summary()

    def on_calibration_changed(self, on):
        self._show_options()
        for widget in (self.options_link, self.processing_desc, self.processing_title):
            widget.setEnabled(on)
        self.update_summary()

    def _show_options(self):
        self.options_row.setVisible(self._options_open and self.calibrate_checkbox.isChecked())

    # ------------------------------------------------------------ summary
    def estimate(self, found=None):
        """What the form asks for: count, size and time, None where it
        cannot be known (IRIS: one cube per observation). ``found``, the
        times the archive holds, replaces the count worked out from the
        cadence."""
        source = self.source
        start, end = self.times()
        window = (end - start).total_seconds() if start and end else None
        native = self.native_seconds()
        cadence = self.cadence_seconds()
        step = max(cadence or 0, native or 0)
        count = size = seconds = None
        if window is not None and window > 0 and step and source.size_mb is not None:
            count = int(window // step) + 1
        if found is not None and window is not None and window > 0:
            count = len(found)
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
        """What the form says of itself: the cadences, the folder and the
        processing."""
        self._show_cadences()
        self.folder_field.show_folder(self.base_dir, self.output_dir()[len(self.base_dir):])
        muted = theme_manager.palette["text_3" if self.processing_title.isEnabled() else "text_off"]
        self.processing_title.setText("Prepare for SolarViewer" + _muted(f" · {self.source.prepared}", muted))
        self.processing_desc.setText(facts(self.source.description_of(self.channel())))

    def _why_nothing(self, slack=ARCHIVE_SLACK):
        """(why there can be no image in the window, when to look instead or
        None); ("", None) when the archive has to say: also less than
        ``slack`` from the mission's first and last day."""
        start, end = self.times()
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

    def update_summary(self, *args):
        if self._updating:
            return
        self._show_form()
        if self._phase == "running" or self._show_ended():
            return
        source = self.source
        bad = self._range_problem()
        why, self._instead = self._why_nothing() if not bad else ("", None)
        key = None if bad or why else self._request_key()
        if key != self._count_key:  # a new question for the archive
            self._stop_count()
            self._count_key, self._found, self._failed = key, None, None
            if key is not None:
                self._count_timer.start()
        found = self._found[1] if self._found and key is not None else None
        failed = self._failed[1] if self._failed and key is not None else None
        est = self._estimate = self.estimate(found)
        count, where = est["count"], self.archive_name()
        self.archive_spinner.setVisible(key is not None and found is None and failed is None)

        # the big number: the archive's count once it has answered, the
        # count the cadence gives until then
        about = ["Size varies"] if est["size_mb"] is None else [
            f"≈ {_size_text(est['size_mb'])}", f"about {_duration_text(est['seconds'])}"]
        tone = None
        if bad or why:
            head, tone = "—" if bad else f"No {source.unit[1]}", "error" if bad else "warning"
            said = _escape(bad or why) + self._instead_link()
        elif found is not None and not found:
            head, tone = f"No {source.unit[1]}", "warning"
            said = self._none_text(est)
        else:
            if count is None:
                head = source.unit[1].capitalize()
            else:
                head = ("≈ " if found is None else "") + plural(count, source.unit)
            short = self._short_of_space(est["size_mb"])
            if failed is not None:
                said = f"{_escape(' · '.join(about))}<br>{_escape(f'An estimate: {where} did not answer.')} " + link("ask", "Ask again")
                tone = "warning"
            else:
                about.append(f"listed by {where}" if found is not None else f"asking {where}…")
                said = _escape(" · ".join(about))
            if short:
                said, tone = f"{said}<br>{_escape(short)}", "warning"
        self.count_label.setText(head)
        set_tone(self.size_label, tone)
        self.size_label.setText(said)
        self.size_label.setToolTip(failed or "")

        self._show_details(est, found, bad)
        self._show_timeline(est, found, bool(bad or why))
        nothing = bad or why or (f"{_first_up(where)} has none in this time range" if found is not None and not found else "")
        needed = "" if nothing else self._needed()
        self._show_note(est, nothing, needed)
        self.download_button.setText(f"Download {plural(count, source.unit)}" if found else "Download")
        self.download_button.setEnabled(not (nothing or needed))
        self.download_button.setToolTip(nothing or needed or f"Save to {_short_home(self.output_dir())}")

    def _none_text(self, est):
        """The archive has no image in the window: why, where that is known,
        and what may help."""
        why, self._instead = self._why_nothing(timedelta(0))
        if why:
            return _escape(why) + self._instead_link()
        text = f"{_first_up(self.archive_name())} has none in this time range."
        if est["end"] > datetime.utcnow() - timedelta(days=3):
            return _escape(f"{text} The newest may not be there yet")
        if est["window"] < 86399 and (self.source.is_variable(self.channel()) or (est["native"] or 0) > est["window"]):
            return _escape(text) + " " + link("day", "Try the whole day")
        return _escape(text.rstrip("."))

    def _instead_link(self):
        return f". {link('instead', f'Go to {self._instead[0]:%Y-%m-%d}')}" if self._instead else ""

    def _show_details(self, est, found, bad):
        source, start, end = self.source, est["start"], est["end"]
        self._put("Instrument", _escape(self.request_name()))
        self._put("Time range", "—" if bad else _escape(window_text(start, end)))
        cadence, native = self.cadence_seconds(), est["native"]
        text, extra = "every image" if source.unit[0] == "image" else f"all {source.unit[1]}", ""
        if cadence:
            text = f"one every {_cadence_text(cadence)}"
        if found and len(found) > 1 and not cadence:  # what the archive holds here
            stamps = sorted(datetime.strptime(t, FOUND_FORMAT) for t in found)
            gaps = sorted((b - a).total_seconds() for a, b in zip(stamps, stamps[1:]))
            extra = f" · about {_cadence_text(round(gaps[len(gaps) // 2]))} apart"
        elif native and not cadence:
            extra = f" · {'typically ' if source.is_variable(self.channel()) else ''}{_cadence_text(native)} apart"
        self._put("Cadence", _escape(text) + _muted(extra, theme_manager.palette["text_3"]))
        prepared = self.calibrate_checkbox.isChecked() and source.instrument not in UNPREPARED_INSTRUMENTS
        self._put("Output", _escape(source.output if prepared else "Files as the archive sends them"))
        if bad:
            self._put("On disk", "")
        else:
            self._look_in_folder(start, end)

    def _show_timeline(self, est, found, impossible):
        """The images across the window, and the times of those found."""
        times = sorted(datetime.strptime(t, FOUND_FORMAT) for t in found or ())
        self.timeline_box.setVisible(not impossible and bool(times or (found is None and est["count"])))
        self.timeline_name.setText(f"Timeline · one tick per {self.source.unit[0]}")
        self.times_view.show_times(times)
        if impossible:
            return
        start, end = est["start"], est["end"]
        if found is not None:
            self.timeline.set_positions(
                [(t - start).total_seconds() / est["window"] for t in times], [f"{t:%Y-%m-%d %H:%M:%S}" for t in times])
        else:
            self.timeline.set_count(est["count"] or 0)
        self._show_ends(start, end)

    def _needed(self):
        """What the form still needs before a download, or ""."""
        if self.use_jsoc() and not sdd.EMAIL.fullmatch(self.email_input.text().strip()):
            return "A JSOC export needs an email address registered there"
        return self._folder_problem()

    def _show_note(self, est, nothing, needed):
        """At the foot of the summary: what the form still ``needed``, else
        what every image would be."""
        text = _escape(needed)
        if needed and "email" in needed:
            text += ". " + link("register", "Register one")
        set_tone(self.note_label, "warning" if needed else None)
        if not needed and not nothing and est["native_count"]:
            size = _size_text(est["native_size_mb"]).replace(" ", "\u00a0")  # (never "3.5" / "GB")
            text = _escape(f"Every image, {_cadence_text(est['native'])} apart, would be about "
                           f"{est['native_count']:,} · {size}. ") + link("native", "Use every image")
        self.note_label.setText(text)
        self.note_label.setVisible(bool(text))

    def _summary_link(self, target):
        if target == "native":
            self._pick(self.cadence_buttons, self.cadence_buttons[0], self._cadence_picked)
        elif target == "day":
            day = datetime.combine(self.times()[0].date(), datetime.min.time())
            self.set_window(day, day + timedelta(days=1) - timedelta(seconds=1))
        elif target == "instead":
            self.set_window(*self._instead)
        elif target == "register":
            QDesktopServices.openUrl(QUrl(sdd.JSOC_REGISTER))
        else:
            super()._summary_link(target)

    # ------------------------------------------------------ archive count
    def _request_key(self):
        """What decides which images the archive returns, as a string; None
        while the time range does not parse."""
        import json

        start, end = self.times()
        if start is None or end is None or end <= start:
            return None
        function, kwargs = download_request(self.get_download_parameters())
        for name in ("output_dir", "skip_calibration", "keep_originals", "apply_psf", "apply_degradation", "apply_exposure_norm", "email"):
            kwargs.pop(name, None)
        return json.dumps([function, kwargs], sort_keys=True, default=str)

    def _ask_archive(self):
        key = self._count_key
        if key is None or not self.isVisible():
            return
        self._stop_count()
        self._count_worker = ArchiveCount(key, self.get_download_parameters())
        self._count_worker.answered.connect(self._archive_answered)
        self._count_worker.start()

    def _archive_answered(self, key, times):
        """``times`` of the images the archive has, None when it did not
        answer."""
        if key != self._count_key:
            return
        answered = times is not None
        self._found = (key, times) if answered else None
        self._failed = None if answered else (key, getattr(self._count_worker, "failure", "") or "No answer")
        self.update_summary()

    def _stop_count(self):
        super()._stop_count()
        if self._count_worker is not None:
            self._count_worker.stop()
            abandon(self._count_worker)  # it ends once its process has
            self._count_worker = None

    # ----------------------------------------------------------- download
    def get_download_parameters(self) -> dict:
        """What the download needs, from the form."""
        source = self.source
        start, end = self.times()
        use_fido = not self.use_jsoc()
        params = {
            "instrument": source.instrument,
            "start_time": start.strftime("%Y.%m.%d %H:%M:%S"),
            "end_time": end.strftime("%Y.%m.%d %H:%M:%S"),
            "output_dir": self.output_dir(),
            "use_fido": use_fido,
            "email": self.email_input.text().strip() if not use_fido else None,
            "sample": self.cadence_seconds(),
            "skip_calibration": not self.calibrate_checkbox.isChecked() or source.instrument in UNPREPARED_INSTRUMENTS,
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
        self._lost = self._unprepared = 0  # files that did not arrive, that could not be prepared
        self._why_lost = []
        self._warnings = Counter()  # what else went wrong, and how often

    def _steps(self):
        return 2 if self.calibrate_checkbox.isChecked() else 1

    def _seconds_left(self, total):
        left = super()._seconds_left(total)
        if left is not None and self.calibrate_checkbox.isChecked():
            left += (time.time() - self._started) / self._fetched * (total - self._processed) * 0.3
        return left

    def _render_tiles(self):
        size_mb = self._fetched * (self.source.size_mb or 0)
        self.tile_values["Fetched"].setText(f"{self._fetched}" + (f" · ≈ {_size_text(size_mb)}" if size_mb else ""))
        short = {"AIA level 1.5": "L1.5", "level 1": "L1", "level 2 composites": "L2"}.get(self.source.prepared, "prepared")
        prepared = self._processed - self._unprepared
        self.tile_values["Processed"].setText(f"{prepared} · {short}" if self.calibrate_checkbox.isChecked() else "—")

    def update_progress(self, message):
        """A status line from the download: read for its figures, then
        logged, newest on top."""
        if message.startswith("Waiting for the JSOC export"):
            self._waiting_for = "JSOC is preparing the files…"
        m = re.match(r"Found (\d+) files", message)
        if m:
            self._total = int(m.group(1))
            self._waiting_for = ""
        m = re.match(r"Retrying \d+ failed downloads .*; (\d+) files are here", message)
        if m:
            self._arrived = int(m.group(1))
        m = re.match(r"Downloading: (\d+)/(\d+) files", message)
        if m:  # the progress bars are figures, not log lines (another try counts from 0)
            self._fetched, self._total = self._arrived + int(m.group(1)), self._arrived + int(m.group(2))
            self._render_progress()
            return
        if re.match(r"Downloading\.\.\. \d+%", message):
            return
        m = re.match(r"Successfully downloaded (\d+) files", message)
        if m:
            self._fetched = int(m.group(1))
        whole, status = message, ""
        m = re.match(r"\[(\d+)/\d+\] ", message)
        if m:  # one of the files is done with
            self._processed = int(m.group(1))
        m = re.match(r"\[\d+/\d+\] Processed .+? -> (.+)", message)
        if m:
            message, status = m.group(1).split(", ")[0], "processed"
        m = re.match(r"\[\d+/\d+\] Warning: could not process (.+?): (.*)", message)
        if m:
            self._unprepared += 1
            message, status = f"{m.group(1)}: {m.group(2)}", "not prepared"
        self._note_trouble(whole)
        self._render_progress()
        self._log(message, status, whole=whole)

    def _note_trouble(self, message):
        """What a line of the download says went wrong, for its end."""
        m = re.match(r"WARNING: (\d+) files failed to download", message)
        if m:
            self._lost = int(m.group(1))
        elif "DISABLED (aiapy" in message:
            self._warnings["aiapy is not installed: the images are as downloaded (pip install aiapy)"] += 1
        elif re.match(r"(- )?Warning: ", message):  # (without the file it is about: they are counted)
            said = re.sub(r"^(\S+\.f(it|t)s\S*:? )+", "", message.split("Warning: ", 1)[1])
            self._warnings[said[:1].upper() + said[1:]] += 1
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
            said.append(f"{plural(self._lost, ('file', 'files'))} did not arrive{why}")
        if self._unprepared:
            said.append(f"{plural(self._unprepared, ('file', 'files'))} could not be prepared: kept as downloaded")
        for text, n in self._warnings.most_common(2):
            said.append(text + (f" ({n} times)" if n > 1 else ""))
        if len(self._warnings) > 2:
            said.append("More warnings in the log")
        return ". ".join(said)

    def download_finished(self, files):
        self.files = sorted(files)  # (as the viewer steps through the folder)
        trouble = self._trouble()
        if not files:
            self._finish("Nothing found", f"{_first_up(self.archive_name())} has no images for this time range", "warning")
            return
        self._fetched = max(self._fetched, len(files))
        if self.calibrate_checkbox.isChecked():
            self._processed = max(self._processed, len(files))
        bad = self._lost + self._unprepared
        self._finish(f"Done · {bad} failed" if bad else "Done", trouble, "warning" if trouble else None, "Download again")
        self._open_when_done()

    def _show_in_viewer(self, path):
        self.viewer.open_path(path, new_tab=True)
        self.viewer.raise_()


def launch_gui(parent=None, initial_datetime=None) -> SolarDataViewerGUI:
    """Show the Solar Data Downloader window (see show_downloader)."""
    return show_downloader(SolarDataViewerGUI, "_solar_downloader", parent, initial_datetime)


if __name__ == "__main__":
    launch_gui()
