#!/usr/bin/env python3
"""
The program ``solarviewer``: what is typed after it, the splash while the main window's modules
are loaded on a thread, then the window, with the image, the session or the start page in it.
"""

import logging
import os

os.environ.setdefault("CASA_LOGLEVEL", "ERROR")
os.environ["CASARC"] = "/dev/null"  # Prevent CASA config loading
# Skip the system's OpenSSL configuration file (its provider and policy
# settings), which made HTTPS fail with ssl.SSLError on some Linux systems with
# Python 3.11+ (see INSTALLATION.md). Certificates are still checked. An
# OPENSSL_CONF set by the user or the system is kept.
os.environ.setdefault("OPENSSL_CONF", "/dev/null")

import sys
import time
from contextlib import contextmanager, suppress
from PyQt5 import sip
from PyQt5.QtCore import QSettings, Qt, QTimer, QUrl
from PyQt5.QtWidgets import QMessageBox

# Import theme manager FIRST, before viewer
from .ui.styles import theme_manager
from .ui.app import create_app, apply_theme, start_again_at_exit
from .ui.errors import ask, message_box, show_error
from .ui.garbage import keep_what_is_loaded
from .ui.qt_exit import close_on_interrupt, end_on_interrupt
from .ui.widgets import as_typed
from .utils.command_line import command
from .utils.reasons import why_failed
from .utils.saved_settings import saved
from .utils.words import told_path
from . import __version__

import warnings
from .crash_handler import (
    install_crash_handler,
    set_main_window,
    show_native_crash_reports,
    watch_for_native_crashes,
)

logger = logging.getLogger(__name__)

# Enable crash reporting immediately
install_crash_handler()

# Suppress Numpy 2.0+ warning about invalid values in string formatting
warnings.filterwarnings(
    "ignore",
    category=RuntimeWarning,
    message=".*invalid value encountered in do_format.*",
)
# Astropy's "Invalid 'BLANK' keyword", here and in the worker processes, which
# import this module too. (By its text: naming its class would import astropy
# before the splash shows.)
warnings.filterwarnings("ignore", message=".*Invalid 'BLANK' keyword.*")
# What astropy says of a file that is cut short, which is said in the window; of a year
# that is far away, whose leap seconds are not known; of the date that it completes
warnings.filterwarnings("ignore", message=".*File may have been truncated.*")
warnings.filterwarnings("ignore", message=".*ERFA function.*dubious year.*")
warnings.filterwarnings("ignore", message="'(datfix|obsfix)' made the change")
# parfive's, of every download beside the window, which has a Cancel of its own
warnings.filterwarnings("ignore", message="This download has been started in a thread")


# Threaded Loading Implementation
from PyQt5.QtCore import QThread, pyqtSignal


# Matplotlib has the lock of its list of fonts for a moment: one that is older
# than this (seconds) was left behind by a program that was killed
LEFT_BEHIND = 600


class LoaderThread(QThread):
    """Background thread to load heavy modules and initialize the viewer."""

    progress = pyqtSignal(int)
    message = pyqtSignal(str)
    finished_loading = pyqtSignal(object)  # Returns the created window
    error = pyqtSignal(object)  # What a step ended with, instead of the window

    # What holds a step up from outside, how far it is, and a hint; "" when
    # it no longer does (CASA looking for newer data of its own)
    waiting = pyqtSignal(str, str, str)

    # What Ctrl+C has to wait for from now on, as nothing could use it cut short
    # ("SolarViewer ends when ...", qt_exit.end_on_interrupt); "": nothing any more
    ends_when = pyqtSignal(str)

    def _step(self, message, percent):
        """Say what is imported next, and how many of the steps are done."""
        self.message.emit(message)
        self.progress.emit(percent)

    def _load_fonts(self):
        """Matplotlib's list of the fonts there are. Where it has none yet it
        writes one, under a lock: a program that ended in the middle would leave
        the lock, and each later start would wait for it, and write none."""
        from matplotlib import cbook

        lock = getattr(cbook, "_lock_path", None)  # (a Matplotlib without it calls none)
        written = "Matplotlib has written its list of fonts"

        @contextmanager
        def told(path):
            held = f"{path}.matplotlib-lock"
            with suppress(OSError):
                if time.time() - os.path.getmtime(held) > LEFT_BEHIND:
                    os.unlink(held)
            # (a lock that is there already is only waited for: nothing is
            # written here meanwhile)
            if not os.path.exists(held):
                self.ends_when.emit(written)
            with lock(path):
                self.ends_when.emit(written)
                yield

        cbook._lock_path = told
        try:
            import matplotlib.font_manager  # noqa: F401
        finally:
            cbook._lock_path = lock
            self.ends_when.emit("")

    def _casa_told(self, event, what, megabytes):
        """CASA asks its servers for newer data, or downloads them
        (processing.casa_data): the splash says so while it lasts, and Ctrl+C
        does not cut it short once it replaces what it has."""
        from .processing import casa_data

        if event == casa_data.REPLACE:
            self.ends_when.emit(casa_data.until_replaced())
        else:
            self.waiting.emit(*casa_data.describe(event, what, megabytes))

    def run(self):
        try:
            self._step("Loading Astropy…", 0)
            try:
                import astropy.io.fits  # noqa: F401
            except ImportError:
                pass

            self._step("Reading Astropy's time tables…", 15)

            # Astropy's time tables: those it has, never fetched while a time
            # is converted (as drawing an image does, on the window's thread)
            from .processing.astropy_tables import use_local_tables

            use_local_tables()

            self._step("Loading Matplotlib…", 30)
            self._load_fonts()
            import matplotlib.backends.backend_qt5agg  # noqa: F401

            self._step("Loading CASA tools…", 45)
            # Imported, CASA first looks for newer data of its own (once a
            # day) and downloads them: a minute at times, of which it says
            # nothing itself
            from .processing import casa_data

            with casa_data.told(self._casa_told):
                from .processing import dependencies  # noqa: F401
            self.waiting.emit("", "", "")
            self.ends_when.emit("")

            self._step("Loading the viewer…", 60)
            from .viewer import SolarRadioImageViewerApp

            # Return the imported class, not the instance
            self.finished_loading.emit(SolarRadioImageViewerApp)

        except Exception as e:
            logging.getLogger(__name__).error(f"Error in loader thread: {e}")
            self.error.emit(e)


def _in_the_background():
    """What each start does on threads, once the window is up."""
    import threading

    from .processing.astropy_tables import refresh_in_background
    from .processing.colormaps import ensure_solar_colormaps
    from .processing.temp_files import clean_temp_files_in_background

    # sunpy's solar colormaps, which take ~1 s to import (they load on first
    # use anyway if something needs them sooner)
    threading.Thread(target=ensure_solar_colormaps, name="solar-colormaps", daemon=True).start()
    # Temporary files left by sessions that crashed or were killed, and cache
    # entries long unused
    clean_temp_files_in_background()
    # Newer time tables for astropy, where its own are old (used from the next start)
    refresh_in_background()


def _arguments():
    """What was typed after ``solarviewer``."""
    parser = command(
        "SolarViewer: view and analyse solar radio images, dynamic spectra and other solar data.",
        """  solarviewer                      # Open the window
  solarviewer image.fits           # Open an image
  solarviewer a.fits b.fits        # Open each in a tab of its own
  solarviewer folder/              # Open the first image of a folder
  solarviewer spectrum.fits        # Open a dynamic spectrum, in its viewer
  solarviewer burst.svsession      # Open a saved session: its tabs and images
  sv image.fits                    # sv is short for solarviewer
""",

    )
    parser.add_argument(
        "paths",
        nargs="*",
        metavar="path",
        help="An image (FITS or CASA), a dynamic spectrum, a saved session, or a folder of images to open",
    )
    parser.add_argument(
        "-f",
        "--fast",
        action="store_true",
        help="Read large images at a lower resolution: they open sooner",
    )
    parser.add_argument("--light", action="store_const", const="light", dest="theme", help="The same as --theme light")
    parser.add_argument(
        "--install", action="store_true", help="Install desktop integration (menu shortcut and icon)"
    )
    parser.add_argument("--uninstall", action="store_true", help="Uninstall desktop integration")
    return parser.parse_args()


def main():
    args = _arguments()

    # Handle Desktop Integration
    if args.install:
        from .install_utils import install_desktop_integration

        success = install_desktop_integration()
        sys.exit(0 if success else 1)

    if args.uninstall:
        from .install_utils import uninstall_desktop_integration

        success = uninstall_desktop_integration()
        sys.exit(0 if success else 1)

    # What to open, as paths of this computer (a desktop may give addresses).
    # What is not there is said here at once, and by the window once it is up
    start = [
        QUrl(path).toLocalFile() if path.startswith("file:") else os.path.abspath(path)
        for path in args.paths
    ]
    for path in start:
        if not os.path.exists(path):
            print(f"solarviewer: there is no {path}", file=sys.stderr)

    # Crash reports of earlier sessions that crashed in native code (a
    # segfault, an abort), made before this session writes to the log; and
    # this session's stacks written down should it crash so
    native_crash_reports = watch_for_native_crashes()

    # The application: scaled for the display, themed (as --theme says, or
    # as it was last) and fonted, before the viewer is imported so
    # Matplotlib's colours are right from the start
    app = create_app(args.theme)
    settings = QSettings("SolarViewer", "SolarViewer")

    # === STANDARD VIEWER LAUNCH SEQUENCE ===

    # 1. The splash, first of all: nothing else is on screen yet
    from .splash import ModernSplashScreen

    splash = ModernSplashScreen(version=__version__)
    splash.show()
    app.processEvents()

    # The processes that read images load their libraries beside the splash
    from .processing.workers import start_fork_server

    start_fork_server()

    # === Initialize Log Console ===
    # Everything printed or logged also goes to the log file
    from . import app_logging

    app_logging.setup()

    # What is written from here on is kept for the window that shows it
    from .log_listener import listen

    listen()

    # 2. Setup Loading Thread
    loader = LoaderThread()

    # Container for the window (to be populated by thread callback)
    window_container = {"window": None}

    def on_progress(val):
        splash.set_progress(val)

    def on_message(msg):
        splash.show_message(msg)

    def on_failure(error):
        """Handle startup failure by showing an error dialog."""
        import traceback

        from .processing import casa_data

        end_on_interrupt()  # (whatever it waited for)
        splash.hide()  # Hide splash so it doesn't cover the error

        said = (
            casa_data.why_no_start(error)
            or "Check that all dependencies are installed and try again; the details say what went wrong."
        )
        folder = casa_data.folder_to_make(error)
        if folder:
            if not ask(
                None,
                "CASA has no data yet",
                f"CASA keeps the tables it computes with in {told_path(folder)}, a folder that has to be made first. "
                "SolarViewer can make it and start again. CASA then downloads the tables, about 870 MB, once.",
                "Make it and start again",
                no="Quit",
                harmless=True,
            ):
                sys.exit(1)
            try:
                os.makedirs(folder)
            except OSError as e:
                said = f"{told_path(folder)} could not be made: {why_failed(e, writing=True)}. Make it and start SolarViewer again."
            else:
                start_again_at_exit()
                app.quit()
                return

        show_error(
            None,
            "SolarViewer could not start",
            said,
            "".join(traceback.format_exception(None, error, error.__traceback__)),
        )
        sys.exit(1)

    def on_finished(ViewerClass):
        # This runs in the main thread
        try:
            # The process that reads the window's images, ready with the window
            from .ui import background

            background.warm_up()
            keep_what_is_loaded()

            splash.step("Applying the theme…", 72)

            # Matplotlib is loaded now: give it the theme's colours too
            apply_theme(app)

            # Instantiate the main window now that classes are imported and theme is active
            win = ViewerClass(start, fast_preview=args.fast, on_stage=splash.step)
            window_container["window"] = win

            # Remember the theme chosen in the View menu
            theme_manager.register_callback(
                lambda new_theme: settings.setValue("theme", new_theme), owner=win
            )

            # Show the window first: splash.finish waits for it to appear
            splash.step("Opening the window…", 99)
            win.show()
            splash.finish(win)

            # From now on, unhandled exceptions are reported but not fatal
            set_main_window(win)
            close_on_interrupt(win)
            show_native_crash_reports(native_crash_reports)

            # What CASA's look for newer data cost this start, and how to
            # turn it off: in the log too, to read at leisure
            from .processing import casa_data

            headline, advice = casa_data.start_note()
            if headline:
                logger.info(f"{headline}. {advice}")
                win.statusBar().showMessage(f"{headline}. {casa_data.HOW_TO_STOP}", 30000)
            # Tables of CASA's that were cut short: said once each time they were
            which, advice = casa_data.cut_short()
            if which and saved("casa/cut_short", "") != which:
                settings.setValue("casa/cut_short", which)
                logger.warning(advice)
                box = message_box(
                    win, QMessageBox.Warning, "CASA's tables are cut short", as_typed(advice), modality=Qt.NonModal
                )
                box.show()

            # What the command line named: with the window up and the splash
            # gone, so that what loading it says can be seen. What can wait
            # comes after it: beside it, the image took longer
            def open_start_image():
                try:
                    win.open_start_image()
                finally:
                    if not sip.isdeleted(win) and win.isVisible():
                        _in_the_background()

            QTimer.singleShot(0, open_start_image)

        except Exception as e:
            logger.error(f"Startup failed: {e}")
            on_failure(e)


    loader.progress.connect(on_progress)
    loader.message.connect(on_message)
    loader.waiting.connect(splash.set_waiting)
    # (which only this thread can see to: the loading waits until it has)
    loader.ends_when.connect(end_on_interrupt, Qt.BlockingQueuedConnection)
    loader.finished_loading.connect(on_finished)
    loader.error.connect(on_failure)  # Connect the new error signal

    # 3. Start Loading
    loader.start()

    # 4. Enter Main Event Loop
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
