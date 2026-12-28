"""
The windows that open beside Solar activity, each for one thing of its day. Most
are of a picture, large:

    +--------------------------------------------------------------+
    | <  >  NoRP · 1–35 GHz · 2024-05-14                    Save…  |  head
    |                                                              |
    |           the picture, on black from edge to edge            |
    |                                                              |
    | what one has to know to read it              -  53%  +  [ ]  |  bar
    +--------------------------------------------------------------+

``FullImageViewer`` is that window for an image of the archives; an archive's
radio spectrum (radio_spectra_tab) and a burst as one station of e-CALLISTO saw
it (callisto_view) have theirs from ``LargeView`` too. ``OwnWindow`` is any of
them, whatever it shows.
"""

from PyQt5.QtCore import QEvent, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QImage, QKeySequence
from PyQt5.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QMenu, QShortcut, QStackedWidget, QVBoxLayout, QWidget,
)

from ..ui.activity import ActivityLabel
from ..ui.app_keys import show_keys_of
from ..ui.download_parts import abandon
from ..ui.errors import show_error
from ..ui.messages import toast
from ..ui.saving import ask_save_path
from ..ui.styles import SPACE_L, SPACE_S, SPACE_XS, set_hand_cursor
from ..ui.widgets import link_button
from ..ui.tab_order import ReadingOrder
from ..ui.work_window import ViewWindow
from ..utils.sizes import progress_text
from ..utils.whole_files import whole_file
from .widgets import ImageZoomView, ZoomRow, image_problem
from .workers import ImageLoader, ImageUrlResolver

BAR = 40  # pixels: the line under the picture
LEAST_SPECTRUM = QSize(720, 440)  # of a window whose head has more in it
NO_PICTURE = "Could not find the full image"
UNREADABLE = "The image could not be read"


class OwnWindow(ReadingOrder, ViewWindow):
    """A window beside Solar activity, for ``thing`` of its day. ``closed`` is
    sent when it is, ``came_forward`` when it is the one in front again. Esc
    closes it: what it shows is one click away again. Before that it gives up what
    the mouse is doing with ``moves``, that which zooms the picture or the plot."""

    closed = pyqtSignal()
    came_forward = pyqtSignal()
    least = QSize(560, 400)
    moves = None

    def __init__(self, parent, remembers, thing="", size=(1200, 760)):
        super().__init__("Solar activity", remembers, parent, size)
        self.show_name(thing)
        for keys, slot in (("Esc", self.escape), ("?", lambda: show_keys_of(self))):  # (F1 does it in every window)
            QShortcut(QKeySequence(keys), self, slot)

    def escape(self):
        if self.moves is None or not self.moves.cancel():
            self.close()

    def show_name(self, thing):
        self.setWindowTitle(f"{thing} — Solar activity" if thing else "Solar activity")

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.ActivationChange and self.isActiveWindow():
            self.came_forward.emit()

    def closeEvent(self, event):
        super().closeEvent(event)
        self.closed.emit()


class LargeView(OwnWindow):
    """A picture: ``show_picture(image)`` puts it there. Until there is one, the
    middle says how it is getting on, ``coming(text)``, or why there is none,
    ``none_came(why)``, with a way to ``try_again()`` where that can help."""

    def __init__(self, parent, remembers, thing="", size=(1200, 760)):
        super().__init__(parent, remembers, thing, size)
        self.image = QImage()
        picture = self.moves = ImageZoomView()
        picture.setProperty("flat", "true")

        empty = QFrame()
        empty.setObjectName("ImageWell")
        empty.setProperty("flat", "true")
        inside = QVBoxLayout(empty)
        inside.setSpacing(SPACE_S)
        self.status = ActivityLabel()
        self.again = link_button("Try again", lambda: self.try_again())
        inside.addStretch()
        inside.addWidget(self.status, 0, Qt.AlignHCenter)
        inside.addWidget(self.again, 0, Qt.AlignHCenter)
        inside.addStretch()

        self.well = QStackedWidget()
        self.well.addWidget(empty)
        self.well.addWidget(picture)
        page = QWidget()
        column = QVBoxLayout(page)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addWidget(self.well, 1)
        column.addWidget(self._make_bar(picture))
        self.set_view(page)
        self.view = picture  # (what is said lies over the picture, not over the bar)

        self.save_btn = self.add_step("Save…", self.save, icon="save")
        self.save_btn.setToolTip("Save this picture (Ctrl+S)")
        self._with_picture = [self.zoom_row, self.save_btn]
        for keys, slot in (
            ("R", picture.fit), ("Home", picture.fit), ("F", picture.fit), ("1", picture.actual_size),
            ("+", picture.zoom_in), ("=", picture.zoom_in), ("-", picture.zoom_out), ("Ctrl+S", self._save_by_key),
            ("Ctrl+C", self.copy),
        ):
            QShortcut(QKeySequence(keys), self, slot)
        picture.menuRequested.connect(self._show_menu)
        set_hand_cursor(self)
        self.none_came("", again=False)

    def _make_bar(self, picture):
        bar = QFrame()
        bar.setObjectName("CanvasBar")
        bar.setMinimumHeight(BAR)
        row = QHBoxLayout(bar)
        row.setContentsMargins(SPACE_L, SPACE_XS, SPACE_S, SPACE_XS)
        row.setSpacing(SPACE_L)
        self.note = QLabel()
        self.note.setObjectName("Hint")
        self.note.setTextFormat(Qt.PlainText)
        self.note.setWordWrap(True)
        row.addWidget(self.note, 1)
        self.zoom_row = ZoomRow(picture)
        row.addWidget(self.zoom_row, 0, Qt.AlignVCenter)
        return bar

    def add_picture_step(self, *args, **kwargs):
        """As ``add_step``, there with the picture."""
        step = self.add_step(*args, **kwargs)
        self._with_picture.append(step)
        step.setVisible(not self.image.isNull())
        return step

    # --------------------------------------------------- the picture, or none yet
    def show_picture(self, image):
        self.image = image
        self.status.stop()
        self.view.set_image(image)
        self._show(True)

    def coming(self, text):
        self.image = QImage()
        self.status.start(text)
        self.again.hide()
        self._show(False)

    def none_came(self, why, again=True):
        """There is no picture, and ``why``; ``again``: whether to ask once more
        can help."""
        self.image = QImage()
        self.status.stop(why)
        self.again.setVisible(again)
        self._show(False)

    def _show(self, there):
        self.well.setCurrentIndex(int(there))
        for widget in self._with_picture:
            widget.setVisible(there)

    def _save_by_key(self):
        if not self.image.isNull():
            self.save()

    def _show_menu(self, at):
        """What a right click offers, at that place of the picture."""
        menu = QMenu(self)
        menu.addAction("The whole picture\tR", self.view.fit)
        menu.addAction("One pixel to one of the screen\t1", self.view.actual_size)
        menu.addSeparator()
        menu.addAction("Copy picture\tCtrl+C", self.copy)
        menu.addAction(f"{self.save_btn.text()}\tCtrl+S", self.save)
        menu.exec_(self.view.viewport().mapToGlobal(at))
        menu.deleteLater()

    def copy(self):
        """The picture as it came, on the clipboard."""
        if not self.image.isNull():
            QApplication.clipboard().setImage(self.image)
            toast(self, "Copied the picture")

    # -------------------------------------------------------- for the subclasses
    def try_again(self):
        raise NotImplementedError

    def save(self):
        raise NotImplementedError


class FullImageViewer(LargeView):
    """An image as large as its archive has it, found by its page ``page_url``.
    ``when`` it was taken, in words, stands beside its ``title``, what else is
    known of it is the ``note``, and ``file_name`` is what it is saved as."""

    def __init__(self, parent, title, page_url, event_date=None, when="", note="", file_name="image.png"):
        super().__init__(parent, "activity_image", ", ".join(filter(None, (title, when))))
        self.page_url, self.file_name = page_url, file_name
        self.event_date = event_date  # what a file naming its own date has to agree with
        self.set_subject(" · ".join(filter(None, (title, when))))
        self.note.setText(note)
        self.resolver = self.downloader = None
        self._data = b""  # as the archive sent it
        self.resolve_url()

    def resolve_url(self):
        self.coming("Finding the full image…")
        self.resolver = ImageUrlResolver(self.page_url)
        self.resolver.found.connect(self.on_url_found)
        self.resolver.start()

    try_again = resolve_url

    def on_url_found(self, full_url):
        if not full_url:
            self.none_came(NO_PICTURE)
            return
        self.coming("Downloading the image…")
        self.downloader = ImageLoader(full_url, event_date=self.event_date)
        self.downloader.loaded.connect(self.on_image_loaded)
        self.downloader.error.connect(lambda error: self.none_came(image_problem(error)))
        self.downloader.received.connect(self.on_image_received)
        self.downloader.start()

    def on_image_received(self, done, total):
        self.status.start(f"Downloading the image… {progress_text(done, total)}")

    def on_image_loaded(self, data):
        image = QImage.fromData(data)
        if image.isNull():
            self.none_came(UNREADABLE)
            return
        self._data = data
        self.show_picture(image)

    def save(self):
        """The image as the archive sent it, which is here already."""
        suffix = self.file_name[self.file_name.rfind("."):]
        kind = f"{'JPEG' if suffix == '.jpg' else 'PNG'} image (*{suffix})"
        target, _ = ask_save_path(self, "Save image", self.file_name, kind, suffix)
        if not target:
            return
        try:
            with whole_file(target) as unfinished, open(unfinished, "wb") as file:
                file.write(self._data)
        except OSError as e:
            show_error(self, "Could not save the image", f"The image could not be saved to:\n{target}", str(e))
            return
        toast(self, "Image saved", path=target)

    def closeEvent(self, event):
        """Nobody waits any longer for what is under way."""
        for worker in (self.resolver, self.downloader):
            if worker is not None:
                abandon(worker)
        super().closeEvent(event)
