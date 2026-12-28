"""
Run one of the SIMPL pipeline GUI tools as a standalone process.

SolarViewer launches these in a separate process to avoid memory conflicts
between python-casacore and casatasks/casatools:

    python -m solar_radio_image_viewer.pipeline.launch <tool> [theme] [file]

A ``file`` is opened in the tool as it appears (all but the one that makes
dynamic spectra).

What the tool prints and logs is kept in a log of its own
(~/.solarviewer/logs/<tool>.log), which the main window reads if the tool ends
as it starts; an error in it is reported as in the main window (crash_handler).
"""

import os
import sys

# tool name -> (module in pipeline/, window class, accepts a ``theme`` kwarg)
TOOLS = {
    "dynamic_spectrum_viewer": ("view_dynamic_spectra_GUI", "MainWindow", True),
    "caltable_visualizer": ("caltable_visualizer", "VisualizationApp", False),
    "log_viewer": ("pipeline_logger_gui", "PipelineLoggerGUI", False),
    "create_dynamic_spectra": (
        "dynamic_spectra_dialog",
        "DynamicSpectraDialog",
        True,
    ),
}
# (as the tools' own windows are titled: the small window hands over to them)
TITLES = {
    "dynamic_spectrum_viewer": "Dynamic spectrum viewer",
    "caltable_visualizer": "Calibration tables",
    "log_viewer": "Log files",
    "create_dynamic_spectra": "Dynamic spectra from Measurement Sets",
}
# (and as they are called in a sentence)
NAMES = {
    "dynamic_spectrum_viewer": "the dynamic spectrum viewer",
    "caltable_visualizer": "the Calibration tables window",
    "log_viewer": "the Log files window",
    "create_dynamic_spectra": "the window that makes dynamic spectra",
}


def _starting_window(title):
    """A small empty window for the busy pill until the tool's own is up."""
    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QApplication, QStyle, QWidget

    window = QWidget()
    window.setWindowTitle(title)
    window.resize(460, 120)
    screen = QApplication.primaryScreen().availableGeometry()
    window.setGeometry(QStyle.alignedRect(Qt.LeftToRight, Qt.AlignCenter, window.size(), screen))
    window.show()
    QApplication.processEvents()
    return window


def _follow_main_window(tool, window):
    """Let the SolarViewer window that started the tool bring ``window`` to the
    front, give it its theme, and close it when it closes itself (which the
    tool may ask about: a job running). A window that has made a link of its
    own (the dynamic spectrum viewer) sees to all that itself."""
    from ..ui.styles import theme_manager
    from .viewer_link import ViewerLink

    if window.findChild(ViewerLink) is not None:
        return
    link = ViewerLink(tool, window)

    def obey(message):
        if message.get("raise"):
            if window.isMinimized():
                window.showNormal()
            window.raise_()
            window.activateWindow()
        if message.get("theme") in (theme_manager.DARK, theme_manager.LIGHT):
            theme_manager.set_theme(message["theme"])
        if message.get("close"):
            window.close()

    link.message.connect(obey)


def parse_args(argv):
    """(tool, theme, file to open or None) from the command line."""
    if not argv or argv[0] not in TOOLS:
        sys.exit(f"usage: launch.py {{{','.join(TOOLS)}}} [theme] [file]")
    tool = argv[0]
    theme = argv[1] if len(argv) > 1 and argv[1] else "dark"
    path = argv[2] if len(argv) > 2 and argv[2] else None
    return tool, theme, path


def main(argv=None):
    tool, theme, path = parse_args(sys.argv[1:] if argv is None else argv)

    # First of all: what goes wrong from here on is to be read afterwards
    from .. import app_logging, crash_handler

    app_logging.setup(app_logging.tool_log(tool))
    crash_handler.install_crash_handler(NAMES[tool])
    crash_handler.trace_native_crashes()

    # Clear opencv Qt paths before importing PyQt5
    for key in ["QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH"]:
        if key in os.environ:
            del os.environ[key]

    import importlib

    from PyQt5.QtCore import QTimer

    from ..ui.app import apply_theme, create_app
    from ..ui.busy import busy
    from ..ui.garbage import keep_what_is_loaded
    from ..ui.qt_exit import close_on_interrupt

    # The application first, as the tool takes a second or more to import
    # and nothing can show before there is one
    app = create_app(theme)
    module_name, class_name, takes_theme = TOOLS[tool]
    starting = _starting_window(TITLES[tool])
    with busy(f"Starting {NAMES[tool]}…", starting):
        window_class = getattr(
            importlib.import_module(f".{module_name}", __package__), class_name
        )
        apply_theme(app)  # (Matplotlib's colours, now that it is loaded)
        keep_what_is_loaded()
        window = window_class(theme=theme) if takes_theme else window_class()
        if path and hasattr(window, "open_first"):  # (it does not show itself empty before)
            window.open_first(path)
            path = None
    window.show()
    starting.close()
    crash_handler.set_main_window(window)  # (from here on an error is told, and the window stays)
    close_on_interrupt(window)
    _follow_main_window(tool, window)
    if path and hasattr(window, "openFile"):
        # Once the window is on screen, so its wait cursor and messages show
        QTimer.singleShot(0, lambda: window.openFile(path))
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
