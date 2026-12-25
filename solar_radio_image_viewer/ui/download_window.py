"""What the two downloader windows have in common: the form at the left, at
the right what it will get, which turns into the progress and the log of a
download, and the buttons below. The solar and the radio window
(solar_data_downloader_gui, radio_data_downloader_gui) add their form, their
summary and the thread that downloads."""

import logging
import os
import shutil
import time
import warnings
import weakref
from datetime import datetime, timedelta
from pathlib import Path

from PyQt5.QtCore import QEvent, QObject, QSettings, QSize, Qt, QTimer, QUrl
from PyQt5.QtGui import QDesktopServices, QIcon
from PyQt5.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QFrame,
    QGraphicsOpacityEffect,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .activity import Spinner, activity
from .date_picker import attach_date_picker
from .download_parts import (
    LOG_LINES_SHOWN,
    Timeline,
    _duration_text,
    _escape,
    _label,
    _muted,
    _short_home,
    _size_text,
    _switch,
    abandon,
    add_log_line,
    ask_in_background,
    render_log,
)
from .geometry import available_size
from .icons import themed_icon
from .styles import SPACE_L, SPACE_M, SPACE_S, SPACE_XS, set_hand_cursor, set_mono, set_tone, theme_manager, themed
from .widgets import elided_path, kicker, kicker_row, link_button, rule

logger = logging.getLogger(__name__)

TIME_FORMAT = "%Y-%m-%d %H:%M:%S"
TIME_HINT = "YYYY-MM-DD HH:MM:SS"
WIDTH = 840  # of both windows as they open, and at least
COUNT_DELAY_MS = 700  # the form settles this long before the archive is asked
LOOK_DELAY_MS = 200  # and before the folder is looked in
SCREEN_SHARE = 0.9  # of the screen's height a window takes by itself, at most
CANCELLED = "Download cancelled"  # the error of a download that was stopped
IN_FUTURE = "This window is in the future (the times are UTC)"


def link(target, text):
    """``text`` as a link of a rich text label, never broken over two lines."""
    text = _escape(text).replace(" ", "&nbsp;")
    return f"<a href='{target}' style='color:{theme_manager.palette['link']};text-decoration:none'>{text}</a>"


def facts(text):
    """``text``, facts with "·" between them, for a label that wraps: a line
    never begins with the "·", nor breaks within a short fact."""
    parts = [part.replace(" ", "\u00a0") if len(part) <= 16 else part for part in text.split(" · ")]
    return "\u00a0· ".join(parts)


def read_time(text, form):
    """The time that ``text`` gives in the ``form``; None when it is no time,
    or of a year no archive has (near those that Python's dates end with)."""
    try:
        moment = datetime.strptime(text.strip(), form)
    except ValueError:
        return None
    return moment if 1900 <= moment.year < 3000 else None


def plural(n, noun):
    """``n`` with its ``noun`` (one, several): "1 image", "13 images"."""
    return f"{n} {noun[n != 1]}"


def window_text(start, end):
    """A window's times: its day once where it is in one day."""
    if start.date() == end.date():
        return f"{start:%Y-%m-%d} · {start:%H:%M} to {end:%H:%M}"
    return f"{start:%Y-%m-%d %H:%M} to {end:%Y-%m-%d %H:%M}"


# ------------------------------------------------------------ what is here
_times_read = {}  # (path, modified, size) -> (first, last) time of the file, None without


def _file_times(path):
    """(first, last) time of what the FITS file ``path`` holds, or None, also
    for one that was cut off."""
    from astropy.io import fits

    from ..utils.whole_files import holds_its_data

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with fits.open(path, memmap=True, disable_image_compression=True) as hdul:
            if not holds_its_data(hdul):
                return None
            for hdu in hdul[:2]:  # (a compressed image's header is in the second)
                times = []
                for keys in (("DATE-OBS", "DATE_OBS", "DATE-BEG"), ("DATE-END", "DATE_END")):
                    text = next((str(hdu.header[k]) for k in keys if hdu.header.get(k)), "")
                    try:
                        times.append(datetime.fromisoformat(text.strip().rstrip("Z").replace("/", "-")[:19]))
                    except ValueError:
                        times.append(None)
                if times[0] is not None:
                    return times[0], max(times[0], times[1] or times[0])
    return None


def look_in_folder(folder, patterns, start, end, one_per_time):
    """What a download to ``folder`` meets there: ``files``, the FITS files
    (named as one of ``patterns``) with something of [start, end], in time
    order (``one_per_time``: an image prepared and as downloaded is one);
    ``free_mb``, the space left on its disk, None where that cannot be told."""
    folder = Path(folder)
    found = {}
    if folder.is_dir():
        for path in {p for pattern in patterns for p in folder.glob(pattern)}:
            try:
                about = path.stat()
                key = (str(path), about.st_mtime_ns, about.st_size)
                if key not in _times_read:
                    _times_read[key] = _file_times(path)
            except Exception as e:
                logger.debug("%s was not read: %s", path, e)
                continue
            times = _times_read[key]
            if times is not None and times[0] <= end and times[1] >= start:
                same = (times[0], "" if one_per_time else path.name)
                found[same] = max(found.get(same, (0, "")), (about.st_mtime_ns, str(path)))  # (the one prepared is newer)
    while not folder.exists() and folder != folder.parent:
        folder = folder.parent
    try:
        free = shutil.disk_usage(folder).free / 1024 ** 2
    except OSError:
        free = None
    return {"files": [found[t][1] for t in sorted(found)], "free_mb": free}


# ----------------------------------------------------------------- widgets
class QuietText(QTextEdit):
    """Small text without a frame that asks for ``lines`` lines and takes
    what more room there is."""

    def __init__(self, lines, parent=None):
        super().__init__(parent)
        self._lines = lines
        self.setObjectName("QuietLog")
        self.setReadOnly(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setLineWrapMode(QTextEdit.WidgetWidth)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setUndoRedoEnabled(False)  # (or every line ever shown is kept)
        self.document().setDocumentMargin(0)  # (in line with what is above)

    def sizeHint(self):
        return QSize(100, int((self._lines + 0.5) * self.fontMetrics().lineSpacing()))

    minimumSizeHint = sizeHint


class FolderField(QFrame):
    """The folder of a download: the one chosen, and what is added to it in
    a muted colour. Shortened to fit, whole in its tooltip; a click chooses
    another."""

    def __init__(self, choose, parent=None):
        super().__init__(parent)
        self.setObjectName("Field")
        self._choose = choose
        self._base = self._added = ""
        layout = QHBoxLayout(self)
        layout.setContentsMargins(SPACE_S, 0, SPACE_S, 0)
        self.label = set_mono(QLabel())
        self.label.setTextFormat(Qt.RichText)
        self.label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        layout.addWidget(self.label)
        self.setCursor(Qt.PointingHandCursor)

    def show_folder(self, base, added):
        self._base, self._added = base, added
        self.setToolTip(f"{base}{added}\nClick to choose another folder")
        self._write()

    def _write(self):
        shown = elided_path(self.label.fontMetrics(), _short_home(self._base) + self._added, max(0, self.label.width() - 2))
        base, added = shown, ""
        if self._added and shown.endswith(self._added):
            base, added = shown[: -len(self._added)], self._added
        palette = theme_manager.palette
        # (as dim as the rest while the form is locked)
        muted = palette["text_secondary" if self.isEnabled() else "disabled"]
        self.label.setText(_escape(base) + _muted(added, muted))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._write()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.EnabledChange:
            self._write()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(event.pos()):
            self._choose()


class LinkText(QLabel):
    """Rich text that wraps. The Tab key reaches the links in it, and passes
    it by when there are none."""

    def __init__(self, role=""):
        super().__init__()
        self.setObjectName(role)
        self.setTextFormat(Qt.RichText)
        self.setWordWrap(True)
        self.setTextInteractionFlags(Qt.LinksAccessibleByMouse | Qt.LinksAccessibleByKeyboard)
        self.setFocusPolicy(Qt.NoFocus)

    def setText(self, text):
        super().setText(text)
        self.setFocusPolicy(Qt.StrongFocus if "<a " in text else Qt.NoFocus)


class FormArea(QScrollArea):
    """The form: as high as all it holds, and scrolled on a screen too low
    for that."""

    def __init__(self, form):
        super().__init__()
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setFocusPolicy(Qt.NoFocus)
        self.setWidget(form)

    def sizeHint(self):
        return self.widget().sizeHint()

    def minimumSizeHint(self):
        return self.widget().minimumSizeHint()

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self.widget().layout().totalHeightForWidth(width)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.LayoutRequest and watched is self.widget():
            self.updateGeometry()  # (a scroll area does not tell the window)
        return super().eventFilter(watched, event)


class SwitchText(QLabel):
    """The words beside a switch: a click on them turns it, as on the words
    of a check box."""

    def __init__(self, switch, text="", role=None, parent=None):
        super().__init__(text, parent)
        self._switch = switch
        if role:
            self.setObjectName(role)
        self.setCursor(Qt.PointingHandCursor)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(event.pos()):
            self._switch.click()


# -------------------------------------------------------------- the window
class DownloadWindow(QDialog):
    """A downloader's window. A subclass gives the names below, calls
    ``_assemble`` once its own state is there, and says in its methods what
    its form asks for."""

    SETTINGS_GROUP = ""  # in the application's settings
    OPENS_IN = ""  # where a download opens when done
    OPEN_TEXT, OPEN_TIP = "", ""  # the button that opens it
    RESULTS = ("file", "files")  # what a download gives
    TILES = ("Fetched", "Processed")  # the figures of the progress page
    SUMMARY_ROWS = ()  # the summary's names, in order
    PATTERNS = ("*.fits",)  # the names of the files a download writes
    ONE_PER_TIME = True  # two files of one time are the same image, prepared and not
    STOP_WAIT_MS = 0  # how long closing waits for a stopped download

    _windows = weakref.WeakSet()  # every downloader, for the viewer they close with

    def __init__(self, title, viewer, initial_datetime):
        # A window of its own, not owned by the viewer, so either can be in
        # front and it shows in the task switcher
        super().__init__(None)
        self.setWindowTitle(title)
        self.setWindowFlags(Qt.Window | Qt.WindowMinMaxButtonsHint | Qt.WindowCloseButtonHint)
        self.setModal(False)
        self.viewer = viewer
        self.initial_datetime = initial_datetime
        self.settings = QSettings("SolarViewer", "SolarViewer")
        self.download_worker = None
        self.files = []  # what the last download gave
        self._phase = "form"  # then "running", and "ended" until the form changes
        self._ended_form = None  # the form of the download that ended
        self._stopping = False
        self._started = None
        self._log_file = None
        self._log_path = ""
        self._log_lines = []
        self._fetched = self._processed = self._total = 0
        self._unit = ("file", "files")  # what the running download counts
        self._waiting_for = ""  # what a download with no figures yet is waiting for
        self._estimate = {}
        self._found = None  # (request key, answer) once the archive has answered
        self._failed = None  # (request key, why) when it did not
        self._count_key = None  # the request the archive is being asked about
        self._count_worker = None
        self._here = None  # ((folder, start, end), what look_in_folder found)
        self._here_key = None
        self._here_worker = None
        self._updating = False
        self._closing = False
        self._window_seconds = 3600
        self._options_open = False
        self._grown = (0, 0)  # the window's height before and after the options opened
        self.base_dir = self._setting("base_dir", os.path.join(os.path.expanduser("~"), "solar_data"))
        self._windows.add(self)

    def _assemble(self):
        outer = QVBoxLayout(self)
        outer.setSizeConstraint(QVBoxLayout.SetNoConstraint)  # (_fit_height says how low the window may be)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        self.form_area = FormArea(self._build_form())
        body.addWidget(self.form_area, 5)
        body.addWidget(self._build_side(), 3)
        outer.addLayout(body, 1)
        outer.addWidget(self._build_footer(), 0)
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)
        self._count_timer = QTimer(self)
        self._count_timer.setSingleShot(True)
        self._count_timer.setInterval(COUNT_DELAY_MS)
        self._count_timer.timeout.connect(self._ask_archive)
        self._here_timer = QTimer(self)
        self._here_timer.setSingleShot(True)
        self._here_timer.setInterval(LOOK_DELAY_MS)
        self._here_timer.timeout.connect(self._look_now)
        self._set_phase("form")

    def _ready(self):
        """The form is filled: the theme's part of the texts, the cursors and
        the window's size."""
        themed(self, self._restyle)
        set_hand_cursor(self)
        for widget in self.findChildren(QWidget):
            widget.ensurePolished()  # (its font decides how high it is)
        self._lay_out()
        width = max(WIDTH, self.layout().totalMinimumSize().width())  # (more with a larger font)
        width = min(width, available_size(self).width())
        self.setMinimumWidth(width)
        self.resize(width, 1)
        self._fit_height()

    def _restyle(self, _palette):
        """Rich text and the log hold the theme's colours: they are written again."""
        self._show_options_chevron()
        self.update_summary()
        if self._phase != "form":
            self._render_progress()
            render_log(self.log_view, self._log_lines)

    # -------------------------------------------------------- the height
    def _fit_height(self):
        """Never lower than what the window holds, whose height goes with its
        width (the texts wrap)."""
        need = self.layout().totalHeightForWidth(self.width())
        need = min(need, int(available_size(self).height() * SCREEN_SHARE))
        if need != self.minimumHeight():
            self.setMinimumHeight(need)  # (a lower window grows with it)

    def event(self, event):
        handled = super().event(event)
        if event.type() == QEvent.LayoutRequest and self.layout() is not None:
            self._fit_height()  # something in it has changed its size
        return handled

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width() and self.layout() is not None:
            self._fit_height()

    def toggle_options(self):
        """Show or hide the processing's options; the window grows with them
        when it has no room, and is as it was without them."""
        self._options_open = not self._options_open
        before, lowest = self.height(), self.height() == self.minimumHeight()
        self._show_options()
        self._show_options_chevron()
        self._lay_out()
        self._fit_height()
        if self._options_open:
            self._grown = (before, self.height())
            QTimer.singleShot(0, self._show_opened)  # (once the form has its new height)
        elif lowest or before == self._grown[1]:  # (not made larger in between)
            self.resize(self.width(), min(before, self._grown[0]))

    def _show_opened(self):
        self.form_area.ensureWidgetVisible(self.options_row, 0, SPACE_L)

    def _lay_out(self):
        """Have the layouts measured now, the inner ones first: the window's
        height counts what has just changed."""
        for widget in reversed([self, *self.findChildren(QWidget)]):
            if widget is self.form_area:
                widget.updateGeometry()
            elif widget.layout() is not None:
                widget.layout().activate()

    def _show_options(self):
        self.options_row.setVisible(self._options_open)

    def _show_options_chevron(self):
        self.options_link.setIcon(QIcon(themed_icon("spinbox_up.png" if self._options_open else "spinbox_down.png")))
        self.options_link.setToolTip("Hide the options" if self._options_open else "Show what is done to the files, to choose")

    # ---------------------------------------------------------- settings
    def _setting(self, key, default):
        value = self.settings.value(f"{self.SETTINGS_GROUP}/{key}", default)
        if isinstance(default, bool):
            return value in (True, "true", "1", 1)
        return value

    def _save_settings(self):
        values = dict(self.kept_settings(), base_dir=self.base_dir)
        if self.viewer is not None:
            values["open_when_done"] = self.open_switch.isChecked()
        for key, value in values.items():
            self.settings.setValue(f"{self.SETTINGS_GROUP}/{key}", value)

    def kept_settings(self):
        """{name: value} of the form that the next window starts with."""
        return {}

    # ------------------------------------------------- pieces of the form
    def _time_fields(self, start, end):
        """The start and end of the window, with a calendar; their layout."""
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(SPACE_S)
        grid.setVerticalSpacing(SPACE_XS)
        self.start_edit, self.end_edit = QLineEdit(), QLineEdit()
        self._show_times(start, end)
        about = (("Start", self.start_edit, self._start_edited, "The end moves with it"),
                 ("End", self.end_edit, self._end_edited, "Sets how long the window is"))
        for col, (name, edit, edited, tip) in enumerate(about):
            grid.addWidget(_label(name, "Meta"), 0, col)
            set_mono(edit, small=True)
            edit.setPlaceholderText(TIME_HINT)
            edit.setToolTip(f"UTC, as {TIME_HINT} (Alt+Down: calendar)\n{tip}")
            edit.setAccessibleName(f"{name}, UTC")
            edit.textEdited.connect(edited)
            grid.addWidget(edit, 1, col)
        until_now = ("Until now", "Moves the whole window, so that it ends now",
                     lambda: datetime.utcnow() - timedelta(seconds=self._window_seconds))
        attach_date_picker(self.start_edit, self._start_edited, band=lambda: self.range_times()[1], now=until_now)
        attach_date_picker(self.end_edit, self._end_edited, band=lambda: self.range_times()[0])
        return grid

    def _folder_row(self):
        row = QHBoxLayout()
        row.setSpacing(SPACE_S)
        self.folder_field = FolderField(self.browse_output_dir)
        row.addWidget(self.folder_field, 1)
        self.browse_button = QPushButton("Browse…")
        self.browse_button.setAutoDefault(False)
        self.browse_button.setToolTip("Choose the folder the downloads are saved under,\neach in a folder of its day and instrument")
        self.browse_button.clicked.connect(self.browse_output_dir)
        row.addWidget(self.browse_button)
        return row

    def _processing_card(self, switch):
        """One card: ``switch`` with what it does beside it, and under it its
        options (in ``options_grid``), behind the link "Options"."""
        card = QFrame()
        card.setObjectName("Surface")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACE_M, SPACE_S, SPACE_M, SPACE_S)
        layout.setSpacing(SPACE_S)
        self.processing_row = QWidget()
        row = QGridLayout(self.processing_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.setHorizontalSpacing(SPACE_S)
        row.setVerticalSpacing(0)
        self.processing_title = SwitchText(switch)
        self.processing_title.setTextFormat(Qt.RichText)
        self.processing_title.setWordWrap(True)
        self.options_link = link_button("Options", self.toggle_options)
        self.options_link.setAutoDefault(False)
        self.options_link.setLayoutDirection(Qt.RightToLeft)  # the chevron after the word
        self.options_link.setIconSize(QSize(10, 10))
        self.processing_desc = _label("", "Meta")
        self.processing_desc.setWordWrap(True)
        self.processing_desc.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self._describe_in(2)
        row.addWidget(switch, 0, 0)
        row.addWidget(self.processing_title, 0, 1)
        row.addWidget(self.options_link, 0, 2)
        row.addWidget(self.processing_desc, 1, 1, 1, 2)
        row.setColumnStretch(1, 1)
        layout.addWidget(self.processing_row)
        self.options_row = QWidget()
        self.options_grid = QGridLayout(self.options_row)
        self.options_grid.setContentsMargins(switch.sizeHint().width() + SPACE_S, 0, 0, 0)  # (under the title)
        self.options_grid.setHorizontalSpacing(SPACE_M)
        self.options_grid.setVerticalSpacing(SPACE_S)
        self.options_grid.setColumnStretch(2, 1)
        self.options_row.hide()
        layout.addWidget(self.options_row)
        return card

    def _describe_in(self, lines):
        """Keep room for ``lines`` lines of description, so that the form does
        not move when it takes fewer."""
        self.processing_desc.ensurePolished()  # (in the font the stylesheet gives it)
        self.processing_desc.setMinimumHeight(self.processing_desc.fontMetrics().size(0, "\n".join("X" * lines)).height())

    def range_times(self):
        """(start, end) as the two fields hold them, None where one is not a
        time."""
        return tuple(read_time(edit.text(), TIME_FORMAT) for edit in (self.start_edit, self.end_edit))

    def _range_problem(self):
        """What is wrong with the two fields, or ""; the wrong one is marked."""
        start, end = self.range_times()
        backwards = start is not None and end is not None and end <= start
        set_tone(self.start_edit, "error" if start is None else None)
        set_tone(self.end_edit, "error" if end is None or backwards else None)
        if start is None or end is None:
            return f"Write the {'start' if start is None else 'end'} as {TIME_HINT}"
        return "The end has to be after the start" if backwards else ""

    def set_window(self, start, end):
        """Show the time range from ``start`` to ``end``."""
        self._show_times(start, end)
        self.update_summary()

    def _show_times(self, start, end):
        for edit, moment in ((self.start_edit, start), (self.end_edit, end)):
            edit.setText(moment.strftime(TIME_FORMAT))
            edit.setCursorPosition(0)  # (a narrow field shows its beginning)
        self._window_seconds = (end - start).total_seconds()

    def _start_edited(self, _text):
        start, _ = self.range_times()
        if start is not None:  # the end keeps its distance
            self.end_edit.setText((start + timedelta(seconds=self._window_seconds)).strftime(TIME_FORMAT))
            self.end_edit.setCursorPosition(0)
        self.update_summary()

    def _end_edited(self, _text):
        start, end = self.range_times()
        if start is not None and end is not None and end > start:
            self._window_seconds = (end - start).total_seconds()
        self.update_summary()

    def browse_output_dir(self):
        start = self.base_dir
        while start and not os.path.isdir(start) and start != os.path.dirname(start):
            start = os.path.dirname(start)
        path = QFileDialog.getExistingDirectory(self, "Save downloads under", start, QFileDialog.ShowDirsOnly)
        if path:
            self.base_dir = path
            self.update_summary()

    @staticmethod
    def _pick(buttons, chosen, then=None):
        for button in buttons:
            button.setChecked(button is chosen)
        if then is not None:
            then()

    # --------------------------------------------------- the side column
    def _build_side(self):
        side = QFrame()
        side.setObjectName("SidePanel")
        side.setMinimumWidth(300)
        layout = QVBoxLayout(side)
        layout.setContentsMargins(0, 0, 0, 0)
        self.side_pages = QStackedWidget()
        self.side_pages.addWidget(self._build_summary())
        self.side_pages.addWidget(self._build_progress())
        layout.addWidget(self.side_pages)
        return side

    def _summary_head(self):
        """The top of the summary: how much there is, the line under it and
        the details. (page, layout)"""
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(SPACE_L, SPACE_L, SPACE_L, SPACE_L)
        layout.setSpacing(SPACE_M)
        layout.addWidget(kicker("You'll get"))
        head = QVBoxLayout()
        head.setSpacing(SPACE_XS)
        self.count_label = _label("", "DialogTitle")
        self.size_label = LinkText("Hint")
        self.size_label.linkActivated.connect(self._summary_link)
        count_row = QHBoxLayout()
        count_row.setSpacing(SPACE_S)
        count_row.addWidget(self.count_label)
        # sized to the count's capitals in the font the stylesheet gives it
        self.count_label.ensurePolished()
        self.archive_spinner = Spinner(max(12, int(self.count_label.fontMetrics().capHeight() * 0.9)))
        self.archive_spinner.setToolTip("Asking the archive what it holds")
        count_row.addWidget(self.archive_spinner, 0, Qt.AlignVCenter)
        count_row.addStretch()
        head.addLayout(count_row)
        head.addWidget(self.size_label)
        layout.addLayout(head)
        grid = QGridLayout()
        grid.setHorizontalSpacing(SPACE_M)
        grid.setVerticalSpacing(SPACE_XS)
        self.summary_values = {}
        for i, key in enumerate((*self.SUMMARY_ROWS, "On disk")):
            name, value = _label(key, "Hint"), LinkText()
            value.linkActivated.connect(self._summary_link)
            grid.addWidget(name, i, 0, Qt.AlignTop)
            grid.addWidget(value, i, 1)
            self.summary_values[key] = (name, value)
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)
        return page, layout

    def _put(self, row, value, title=None):
        """``value`` (rich text) in the summary's ``row``, hidden without."""
        name, label = self.summary_values[row]
        if title:
            name.setText(title)
        name.setVisible(bool(value))
        label.setVisible(bool(value))
        label.setText(value or "")

    def _timeline_box(self):
        """The files across the window, with the window's ends."""
        self.timeline_box = QWidget()
        layout = QVBoxLayout(self.timeline_box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE_XS)
        layout.addWidget(rule())
        layout.addSpacing(SPACE_S)
        self.timeline_name = _label("", "Meta")
        layout.addWidget(self.timeline_name)
        self.timeline = Timeline()
        layout.addWidget(self.timeline)
        ends = QHBoxLayout()
        self.timeline_start = _label("", "Meta", mono=True)
        self.timeline_end = _label("", "Meta", mono=True)
        ends.addWidget(self.timeline_start)
        ends.addStretch()
        ends.addWidget(self.timeline_end)
        layout.addLayout(ends)
        return self.timeline_box

    def _show_ends(self, start, end):
        form = "%H:%M" if start.date() == end.date() else "%m-%d %H:%M"
        self.timeline_start.setText(start.strftime(form))
        self.timeline_end.setText(end.strftime(form))

    def _summary_link(self, target):
        """A link of the summary was pressed."""
        if target == "ask":
            self.ask_again()
        elif target == "open here":
            self._open(self._here[1]["files"][0])
        elif target == "folder":
            self._show_in_files(self.output_dir())

    def _build_progress(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(SPACE_L, SPACE_L, SPACE_L, SPACE_L)
        layout.setSpacing(SPACE_M)
        head, self.elapsed_label = kicker_row("Downloading", "0:00 elapsed")
        self.progress_kicker = head.findChild(QLabel, "Kicker")
        set_mono(self.elapsed_label)
        layout.addWidget(head)
        block = QVBoxLayout()
        block.setSpacing(SPACE_XS)
        numbers = QHBoxLayout()
        numbers.setSpacing(SPACE_S)
        self.progress_count = _label("", "DialogTitle")
        self.progress_count.setTextFormat(Qt.RichText)
        self.progress_left = _label("", "Hint")
        numbers.addWidget(self.progress_count)
        numbers.addWidget(self.progress_left, 0, Qt.AlignBottom)
        numbers.addStretch()
        block.addLayout(numbers)
        self.progress_bar = QProgressBar()
        self.progress_bar.setObjectName("ThinProgress")
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setRange(0, 100)
        block.addWidget(self.progress_bar)
        self.outcome_label = _label("", "Hint")  # what became of a download that has ended
        self.outcome_label.setWordWrap(True)
        self.outcome_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        block.addWidget(self.outcome_label)
        layout.addLayout(block)
        self.tiles = QWidget()
        tiles = QHBoxLayout(self.tiles)
        tiles.setContentsMargins(0, 0, 0, 0)
        tiles.setSpacing(SPACE_S)
        self.tile_values = {}
        for name in self.TILES:
            tile = QFrame()
            tile.setObjectName("Tile")
            tile_layout = QVBoxLayout(tile)
            tile_layout.setContentsMargins(SPACE_S, SPACE_XS, SPACE_S, SPACE_XS)
            tile_layout.setSpacing(0)
            tile_layout.addWidget(_label(name, "Meta"))
            value = _label("—", "Mono")
            tile_layout.addWidget(value)
            self.tile_values[name] = value
            tiles.addWidget(tile, 1)
        layout.addWidget(self.tiles)
        layout.addWidget(rule())
        self.log_view = QuietText(6)
        self.log_view.setAccessibleName("Log, newest first")
        layout.addWidget(self.log_view, 1)
        self.log_link = QPushButton("Full log")
        self.log_link.setObjectName("SmallLink")
        self.log_link.setAutoDefault(False)
        self.log_link.clicked.connect(self.open_log)
        layout.addWidget(self.log_link, 0, Qt.AlignLeft)
        return page

    # ------------------------------------------------------- the buttons
    def _build_footer(self):
        footer = QFrame()
        footer.setObjectName("CanvasBar")
        footer.setFixedHeight(52)
        layout = QHBoxLayout(footer)
        layout.setContentsMargins(SPACE_L, 0, SPACE_L, 0)
        layout.setSpacing(SPACE_S)
        self.open_switch = _switch(self.viewer is not None and self._setting("open_when_done", True))
        self.open_label = SwitchText(self.open_switch, f"Opens in {self.OPENS_IN} when done", "Meta")
        for widget in (self.open_label, self.open_switch):
            widget.setToolTip(self.OPEN_TIP)
        self.open_switch.setAccessibleName(self.open_label.text())
        layout.addWidget(self.open_label)
        layout.addWidget(self.open_switch)
        layout.addStretch()

        def button(text, slot, role="", tip=""):
            made = QPushButton(text)
            made.setObjectName(role)
            made.setAutoDefault(False)
            made.setToolTip(tip)
            made.clicked.connect(slot)
            layout.addWidget(made)
            return made

        self.background_button = button(
            "Run in background", self.hide, "GhostButton",
            "Hide this window; it comes back when the download is done, or from the Download menu (Esc)")
        self.folder_button = button("Show folder", self.show_folder, "GhostButton")
        self.cancel_button = button("Cancel", self.close, "GhostButton", "Close this window (Esc)")
        self.stop_button = button("Stop", self.cancel_download)
        self.download_button = button("Download", self.start_download)
        self.open_button = button(self.OPEN_TEXT, self.open_in_viewer, tip=self.OPEN_TIP)
        return footer

    def _set_phase(self, phase):
        """The side and the buttons of the ``phase``: "form" (what a download
        would get), "running", or "ended" (what became of it)."""
        self._phase = phase
        running, ended = phase == "running", phase == "ended"
        can_open = ended and bool(self.files) and self.viewer is not None
        self.side_pages.setCurrentIndex(0 if phase == "form" else 1)
        for button in (self.background_button, self.stop_button):
            button.setVisible(running)
        for button in (self.cancel_button, self.download_button):
            button.setVisible(not running)
        self.stop_button.setEnabled(running and not self._stopping)
        self.stop_button.setToolTip("Stopping…" if self._stopping else "Stop the download; the files that have arrived stay in the folder")
        self.folder_button.setVisible(ended and bool(self.files or self._left()))
        self.open_button.setVisible(can_open)
        for widget in (self.open_label, self.open_switch):  # (once open, room for the buttons)
            widget.setVisible(self.viewer is not None and not can_open)
        main = self.open_button if can_open else self.download_button
        for button in (self.open_button, self.download_button):
            role = "PrimaryButton" if button is main else ""
            if button.objectName() != role:
                button.setObjectName(role)
                button.style().unpolish(button)
                button.style().polish(button)
        main.setDefault(True)

    def _show_ended(self):
        """After a download: its page stays until the form asks for something
        else. Returns whether it is shown."""
        if self._phase != "ended":
            return False
        if self._form() == self._ended_form:
            return True
        self._set_phase("form")
        return False

    def _form(self):
        """All that a download is asked, to tell whether the form has
        changed; None while it asks for nothing."""
        start, end = self.times()
        if start is None or end is None or end <= start:
            return None
        return self.get_download_parameters()

    # -------------------------------------------------- the archive's part
    def ask_again(self):
        """Ask the archive once more, at once."""
        self._stop_count()
        self._found = self._failed = None
        self.update_summary()
        self._ask_archive()

    def _stop_count(self):
        self._count_timer.stop()

    def showEvent(self, event):
        super().showEvent(event)
        if self._count_key is not None and self._found is None and self._failed is None and self._count_worker is None:
            self._count_timer.start()
        if self._here_key is not None and self._here_worker is None:
            self._here_timer.start()

    # ----------------------------------------------------- what is here
    def _look_in_folder(self, start, end):
        """Look for what is here already, off the window's thread, when the
        folder or the window has changed."""
        key = (self.output_dir(), start, end)
        if key != self._here_key:
            self._here_key = key
            self._here_timer.start()
        self._show_here()

    def _look_now(self):
        key = self._here_key
        if key is None or not self.isVisible():
            return
        if self._here_worker is not None:
            self._here_worker.stopped = True
        self._here_worker = ask_in_background(
            key, lambda: look_in_folder(key[0], self.PATTERNS, *key[1:], self.ONE_PER_TIME), self._folder_answered)

    def _folder_answered(self, key, answer):
        if key != self._here_key:
            return
        self._here_worker = None
        if isinstance(answer, Exception):
            logger.debug("The folder was not read: %s", answer)
            answer = {"files": [], "free_mb": None}
        self._here = (key, answer)
        self.update_summary()

    def _show_here(self):
        files = self._here[1]["files"] if self._here and self._here[0] == self._here_key else []
        text = ""
        if files:
            text = _escape(f"{plural(len(files), self.RESULTS)} of this window") + "<br>"
            text += link("open here", "Open") + " · " if self.viewer is not None else ""
            text += link("folder", "Show folder")
        self._put("On disk", text)

    def _short_of_space(self, size_mb):
        """What to say when the disk has no room for ``size_mb``, else ""."""
        free = self._here[1]["free_mb"] if self._here and self._here[0] == self._here_key else None
        if free is None or not size_mb or size_mb < free:
            return ""
        return f"The folder's disk has {_size_text(free)} free"

    def _folder_problem(self):
        """Why nothing can be saved in the folder, or ""."""
        folder = self.base_dir
        while folder and not os.path.exists(folder) and folder != os.path.dirname(folder):
            folder = os.path.dirname(folder)
        if folder and os.path.isdir(folder) and os.access(folder, os.W_OK):
            return ""
        return f"Cannot write to {_short_home(self.base_dir)}: choose another folder"

    # ----------------------------------------------------------- download
    def start_download(self):
        self.update_summary()
        if not self.download_button.isEnabled():
            return
        self._stop_count()
        self._save_settings()
        params = self.get_download_parameters()
        folder = params["output_dir"]
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError as e:
            if self._phase == "ended":  # (its page would hide what is said here)
                self._set_phase("form")
                self.update_summary()
            set_tone(self.size_label, "error")
            self.size_label.setText(_escape(f"Cannot make the folder: {e.strerror or e}"))
            return
        self.files = []
        self._stopping = False
        self._fetched = self._processed = 0
        self._waiting_for = ""
        self._total = self._estimate.get("units") or self._estimate.get("files") or 0
        self._started = time.time()
        self._log_lines = []
        self.log_view.clear()
        self._log_path = os.path.join(folder, "download.log")
        try:
            self._log_file = open(self._log_path, "a", encoding="utf-8")
            asked = {k: v for k, v in params.items() if k != "email"}  # (the folder may be passed on)
            self._log_file.write(f"\n# {datetime.utcnow():%Y-%m-%d %H:%M:%S} UTC  {self.request_name()}  {asked}\n")
        except OSError as e:
            logger.warning("No log file: %s", e)
            self._log_file = None
        self.log_link.setVisible(self._log_file is not None)
        self.log_link.setToolTip(f"Open {_short_home(self._log_path)}")
        self.folder_button.setToolTip(f"Open {_short_home(folder)}")
        self._begin()
        self.progress_kicker.setText("DOWNLOADING")
        self.outcome_label.hide()
        self._set_phase("running")
        self._set_form_locked(True)
        self._render_progress()
        self._tick()
        self._timer.start()
        self.download_worker = self._make_worker(params)
        self.download_worker.start()

    def _begin(self):
        """A download is about to start: a subclass sets what it counts."""

    def _set_form_locked(self, locked):
        self.form.setEnabled(not locked)
        if locked:
            effect = QGraphicsOpacityEffect(self.form)
            effect.setOpacity(0.45)
            self.form.setGraphicsEffect(effect)
        else:
            self.form.setGraphicsEffect(None)
        self.update_summary()  # (its rich text is written in colours of its own)

    def _tick(self):
        if self._started is None:
            return
        elapsed = int(time.time() - self._started)
        self.elapsed_label.setText(f"{elapsed // 60}:{elapsed % 60:02d} elapsed")

    def is_downloading(self):
        return self.download_worker is not None and self.download_worker.isRunning()

    def cancel_download(self):
        if self.is_downloading() and not self._stopping:
            self._stopping = True
            self.download_worker.cancel()
            self.progress_kicker.setText("STOPPING…")
            self._set_phase("running")
            self._render_progress()

    def _render_progress(self):
        secondary = theme_manager.palette["text_secondary"]
        if self._phase == "ended":
            n = len(self.files)
            if n:
                text = f"{n}" + _muted(f" {self.RESULTS[n != 1]}", secondary)
            elif self._fetched:
                text = f"{self._fetched}" + _muted(f" / {max(self._total, self._fetched)} {self._unit[1]}", secondary)
            else:
                text = "Nothing downloaded"
            self.progress_count.setText(text)
            self.progress_left.setText("")
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(100 if n else self._percent())
        else:
            total = max(self._total, self._fetched, self._processed)
            of = f" / {total} {self._unit[total != 1]}" if total else f" {self._unit[1]} so far"
            self.progress_count.setText(f"{self._fetched}" + _muted(of, secondary))
            left = self._seconds_left(total)
            if self._stopping:
                self.progress_left.setText("")
            elif left is None:
                self.progress_left.setText(self._waiting_for)
            else:
                self.progress_left.setText(f"≈ {_duration_text(left)} left" if left > 5 else "almost done")
            if self._stopping or not (self._fetched or self._processed):  # at 0 % it would look stuck
                self.progress_bar.setRange(0, 0)  # busy
            else:
                self.progress_bar.setRange(0, 100)
                self.progress_bar.setValue(self._percent())
        self.tiles.setVisible(self._phase != "ended" or bool(self._fetched))
        self._render_tiles()

    def _steps(self):
        """How many times each file is counted: once fetched, once processed."""
        return 2

    def _percent(self):
        total = self._steps() * max(self._total, self._fetched, self._processed)
        return int(100 * (self._fetched + self._processed) / total) if total else 0

    def _seconds_left(self, total):
        if not (total and self._started and self._fetched):
            return None
        return (time.time() - self._started) / self._fetched * (total - self._fetched)

    def _render_tiles(self):
        fetched, processed = self.TILES
        self.tile_values[fetched].setText(str(self._fetched))
        self.tile_values[processed].setText(str(self._processed) if self._processed or self._fetched else "—")

    def _log(self, message, status="", whole=None):
        """Add a line on top of the log: the time, the message and a short
        status at the right. The log file gets ``whole`` where the line is a
        short form of it."""
        now = datetime.utcnow()
        if self._log_file is not None:
            try:
                self._log_file.write(f"{now:%H:%M:%S}  {whole or f'{message}  {status}'.rstrip()}\n")
                self._log_file.flush()
            except OSError:
                pass
        self._log_lines.insert(0, (f"{now:%H:%M}", message, status))
        del self._log_lines[LOG_LINES_SHOWN:]
        add_log_line(self.log_view, self._log_lines[0])

    def _close_log(self):
        if self._log_file is not None:
            try:
                self._log_file.close()
            except OSError:
                pass
            self._log_file = None

    def _finish(self, kicker_text, said="", tone=None, again="Try again"):
        """A download has ended: ``said`` is what became of it, ``again`` what
        the download button offers now."""
        self._timer.stop()
        self._tick()
        self._started = None
        self._stopping = False
        self._waiting_for = ""
        self._close_log()
        self._here_key = None  # the folder has changed
        self._ended_form = self._form()
        self._set_form_locked(False)
        self.progress_kicker.setText(kicker_text.upper())
        set_tone(self.outcome_label, tone)
        self.outcome_label.setText(said)
        self.outcome_label.setVisible(bool(said))
        self._set_phase("ended")
        self._render_progress()
        self.cancel_button.setText("Close")
        self.download_button.setText(again)
        self.download_button.setEnabled(True)
        self.download_button.setToolTip("")
        if not self.isVisible():  # run in the background: come back
            self.show()
            self.raise_()

    def _left(self):
        """What a download that was stopped leaves in the folder, in words;
        "" when that is nothing."""
        return "What has arrived stays in the folder" if self._fetched else ""

    def download_error(self, message):
        """The download has ended without a result: stopped, or for the
        reason ``message``."""
        if message == CANCELLED:
            self._log("Stopped")
            self._finish("Stopped", self._left() or "Nothing was saved")
        else:
            self._log(message, "failed")
            self._finish("Failed", message, "error")

    def _open_when_done(self):
        if self.viewer is not None and self.open_switch.isChecked():
            self.open_in_viewer()

    def open_in_viewer(self):
        """Open what the download gave in the viewer this window came from."""
        if self.files:
            self._open(self.files[0])

    def _open(self, path):
        if self.viewer is None:
            return
        try:
            with activity(f"Opening {os.path.basename(path)} in {self.OPENS_IN}…", self, blocking=False):
                self._show_in_viewer(path)
        except Exception as e:
            logger.exception("Could not open %s", path)
            self._log(f"Could not open {os.path.basename(path)} in {self.OPENS_IN}: {e}", "failed")

    def show_folder(self):
        self._show_in_files(os.path.dirname(self.files[0]) if self.files else self.output_dir())

    def _show_in_files(self, folder):
        QDesktopServices.openUrl(QUrl.fromLocalFile(folder))

    def open_log(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(self._log_path))

    # ------------------------------------------------------------ closing
    def reject(self):
        """Esc: as the window's ×, but a download goes on in the background."""
        if self._closing:
            super().reject()
        elif self.is_downloading():
            self.hide()
        else:
            self.close()

    def hideEvent(self, event):
        super().hideEvent(event)
        if self.is_downloading() and not event.spontaneous() and hasattr(self.viewer, "statusBar"):
            self.viewer.statusBar().showMessage(
                f"Downloading {self.request_name()} in the background; the window comes back when it is done", 10000)

    def closeEvent(self, event):
        """The window's ×: a running download is asked about."""
        if self.is_downloading():
            answer = ask_about([self], self)
            if answer != "stop":
                event.ignore()
                if answer == "background" and self.is_downloading():  # (it may have ended meanwhile)
                    self.hide()
                return
        self.stop_work()
        self._closing = True
        try:
            super().closeEvent(event)  # (QDialog's calls reject(), which hides)
        finally:
            self._closing = False

    def work_to_stop(self):
        """What closing the window stops, for SolarViewer to ask about as it closes."""
        if not self.is_downloading():
            return ""
        return f"{self.request_name()} is still downloading (the files that have arrived stay)"

    def stop_work(self):
        """Stop what runs for this window, its download too. What has arrived
        stays in the folder."""
        self._stop_count()
        self._here_timer.stop()
        if self._here_worker is not None:
            self._here_worker.stopped = True
            self._here_worker = None
        if self.is_downloading():
            # Its signals go too: the end of the download would reopen the window
            worker, self.download_worker = self.download_worker, None
            abandon(worker)
            if self.STOP_WAIT_MS:
                worker.wait(self.STOP_WAIT_MS)
            self._started = None
            self._stopping = False
            self._timer.stop()
            self._set_form_locked(False)
            self._set_phase("form")
        self._close_log()
        self._save_settings()


def ask_about(windows, closing):
    """Ask what to do with the downloads of ``windows`` as ``closing`` is
    closed: "stop", "background" (offered where the window alone goes) or
    None to leave everything as it is."""
    alone = closing in windows
    box = QMessageBox(closing)
    box.setIcon(QMessageBox.Question)
    names = sorted(w.request_name() for w in windows)
    box.setWindowTitle("Stop the download?" if len(names) == 1 else "Stop the downloads?")
    said = " and ".join(names) + (" is" if len(names) == 1 else " are")
    box.setText(f"{said} still downloading.")
    box.setInformativeText(
        "It can go on in the background: its window comes back when it is done." if alone
        else f"Closing stops {'it' if len(names) == 1 else 'them'}. The files that have arrived stay in their folder.")
    stop = box.addButton("Stop and close", QMessageBox.AcceptRole)
    background = box.addButton("Run in background", QMessageBox.ActionRole) if alone else None
    cancel = box.addButton("Cancel", QMessageBox.RejectRole)
    box.setDefaultButton(background or cancel)
    box.setEscapeButton(cancel)
    for button in box.buttons():
        # (as wide as its words: the style's own minimum lets a small box cut them)
        button.ensurePolished()
        button.setMinimumWidth(button.sizeHint().width())
    box.exec_()
    pressed = box.clickedButton()
    if pressed is stop:
        return "stop"
    return "background" if background is not None and pressed is background else None


class CloseWithViewer(QObject):
    """Closes a downloader with the window that opened it (the downloader is
    a window of its own, so Qt does not do it). Downloads still running are
    asked about first, all in one question: a no leaves everything open."""

    def __init__(self, window, *openers):
        super().__init__(window)
        self.window = window
        self.openers = openers
        for opener in openers:
            opener.installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Close and event.isAccepted():
            running = [w for w in list(DownloadWindow._windows)
                       if w.is_downloading() and watched in getattr(w, "closes_with", ())]
            if running:
                if ask_about(running, watched) != "stop":
                    event.ignore()
                    return True
                for window in running:
                    window.stop_work()
            self.window.close()
        return False


def show_downloader(window_class, kept_as, parent, initial_datetime):
    """Show the downloader ``window_class`` (its own application when run
    without a parent). A window keeps one, as its attribute ``kept_as``:
    opening it again brings that one to the front."""
    import sys

    app = QApplication.instance() or QApplication(sys.argv)
    window = getattr(parent, kept_as, None) if parent is not None else None
    if window is not None and not window.isVisible() and not window.is_downloading():
        window.deleteLater()  # closed earlier: start afresh from the current image's date
        window = None
    if window is None:
        window = window_class(parent, initial_datetime=initial_datetime)
        if parent is not None:
            setattr(parent, kept_as, window)
            # (SolarViewer's own window closes the others itself, having asked
            # once about all that they are doing)
            openers = {parent, window.viewer} - {None}
            window.closes_with = tuple(w for w in openers if not hasattr(w, "close_other_windows"))
            CloseWithViewer(window, *window.closes_with)
    if window.isMinimized():
        window.showNormal()
    window.show()
    window.raise_()
    window.activateWindow()
    if parent is None:
        sys.exit(app.exec_())
    return window
