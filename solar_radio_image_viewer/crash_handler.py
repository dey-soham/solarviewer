"""
What becomes of an error that nothing in the program takes: a report of it is written, the
window says so and stays, and the program goes on; an error at start ends it, with the report.
Also what a crash of a library left, which the next start reports.
"""

import sys
import os
import platform
import re
import traceback
import subprocess
from datetime import datetime
from pathlib import Path
from typing import NamedTuple
from .utils.sizes import size_text
from .version import __version__

CRASH_REPORTS_DIR = Path.home() / ".solarviewer" / "crash_reports"
MAIN_PROGRAM = "SolarViewer"
# What runs in this process: SolarViewer, or one of its tools ("The Log
# files window"), as install_crash_handler was told
_program = MAIN_PROGRAM
# How much of the log a report keeps (a GitHub issue takes 65,536 characters)
LOG_TAIL_CHARS = 15000


def get_library_versions():
    """Versions of key scientific libraries, as installed. None is imported
    for it: CASA would look for newer data first, and in a tool's process it
    would come to sit beside python-casacore."""
    from importlib.metadata import PackageNotFoundError, version

    libraries = [
        "PyQt5",
        "numpy",
        "astropy",
        "sunpy",
        "casatools",
        "casatasks",
        "scipy",
        "matplotlib",
        "pandas",
    ]
    versions = {}
    for lib in libraries:
        try:
            versions[lib] = version(lib)
        except PackageNotFoundError:
            # (a conda package need not leave the record pip does)
            loaded = getattr(sys.modules.get(lib), "__version__", "")
            versions[lib] = str(loaded) or "not installed"
    return versions


def get_system_info():
    """Collect OS and hardware information."""
    import shutil
    import threading

    info = {
        "OS": f"{platform.system()} {platform.release()} ({platform.version()})",
        "Architecture": platform.machine(),
        "Processor": platform.processor(),
        "CPU Cores": os.cpu_count(),
        "Active Threads": threading.active_count(),
        "Python Version": sys.version,
        "Executable": sys.executable,
        "Virtual Env": "Yes" if sys.prefix != sys.base_prefix else "No",
        "Python Prefix": sys.prefix,
    }
    try:
        info["CWD"] = os.getcwd()
    except OSError:
        info["CWD"] = "gone"

    # Disk usage
    try:
        home_usage = shutil.disk_usage(str(Path.home()))
        root_usage = shutil.disk_usage("/")
        info["Disk (Home)"] = f"{size_text(home_usage.free)} free / {size_text(home_usage.total)} total"
        info["Disk (Root)"] = f"{size_text(root_usage.free)} free / {size_text(root_usage.total)} total"
    except Exception:
        pass

    # Memory info
    if platform.system() == "Linux":
        try:
            mem = subprocess.check_output(["free", "-h"]).decode("utf-8")
            info["Memory Row"] = mem.split("\n")[1] if len(mem.split("\n")) > 1 else "unknown"
        except Exception:
            pass

    return info


# Environment variables that change how SolarViewer, Qt, CASA or the numeric
# libraries behave; the rest are left out of crash reports
_REPORTED_ENV_PREFIXES = (
    "QT_", "XDG_SESSION_TYPE", "WAYLAND_DISPLAY", "DISPLAY", "LANG", "LC_",
    "CASA", "OPENSSL_CONF", "MPLBACKEND", "OMP_", "MKL_", "OPENBLAS_",
    "CONDA_DEFAULT_ENV", "VIRTUAL_ENV", "PYTHONHASHSEED",
)
_SECRET_WORDS = ("PASSWORD", "SECRET", "KEY", "TOKEN", "AUTH", "COOKIE", "PASS")


def get_environment_info():
    """The environment variables that affect the application (values of any
    that look secret masked)."""
    env_info = {}
    for k, v in sorted(os.environ.items()):
        if not k.startswith(_REPORTED_ENV_PREFIXES):
            continue
        env_info[k] = "********" if any(w in k.upper() for w in _SECRET_WORDS) else v
    return env_info


def scrub(text):
    """``text`` with the home folder (which names the user) written as ~, and
    user@host addresses (SSH servers, e-mail) as <user>@<host>; not
    name@version (Homebrew's python@3.13 folder)."""
    text = text.replace(str(Path.home()), "~")
    return re.sub(
        r"\b[\w.-]+@(?!\d+(\.\d+){0,2}\b(?!\.))[\w-]+(\.[\w-]+)*\b", "<user>@<host>", text
    )


def generate_crash_report(exctype, value, tb, fatal=True):
    """Save a detailed crash report to a file, and say so in the log, with
    the traceback. Returns the report's path, None if it could not be saved.

    ``fatal`` records whether the application exited because of the error.
    """
    now = datetime.now()

    # Get traceback
    traceback_details = "".join(traceback.format_exception(exctype, value, tb))

    report_path = None
    try:
        path = _new_report_path(now)
        _write_report(
            path,
            now,
            "Yes" if fatal else "No (the application kept running)",
            traceback_details,
        )
        report_path = path
    except Exception as e:
        print(f"[ERROR] A crash report could not be saved: {e}")
    if fatal:
        print(f"\nCRITICAL: {_program} stopped on an unhandled exception.")
    else:
        print(f"\n[ERROR] An unhandled exception. {_program} keeps running.")
    print(traceback_details)
    if report_path is not None:
        print(f"A detailed crash report has been saved to: {report_path}")

    return report_path


def _new_report_path(when):
    """The path for a new report of an error at ``when``."""
    report_filename = f"crash_report_{when.strftime('%Y%m%d_%H%M%S')}.md"

    CRASH_REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    report_path = CRASH_REPORTS_DIR / report_filename
    # Several non-fatal errors can happen within the same second
    n = 2
    while report_path.exists():
        report_path = CRASH_REPORTS_DIR / report_filename.replace(".md", f"_{n}.md")
        n += 1
    return report_path


def _write_report(report_path, when, fatal, details, notes=(), language="python",
                  modules=None, version=__version__, program=None, log=None):
    """Write a crash report of an error at ``when`` to ``report_path``.

    ``fatal`` is the report's Fatal line and ``notes`` lines after it;
    ``details`` (in ``language``) is what went wrong, a traceback; ``modules``
    replaces the list of the modules loaded (this process's); ``program`` is
    what it happened in and ``log`` its log file, if not this process.
    """
    timestamp = when.strftime("%Y-%m-%d %H:%M:%S")

    # The application's recent output, from its log file (the log window's
    # text must not be read here: the error may come from another thread)
    from .app_logging import current_log

    log = log or current_log()
    logs = "Logs unavailable." if log else "It writes no log file."
    try:
        if log:
            with open(log, "rb") as f:
                f.seek(0, os.SEEK_END)
                f.seek(max(0, f.tell() - 4 * LOG_TAIL_CHARS))  # UTF-8: up to 4 bytes a character
                logs = f.read().decode("utf-8", errors="replace")
    except OSError:
        pass

    # Build report
    report_lines = [
        "# SolarViewer Crash Report",
        f"\n**Timestamp:** {timestamp}",
        f"**Program:** {program or _program}",
        f"**App Version:** {version}",
        f"**Fatal:** {fatal}",
        *notes,
        "\n## 1. Exception Details",
        f"```{language}",
        f"{details}",
        "```",
        "\n## 2. System Information",
        "| Field | Value |",
        "| :--- | :--- |",
    ]

    sys_info = get_system_info()
    for k, v in sys_info.items():
        if k != "Memory Row":
            report_lines.append(f"| {k} | {v} |")

    # Memory Guide Section
    if "Memory Row" in sys_info:
        report_lines.append("\n### Memory Diagnostics")
        report_lines.append("| Total | Used | Free | Shared | Buff/Cache | Available |")
        report_lines.append("| :--- | :--- | :--- | :--- | :--- | :--- |")
        
        # Parse free -h row: Mem: total used free shared buff/cache available
        parts = sys_info["Memory Row"].split()
        if len(parts) >= 7:
            report_lines.append(f"| {' | '.join(parts[1:])} |")
        else:
            report_lines.append(f"| {sys_info['Memory Row']} |")

    report_lines.append("\n## 3. Library Versions")
    report_lines.append("| Library | Version |")
    report_lines.append("| :--- | :--- |")

    for k, v in get_library_versions().items():
        report_lines.append(f"| {k} | {v} |")

    report_lines.append("\n## 4. Environment Variables")
    report_lines.append("Those that affect Qt, CASA and the numeric libraries.\n")
    report_lines.append("| Variable | Value |")
    report_lines.append("| :--- | :--- |")
    for k, v in get_environment_info().items():
        report_lines.append(f"| {k} | {v} |")

    report_lines.append("\n## 5. Loaded Modules")
    if modules is None:
        modules = sorted(list(set(name.split(".")[0] for name in sys.modules.keys())))
        modules = "`" + ", ".join(modules) + "`"
    report_lines.append(modules)

    report_lines.append("\n## 6. Application Logs")
    report_lines.append("```")
    # The end of the log: short enough to paste into an issue
    report_lines.append(logs[-LOG_TAIL_CHARS:])
    report_lines.append("```")

    # Paths, the user name and host names are left out of what users share
    report_content = scrub("\n".join(report_lines))

    with open(report_path, "w", encoding="utf-8") as f:
        f.write(report_content)


# A native crash (a segfault, or Qt aborting) ends the process before Python
# can report it. faulthandler then writes the stack of each thread into the
# session's trace file, of which the next start makes a crash report.
NATIVE_TRACE_PREFIX = ".native_trace_"
_native_trace = None  # (this session's, open while it runs)


class NativeCrash(NamedTuple):
    """A native crash of an earlier session, or of a tool."""

    report: Path  # the crash report written
    program: str  # what crashed ("SolarViewer", "The Log files window")
    log: str | None = None  # its log file
    reason: str = ""  # in a line
    details: str = ""  # the stack of each thread


def watch_for_native_crashes():
    """Report the native crashes of earlier sessions, and have this
    session's written down should it crash.

    Call once at start up, before the log file is written to (its end is
    then the crashed session's). Returns the NativeCrash of each report
    written.
    """
    if _native_trace is not None:
        return []
    crashes = report_native_crashes()
    trace_native_crashes()
    return crashes


def report_native_crashes():
    """Write the report of each native crash whose session has ended, and
    return them: at start up those of earlier sessions, and once a tool has
    ended, its own."""
    try:
        import fcntl
    except ImportError:
        return []  # (Windows)
    crashes = []
    try:
        for path in sorted(CRASH_REPORTS_DIR.glob(NATIVE_TRACE_PREFIX + "*.txt")):
            crash = _report_native_crash(path, fcntl)
            if crash is not None:
                crashes.append(crash)
    except OSError as e:
        print(f"[WARNING] Could not look for earlier crashes: {e}")
    return crashes


def trace_native_crashes():
    """Have this session's stacks written down should it crash natively."""
    global _native_trace
    try:
        import fcntl
    except ImportError:
        return
    import atexit
    import faulthandler

    from .app_logging import current_log

    if _native_trace is not None:
        return
    try:
        CRASH_REPORTS_DIR.mkdir(parents=True, exist_ok=True)
        path = CRASH_REPORTS_DIR / f"{NATIVE_TRACE_PREFIX}{os.getpid()}.txt"
        trace = open(path, "a", encoding="utf-8")
        try:
            # Held while the session runs: a trace file nobody holds is that
            # of a session that has ended
            fcntl.flock(trace, fcntl.LOCK_EX | fcntl.LOCK_NB)
            trace.truncate(0)
            tool = f" ({_program})" if _program != MAIN_PROGRAM else ""
            started = f"{datetime.now():%Y-%m-%d %H:%M:%S}"
            trace.write(f"SolarViewer {__version__}{tool}, started {started}, log {current_log()}\n")
            trace.flush()
        except OSError:
            trace.close()
            raise
        faulthandler.enable(file=trace, all_threads=True)
        _native_trace = trace
        atexit.register(_end_native_trace, path)
    except Exception as e:
        print(f"[WARNING] A native crash would leave no crash report: {e}")


def _end_native_trace(path):
    """At exit: no crash to report."""
    global _native_trace
    import faulthandler

    faulthandler.disable()
    try:
        os.remove(path)
    except OSError:
        pass
    _native_trace.close()
    _native_trace = None


def _report_native_crash(path, fcntl):
    """The NativeCrash of an ended session's trace file ``path``, its report
    written, if that session crashed (else None); the file is then removed.
    That of a session still running is left alone."""
    try:
        with open(path, encoding="utf-8", errors="replace") as trace:
            try:
                fcntl.flock(trace, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return None  # its session is running
            if os.fstat(trace.fileno()).st_nlink == 0:
                return None  # (removed meanwhile, by its session or another start)
            header, _, details = trace.read().partition("\n")
            crash = None
            if details.strip():
                when = datetime.fromtimestamp(os.fstat(trace.fileno()).st_mtime)
                session = re.match(
                    r"SolarViewer (\S+?)(?: \((.+?)\))?, started ([^,]+)(?:, log (.+))?$", header
                )
                version, program, started, log = session.groups() if session else ("unknown", None, "unknown", None)
                program = program or MAIN_PROGRAM
                error = re.search(r"Fatal Python error: (.+)", details)
                modules = re.search(r"^Extension modules: (.+)\n?", details, re.M)
                if modules:
                    details = details.replace(modules.group(0), "")
                report_path = _new_report_path(when)
                _write_report(
                    report_path,
                    when,
                    f"Yes ({error.group(1) if error else 'a native crash'})",
                    details.strip(),
                    notes=(
                        f"**Session Started:** {started}",
                        f"**Reported:** {datetime.now():%Y-%m-%d %H:%M:%S}, by {_program} "
                        "(sections 2 to 4 describe that session)",
                    ),
                    language="",
                    modules="Those with native code, besides Python's own: "
                    + (f"`{modules.group(1).strip()}`" if modules else "none."),
                    version=version,
                    program=program,
                    log=log,
                )
                reason = error.group(1) if error else ""
                crash = NativeCrash(report_path, program, log, reason, scrub(details.strip()))
                print(f"{program} crashed; a crash report has been saved to: {report_path}")
            os.remove(path)
            return crash
    except Exception as e:
        print(f"[WARNING] Could not report the crash recorded in {path}: {e}")
        return None


# Once the main window is up (see set_main_window), unhandled exceptions are
# reported and shown to the user, but the application keeps running.
_main_window = None
# Exception signature -> {"count": n, "path": report path}, so an error that
# repeats (e.g. raised from a timer) is reported once rather than every time.
_reported = {}
_error_dialog = None
# Carries errors from worker threads to the main thread (see set_main_window)
_notifier = None


def set_main_window(window):
    """Make unhandled exceptions non-fatal from now on.

    Call once the main window (or the tool's) is shown. Before that (during
    startup) an unhandled exception still exits the application after writing
    a report.
    """
    global _main_window, _notifier
    _main_window = window
    if window is not None and _notifier is None:
        from PyQt5.QtCore import QObject, pyqtSignal

        class _Notifier(QObject):
            # Delivered on the main thread (queued) when emitted from a worker
            error = pyqtSignal(object, object, object, object)

        _notifier = _Notifier()
        _notifier.error.connect(_show_error)


def _exception_signature(exctype, tb):
    """Identify an error by its type and the line that raised it."""
    frames = traceback.extract_tb(tb)
    last = frames[-1] if frames else None
    return (
        exctype.__name__,
        last.filename if last else "",
        last.lineno if last else 0,
    )


def _restore_cursor():
    """Undo any wait cursors left behind by the interrupted action."""
    try:
        from PyQt5.QtWidgets import QApplication

        while QApplication.overrideCursor() is not None:
            QApplication.restoreOverrideCursor()
        from .ui.busy import reset as reset_busy

        reset_busy()
    except Exception:
        pass


def _notify_user(exctype, value, tb, report_path):
    """Show a non-blocking message about the error (one at a time)."""
    from .app_logging import current_log

    _show_message(
        "Something went wrong",
        f"{_program} is still running, with everything that is open. What it was doing may not have finished: "
        "look at it, and try again.",
        reason=f"{exctype.__name__}: {value}",
        details="".join(traceback.format_exception(exctype, value, tb)).strip(),
        reports=[report_path] if report_path else [],
        log=current_log(),
    )


def show_native_crash_reports(crashes):
    """Tell the user of the crashes of earlier sessions, whose reports were
    just written (``crashes``, see watch_for_native_crashes)."""
    if not crashes:
        return
    last = crashes[-1]
    restore = _what_was_open() if last.program == MAIN_PROGRAM else None
    if restore is not None:
        text = "What was open then, or a minute before, can be restored. Your files are as you saved them."
    else:
        text = "What you saved is still there."
    _show_message(
        f"{last.program} stopped unexpectedly the last time it ran",
        text,
        reason=last.reason,
        details=last.details,
        reports=[crash.report for crash in crashes],
        log=last.log,
        restore=restore,
    )


def _what_was_open():
    """What opens again the images of the session that was cut short last; None if
    nothing is known of it."""
    kept = getattr(_main_window, "kept_sessions", None)
    if kept is None or not kept.cut_short:
        return None
    window, path = _main_window, kept.cut_short[0]
    return lambda: path in kept.cut_short and window.reopen_session(path)  # (the start page offers it as well)


def _show_message(heading, text, **more):
    """A window that says it over the main one and stops nobody (one at a time);
    ``more`` is for dialogs.went_wrong.WentWrong."""
    global _error_dialog
    if _error_dialog is not None:
        return  # Already showing one; the report is saved regardless

    from PyQt5 import sip
    from PyQt5.QtCore import Qt

    window = _main_window if _main_window is not None and not sip.isdeleted(_main_window) else None  # (closed: over none)
    try:
        from .dialogs.went_wrong import WentWrong

        dialog = WentWrong(heading, text, window, **more)
    except Exception:  # (whatever is broken here, the message must come)
        from PyQt5.QtWidgets import QMessageBox

        traceback.print_exc()
        dialog = QMessageBox(QMessageBox.Warning, heading, f"{heading}\n\n{text}", QMessageBox.Ok, window)
        dialog.setDetailedText(more.get("details", ""))
        dialog.setWindowModality(Qt.NonModal)
    dialog.setAttribute(Qt.WA_DeleteOnClose)

    def on_finished(_result):
        global _error_dialog
        _error_dialog = None

    dialog.finished.connect(on_finished)
    _error_dialog = dialog
    dialog.show()


def _show_error(exctype, value, tb, report_path):
    """Main thread only: reset the cursor and show the error dialog."""
    _restore_cursor()
    _notify_user(exctype, value, tb, report_path)


def _handle_nonfatal(exctype, value, tb):
    import threading

    on_main_thread = threading.current_thread() is threading.main_thread()

    signature = _exception_signature(exctype, tb)
    entry = _reported.get(signature)
    if entry is not None:
        entry["count"] += 1
        print(
            f"[ERROR] {exctype.__name__}: {value} "
            f"(repeated {entry['count']}x; report: {entry['path']})"
        )
        if on_main_thread:
            _restore_cursor()
        return

    report_path = generate_crash_report(exctype, value, tb, fatal=False)
    _reported[signature] = {"count": 1, "path": report_path}
    # Qt widgets may only be touched from the main thread. Errors escaping a
    # QThread arrive here on that worker thread, so hand them over.
    if on_main_thread:
        _show_error(exctype, value, tb, report_path)
    elif _notifier is not None:
        _notifier.error.emit(exctype, value, tb, report_path)


def crash_excepthook(exctype, value, tb):
    """The sys.excepthook that catches all crashes."""
    # Run original hook if it's a KeyboardInterrupt (so Ctrl+C still works normally)
    if issubclass(exctype, KeyboardInterrupt):
        sys.__excepthook__(exctype, value, tb)
        return

    if _main_window is not None:
        try:
            _handle_nonfatal(exctype, value, tb)
            return
        except Exception:
            # Reporting itself failed; fall back to the fatal path below
            traceback.print_exc()

    # Generate and save report
    generate_crash_report(exctype, value, tb)

    # Exit the app
    sys.exit(1)


def _ended_by_lost_connection(args):
    """Whether one of paramiko's own threads (an SFTP download's prefetch,
    which sends read requests ahead) ended because its connection closed: a
    reconnect or a dropped network, which the download reports itself."""
    paramiko = sys.modules.get("paramiko")
    if paramiko is None or not isinstance(
        args.exc_value, (OSError, EOFError, paramiko.SSHException)
    ):
        return False
    frames = [
        frame
        for frame in traceback.extract_tb(args.exc_traceback)
        if os.path.basename(frame.filename) != "threading.py"
    ]
    return bool(frames) and frames[0].filename.startswith(
        os.path.dirname(paramiko.__file__) + os.sep
    )


def thread_excepthook(args):
    """Catch unhandled exceptions in non-main threads (Python 3.8+).

    Without this, any exception that escapes a QThread.run() (e.g. a
    paramiko socket timeout or EOFError during SFTP transfer) kills the
    thread silently — sys.excepthook is never called and no crash report
    is generated.
    """
    # Ignore SystemExit and KeyboardInterrupt in threads
    if args.exc_type is not None and issubclass(
        args.exc_type, (SystemExit, KeyboardInterrupt)
    ):
        return

    if _ended_by_lost_connection(args):
        print(f"[SSH] A paramiko thread stopped, its connection closed: {args.exc_value}")
        return

    # Report it (non-fatal: don't exit the app), and show it once the main
    # window is up
    try:
        if _main_window is not None:
            _handle_nonfatal(args.exc_type, args.exc_value, args.exc_traceback)
        else:
            generate_crash_report(
                args.exc_type, args.exc_value, args.exc_traceback, fatal=False
            )
    except Exception:
        # Last resort: at least print the traceback
        traceback.print_exception(args.exc_type, args.exc_value, args.exc_traceback)


def install_crash_handler(program=MAIN_PROGRAM):
    """Enable the crash handler for both main and worker threads. ``program``
    is what the reports and messages call this process ("the Log files window")."""
    global _program
    _program = program[0].upper() + program[1:]
    sys.excepthook = crash_excepthook

    # Also catch unhandled exceptions in non-main threads (Python 3.8+)
    import threading

    if hasattr(threading, "excepthook"):
        threading.excepthook = thread_excepthook


def look_after(window, program):
    """An error in ``window``, which a command typed in a terminal has opened, is
    reported and told from now on, and the window stays: PyQt aborts a program on
    one that nothing takes. ``program``: as for :func:`install_crash_handler`."""
    from .app_logging import write_no_log

    write_no_log()
    install_crash_handler(program)
    set_main_window(window)
