"""
Widgets of the Solar activity window: clickable thumbnails, the zoomable image
view, a line that gives way and the table of events.
"""

import re
from contextlib import contextmanager
from PyQt5.QtWidgets import (
    QApplication,
    QGraphicsLineItem,
    QGraphicsPixmapItem,
    QGraphicsScene,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QPushButton,
    QSizePolicy,
    QStyle,
    QStyleOption,
    QToolTip,
    QWidget,
)
from PyQt5.QtCore import QEvent, QLineF, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QBrush, QColor, QContextMenuEvent, QFontMetrics, QMouseEvent, QPainter, QPen, QPixmap
from ..ui.activity import ActivityLabel
from ..ui.icons import set_icon
from ..ui.painted_plot import paint_reading
from ..ui.plot_moves import DOUBLE_CLICK_ZOOM, MIN_ZOOM_BOX, STEP_ZOOM, WHEEL_ZOOM
from ..ui.styles import (
    CONTROL_HEIGHT,
    DARK_TOKENS,
    FONT_CAPTION,
    SPACE_L,
    SPACE_S,
    SPACE_XS,
    SPACE_XXL,
    text_font,
    theme_manager,
    themed,
)
from ..ui.widgets import empty_note, with_widest_digits

from .day_events import on_at
from .workers import MOVIE_NO_STILL, NO_ANSWER

TONE_ROLE = Qt.UserRole + 1  # the palette key of a table cell's text
SORT_ROLE = Qt.UserRole + 2  # what a cell sorts by, when not its text
EVENT_ROLE = Qt.UserRole + 3  # of the first cell of a row: the number of its event
GIVE_WAY_WIDTH = 120  # the narrowest a column giving way goes
ON_BAR = 3  # pixels: the bar at the left of what was on at the time marked
FACTS_APART = " · "
LEAST_HEADLINE = 120  # pixels
NUMBER = re.compile(r"([-−]?\d[\d,]*(?:\.\d+)?(?:[Ee][+-]?\d+)?)(?:–[\d.,]+)?(?:\s*([^\d\s:/.–-].*))?")  # and its unit


def source_note(html):
    """A footer naming the data's sources. Qt fixes the colour of a link when
    it parses the text, so the text is set again on a theme change."""
    label = QLabel()
    label.setObjectName("Hint")
    label.setOpenExternalLinks(True)
    label.setProperty("html", html)
    themed(label, lambda palette: _show_source_note(label, palette))
    return label


def _show_source_note(label, palette):
    label.setText(label.property("html").replace("<a ", f"<a style='color:{palette['accent_text']}' "))


def set_source_note(label, html):
    """Change what a ``source_note`` names."""
    label.setProperty("html", html)
    _show_source_note(label, theme_manager.palette)


def set_cell_tone(item, tone):
    """Colour a table cell by a palette key, or ``None`` for the plain colour;
    ``follow_cell_tones`` keeps it through a theme change."""
    item.setData(TONE_ROLE, tone)
    item.setData(Qt.ForegroundRole, QColor(theme_manager.palette[tone]) if tone else None)


def follow_cell_tones(table):
    def style(palette):
        for row in range(table.rowCount()):
            for col in range(table.columnCount()):
                item = table.item(row, col)
                if item is not None and item.data(TONE_ROLE):
                    item.setData(Qt.ForegroundRole, QColor(palette[item.data(TONE_ROLE)]))

    themed(table, style)


NOT_LOADED = "Could not load this image"


def image_problem(error):
    """Why an image did not come, for the place it would have: what a worker
    says in words as it is, a server's number put in words."""
    if error == "HTTP 404":
        return "Not in the archive for this date"
    if error.startswith("HTTP 5"):
        return f"The archive had a fault ({error})"
    if error.startswith("HTTP "):
        return f"The archive refused ({error})"
    if error.startswith(("Google Drive", "Not shown", "The archive sent", "The connection", NO_ANSWER, MOVIE_NO_STILL)):
        return error
    return NOT_LOADED


def megabytes_text(done, total):
    """How much of a download has come, ``total`` 0 if that is not known."""
    if total:
        return f"{done / 1e6:.1f} of {total / 1e6:.1f} MB"
    return f"{done / 1e6:.1f} MB"


def icon_button(icon, name, keys, slot):
    """A quiet button that is an ``icon``: its tooltip has the ``name`` of what
    it does and the ``keys`` for it."""
    button = QPushButton()
    button.setObjectName("IconOnlyNBGButton")
    button.setFixedSize(CONTROL_HEIGHT, CONTROL_HEIGHT)
    set_icon(button, icon)
    button.setAccessibleName(name)
    button.setToolTip(f"{name} ({keys})")
    button.setAutoDefault(False)
    button.clicked.connect(lambda: slot())
    return button


def bring_up(window):
    """``window`` on screen and in front of the others, out of the taskbar too."""
    window.setWindowState(window.windowState() & ~Qt.WindowMinimized)
    window.show()
    window.raise_()
    window.activateWindow()


class ElidedLabel(QLabel):
    """One line that gives way to what is beside it: cut short with an
    ellipsis in the ``mode``'s place, the whole of it in its tooltip.
    ``text()`` stays whole."""

    def __init__(self, *args, mode=Qt.ElideRight):
        super().__init__(*args)
        self.mode = mode
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setToolTip(self.text())

    def setText(self, text):
        super().setText(text)
        self.setToolTip(text)

    def fitting(self, width):
        """What of it is shown in ``width`` pixels."""
        return self.fontMetrics().elidedText(self.text(), self.mode, width)

    def paintEvent(self, event):
        painter = QPainter(self)
        option = QStyleOption()
        option.initFrom(self)
        self.style().drawPrimitive(QStyle.PE_Widget, option, painter, self)
        text = self.fitting(self.contentsRect().width())
        self.style().drawItemText(
            painter, self.contentsRect(), int(self.alignment()), self.palette(), self.isEnabled(), text,
            self.foregroundRole(),
        )
        painter.end()


class Headline(ElidedLabel):
    """Facts in one line, the most telling first, with FACTS_APART between them.
    Those at the end that there is no room for are only in its tooltip."""

    def __init__(self):
        super().__init__()
        self.setObjectName("Strong")
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)

    def minimumSizeHint(self):
        return QSize(LEAST_HEADLINE, super().minimumSizeHint().height())

    def fitting(self, width):
        facts = self.text().split(FACTS_APART)
        while facts[1:] and self.fontMetrics().horizontalAdvance(FACTS_APART.join(facts)) > width:
            facts.pop()
        return self.fontMetrics().elidedText(FACTS_APART.join(facts), self.mode, width)


class ClickableLabel(QLabel):
    """QLabel that emits a clicked signal. While its image is on the way, it
    shows a spinner in place of the image."""

    clicked = pyqtSignal()

    def __init__(self, *args):
        super().__init__(*args)
        self.loading = None
        self._pressed = False

    def mousePressEvent(self, event):
        self._pressed = event.button() == Qt.LeftButton  # the right one opens a menu

    def mouseDoubleClickEvent(self, event):
        """Nothing more: the first of its two clicks has been heard."""

    def mouseReleaseEvent(self, event):
        if self._pressed and self.rect().contains(event.pos()):
            self.clicked.emit()
        self._pressed = False

    def start_loading(self, text):
        self.clear()
        if self.loading is None:
            self.loading = ActivityLabel(parent=self)
            self.loading.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.loading.start(text)
        self.loading.show()
        self._centre_loading()

    def stop_loading(self):
        if self.loading is not None:
            self.loading.stop()
            self.loading.hide()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._centre_loading()

    def _centre_loading(self):
        if self.loading is not None and self.loading.isVisibleTo(self):
            self.loading.adjustSize()
            self.loading.move(self.rect().center() - self.loading.rect().center())


class _TimeLine(QGraphicsLineItem):
    """A line down a picture that can have any colour: light, with a dark edge,
    in both themes as the well is black in both."""

    def paint(self, painter, _option, _widget=None):
        for colour, width in ((QColor(0, 0, 0, 160), 3), (QColor(DARK_TOKENS["accent_text"]), 1)):
            pen = QPen(colour, width)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.drawLine(self.line())


class ImageZoomView(QGraphicsView):
    """One image on the black well: it opens fitted and stays fitted through
    resizes until it is zoomed. That goes as on the picture of the main window: the
    wheel and a pinch zoom about the pointer, a drag moves the image, one with the
    right button shows what is in its box, and a double-click goes closer, with Shift
    farther.

    ``told_at(x, y)`` can say in a word what is at a place of the image, in its pixels,
    or "": that stands beside the pointer."""

    zoom_changed = pyqtSignal(float)  # its scale, 1.0 = one image pixel per screen pixel
    menuRequested = pyqtSignal(QPoint)  # by a click with the right button, there on the view
    MAX_SCALE = 16.0
    told_at = None

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ImageWell")
        self.setScene(QGraphicsScene(self))
        self.setBackgroundBrush(QBrush(QColor("#000000")))
        self.setRenderHint(QPainter.SmoothPixmapTransform)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setResizeAnchor(QGraphicsView.AnchorViewCenter)
        self.setMouseTracking(True)
        self._picture = QGraphicsPixmapItem()
        self._picture.setTransformationMode(Qt.SmoothTransformation)
        self.scene().addItem(self._picture)
        self._marker = self._new_line()
        self._marker_rest = []  # the lines of a figure with more than one time axis
        edge = QPen(QColor(DARK_TOKENS["accent_text"]), 1)
        edge.setCosmetic(True)
        ground = QColor(edge.color())
        ground.setAlpha(64)
        self._taken = self.scene().addRect(QRectF(), edge, QBrush(ground))  # (to be seen on black, and on a plot's white)
        self._taken.setZValue(3)
        self._taken.hide()
        self._box_from = None  # where one began that the right button draws
        self._pointer = None  # where that is, while no button is down
        self._fitted = True

    def _new_line(self):
        line = _TimeLine()
        line.setZValue(1)
        line.hide()
        self.scene().addItem(line)
        return line

    def _lines(self):
        return [self._marker, *self._marker_rest]

    def set_image(self, image):
        """Show the QImage ``image`` at Fit."""
        self._picture.setPixmap(QPixmap.fromImage(image))
        self.scene().setSceneRect(self._picture.boundingRect())
        self.set_marks([])
        self.fit()

    def fit(self):
        """The whole image in view, and so it stays through resizes."""
        self._fitted = True
        self.fitInView(self._picture, Qt.KeepAspectRatio)
        self._note_zoom()

    def actual_size(self):
        """One image pixel to one screen pixel."""
        self._fitted = False
        self.resetTransform()
        self._note_zoom()

    def zoom_in(self):
        self._zoom_by(STEP_ZOOM, self._pointed_at())

    def zoom_out(self):
        self._zoom_by(1 / STEP_ZOOM, self._pointed_at())

    def _pointed_at(self):
        """Where the pointer is on the view, or None."""
        return self.viewport().mapFromGlobal(self.cursor().pos()) if self.viewport().underMouse() else None

    def _zoom_by(self, factor, about=None):
        """What is at the place ``about`` of the view stays there (None: what is in its middle)."""
        rect = self._picture.boundingRect()
        if rect.isEmpty():
            return
        scale = self.transform().m11()
        wanted = min(self.MAX_SCALE, scale * factor)
        if wanted <= min(self.viewport().width() / rect.width(), self.viewport().height() / rect.height()):
            self.fit()  # nothing outside it left to see
            return
        self._fitted = False
        held = None if about is None else self.mapToScene(about)
        self.scale(wanted / scale, wanted / scale)
        if held is not None:
            port = self.viewport()  # (smaller, if there are scroll bars now)
            self.centerOn(held - (QPointF(about) - QPointF(port.width(), port.height()) / 2) / wanted)
        self._note_zoom()

    def _note_zoom(self):
        self.zoom_changed.emit(self.transform().m11())

    def zoom_percent(self):
        return self.transform().m11() * 100

    def zoom_text(self):
        """``100%``, ``36%``: image pixels to screen pixels."""
        return f"{self.zoom_percent():.0f}%"

    def set_marker(self, image_x):
        """A vertical line at ``image_x``, ``None`` removes it."""
        self.set_marks([] if image_x is None else [(image_x, None, None)])

    def set_marks(self, marks):
        """Vertical lines at ``[(image_x, top row, bottom row)]``, ``None`` rows
        being the image's own edges, and no others."""
        while len(self._lines()) < len(marks):
            self._marker_rest.append(self._new_line())
        height = self._picture.boundingRect().height()
        lines = self._lines()
        for line, (image_x, top, bottom) in zip(lines, marks):
            line.setLine(QLineF(image_x, top or 0, image_x, height if bottom is None else bottom))
            line.show()
        for line in lines[len(marks):]:
            line.hide()
        if marks and not self._fitted:  # zoomed: the view goes along, at its own height
            middle = self.mapToScene(self.viewport().rect().center()).y()
            self.ensureVisible(QRectF(marks[0][0], middle, 1, 1))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._fitted:
            self.fit()

    # ------------------------------------------------------------- the mouse
    def wheelEvent(self, event):
        steps = event.angleDelta().y() / 120
        if steps:
            self._zoom_by(WHEEL_ZOOM**steps, event.pos())

    def viewportEvent(self, event):
        if event.type() == QEvent.NativeGesture and event.gestureType() == Qt.ZoomNativeGesture:
            self._zoom_by(max(0.1, 1 + event.value()), event.pos())
            return True
        if event.type() == QEvent.Leave:  # (for a scroll bar, too)
            self._point_at(None)
        return super().viewportEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            farther = event.modifiers() & Qt.ShiftModifier
            self._zoom_by(1 / DOUBLE_CLICK_ZOOM if farther else DOUBLE_CLICK_ZOOM, event.pos())

    def mousePressEvent(self, event):
        self._point_at(None)
        if event.button() == Qt.RightButton:
            self._box_from = event.pos()
        else:
            super().mousePressEvent(_of_the_left(event))

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        self._point_at(None if event.buttons() else event.pos())
        if self._box_from is not None:
            self._taken.setRect(self.mapToScene(QRect(self._box_from, event.pos()).normalized()).boundingRect())
            self._taken.show()

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.RightButton:
            super().mouseReleaseEvent(_of_the_left(event))
            return
        began, box = self._box_from, self._taken.rect()
        if not self.cancel():
            return
        moved = event.pos() - began
        if min(abs(moved.x()), abs(moved.y())) > MIN_ZOOM_BOX:
            room = self.viewport().rect()
            scale = min(room.width() / box.width(), room.height() / box.height())
            self._zoom_by(scale / self.transform().m11())
            if not self._fitted:
                self.centerOn(box.center())
        elif max(abs(moved.x()), abs(moved.y())) <= MIN_ZOOM_BOX:
            self.menuRequested.emit(event.pos())

    def cancel(self):
        """Give up a box that is being drawn; True if there was one."""
        there, self._box_from = self._box_from is not None, None
        self._taken.hide()
        return there

    # ------------------------------------------------ what is under the pointer
    def _point_at(self, place):
        self._pointer = place
        if self.told_at is not None:
            self.viewport().update()

    def drawForeground(self, painter, rect):
        if self.told_at is None or self._pointer is None:
            return
        where = self.mapToScene(self._pointer)
        words = self.told_at(where.x(), where.y())
        if words:
            painter.save()
            painter.setWorldMatrixEnabled(False)
            painter.setFont(text_font(FONT_CAPTION))
            paint_reading(
                self.viewport(), painter, theme_manager.palette, [words], self._pointer.x(), self._pointer.y(),
            )
            painter.restore()


def _of_the_left(event):
    """What the middle button does is what the left one does."""
    if event.button() != Qt.MiddleButton:
        return event
    return QMouseEvent(event.type(), event.localPos(), event.screenPos(), Qt.LeftButton, event.buttons(), event.modifiers())


class ZoomRow(QWidget):
    """The buttons that zoom the ImageZoomView ``view``, and between them its scale,
    which is a button too: at 100% a pixel of the image is one of the screen."""

    def __init__(self, view):
        super().__init__()
        self._view = view
        self.scale = QPushButton()
        self.scale.setObjectName("GhostButton")
        self.scale.setAccessibleName("100%")
        self.scale.setToolTip("One pixel of the picture to one of the screen (1)")
        self.scale.setAutoDefault(False)
        self.scale.clicked.connect(view.actual_size)
        self.scale.ensurePolished()
        self.scale.setText(with_widest_digits(self.scale.fontMetrics(), "0000%"))
        self.scale.setFixedWidth(self.scale.sizeHint().width())  # (what is beside it stays)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(icon_button("minus", "Zoom out", "-", view.zoom_out))
        row.addWidget(self.scale)
        row.addWidget(icon_button("plus", "Zoom in", "+", view.zoom_in))
        row.addWidget(icon_button("maximize", "The whole picture", "R", view.fit))
        view.zoom_changed.connect(self._say)

    def _say(self, _scale):
        self.scale.setText(self._view.zoom_text())


def _sort_key(text):
    """Numbers (45%, 120°, 1.5E-02 J/m², 90 min, 12,287 counts) in order of
    size, unit by unit, before any text. A range goes by its first number."""
    found = NUMBER.fullmatch(text)
    if found is None:
        return (1, text, 0.0)
    return (0, found.group(2) or "", float(found.group(1).replace(",", "").replace("−", "-")))


class _EventItem(QTableWidgetItem):
    def __lt__(self, other):
        mine, theirs = self.data(SORT_ROLE), other.data(SORT_ROLE)
        if self.is_empty() != other.is_empty():  # at the foot whichever way the column is sorted
            order = self.tableWidget().horizontalHeader().sortIndicatorOrder()
            return other.is_empty() if order == Qt.AscendingOrder else self.is_empty()
        if mine is not None and theirs is not None:
            return mine < theirs
        return _sort_key(self.text()) < _sort_key(other.text())

    def is_empty(self):
        return self.data(SORT_ROLE) is None and self.text().startswith("—")


class Tiles(QWidget):
    """Pictures that open large, together one stop for Tab: the arrow keys go
    from one to the next, Enter opens the one with the ring, and the menu key
    asks what else there is. ``shown()`` says which they are, as one reads them;
    each has ``open()`` and ``ask(place)``. They scroll in ``area``, if in any."""

    keys_moved = pyqtSignal()  # to another one (ui/focus_ring.py)
    area = None

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.TabFocus)  # (a click leaves the keys with the time marked)
        self._at = None

    def shown(self):
        raise NotImplementedError

    def tile_with_keys(self):
        """The first, until the keys were moved to another one."""
        shown = self.shown()
        return self._at if self._at in shown else shown[0] if shown else None

    def part_with_keys(self):
        tile = self.tile_with_keys()
        return self.rect() if tile is None else tile.geometry()

    def _from(self, tile, key):
        """Where ``key`` leads from ``tile``: to the one before or after it, to
        the nearest in the row over or under it, to the first or the last."""
        shown = self.shown()
        if key in (Qt.Key_Home, Qt.Key_End):
            return shown[0 if key == Qt.Key_Home else -1]
        if key in (Qt.Key_Left, Qt.Key_Right):
            place = shown.index(tile) + (1 if key == Qt.Key_Right else -1)
            return shown[min(max(place, 0), len(shown) - 1)]
        way = 1 if key == Qt.Key_Down else -1
        middle = tile.geometry().center().x()
        beyond = [other for other in shown if (other.y() - tile.y()) * way > 0]
        return min(
            beyond, key=lambda other: (abs(other.y() - tile.y()), abs(other.geometry().center().x() - middle)), default=tile,
        )

    def _bring_in_sight(self):
        tile = self.tile_with_keys()
        if self.area is not None and tile is not None:
            self.area.ensureWidgetVisible(tile, 0, SPACE_XXL)  # (with the heading over it)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self._bring_in_sight()

    def keyPressEvent(self, event):
        tile, key = self.tile_with_keys(), event.key()
        if tile is None or event.modifiers() & ~Qt.KeypadModifier:
            super().keyPressEvent(event)
        elif key in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            if not event.isAutoRepeat():
                tile.open()
        elif key in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down, Qt.Key_Home, Qt.Key_End):
            self._at = self._from(tile, key)
            self._bring_in_sight()
            self.keys_moved.emit()
        else:
            super().keyPressEvent(event)

    def contextMenuEvent(self, event):
        """The menu key: a right click comes to the tile that it is on."""
        tile = self.tile_with_keys()
        if event.reason() == QContextMenuEvent.Keyboard and tile is not None:
            tile.ask(self.mapToGlobal(tile.geometry().center()))
        else:
            super().contextMenuEvent(event)


class EventTable(QTableWidget):
    """Custom table widget for displaying events. ``open_column`` is the one
    whose cells say Open, if the rows have a page or an image of their own."""

    opened = pyqtSignal(int)  # a row, by its Open, a double-click or Enter
    event_chosen = pyqtSignal(object)  # the event of a row that was selected, None if it has none

    def __init__(self, columns: list, parent=None, empty_text="", tips=None, open_column=None):
        super().__init__(parent)
        self.open_column = open_column
        self._opened_row = None  # for as long as a double-click takes: that is two clicks as well
        self._opening = QTimer(self)
        self._opening.setSingleShot(True)
        self._opening.timeout.connect(self.forget_opened)
        self.clicked.connect(lambda index: index.column() == self.open_column and self._open(index.row()))
        self.doubleClicked.connect(lambda index: self._open(index.row()))
        self._events = []  # what the rows are about, in the order they were added
        self._moment = None, None  # the day and the hours of the time marked
        self._on = []  # the rows with a bar for it, as they were painted
        self.itemSelectionChanged.connect(self._say_chosen)
        self.clicked.connect(self._say_chosen)  # a row selected already, after Esc
        self.setColumnCount(len(columns))
        self.setHorizontalHeaderLabels(columns)
        for name, tip in (tips or {}).items():
            self.horizontalHeaderItem(columns.index(name)).setToolTip(tip)
        self.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.horizontalHeader().setSectionResizeMode(QHeaderView.Fixed)
        self.horizontalHeader().setHighlightSections(False)  # (bold over a chosen row, and wider than its column)
        self._filling = False
        self._to_fit = False  # its columns, once it is on show
        self.give_way = ()  # the columns that are cut short when the width runs out, one after the other
        self.verticalHeader().setVisible(False)
        self.setAlternatingRowColors(True)
        self.setSelectionBehavior(QTableWidget.SelectRows)
        self.setEditTriggers(QTableWidget.NoEditTriggers)
        # Rows stay in the order they were added until a header is clicked
        self.horizontalHeader().setSortIndicator(-1, Qt.AscendingOrder)
        self.setSortingEnabled(True)
        self.setShowGrid(False)
        self.setTabKeyNavigation(False)  # (Tab goes on to what is beside it)

        # Allow table to grow
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        self.verticalHeader().setDefaultSectionSize(CONTROL_HEIGHT)

        # What the table says while it has no rows
        self.empty_note = empty_note(empty_text, self.viewport())
        self.model().rowsInserted.connect(self._show_empty_note)
        self.model().rowsRemoved.connect(self._show_empty_note)

        follow_cell_tones(self)

    def viewportEvent(self, event):
        """A cell that is cut short and has no tooltip says all of it there."""
        if event.type() == QEvent.ToolTip:
            cell = self.indexAt(event.pos())
            cut = cell.isValid() and self.sizeHintForIndex(cell).width() > self.columnWidth(cell.column())
            if cut and not cell.data(Qt.ToolTipRole):
                QToolTip.showText(event.globalPos(), cell.data(), self.viewport(), self.visualRect(cell))
                return True
        return super().viewportEvent(event)

    def _open(self, row):
        if row != self._opened_row:
            self._opened_row = row
            self._opening.start(QApplication.doubleClickInterval())
            self.opened.emit(row)

    def forget_opened(self):
        self._opened_row = None

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            if self.currentRow() >= 0 and not event.isAutoRepeat():
                self._open(self.currentRow())
        else:
            super().keyPressEvent(event)

    def _say_chosen(self, *_index):
        rows = self.selectionModel().selectedRows()
        if rows:
            self.event_chosen.emit(self.event_of(rows[0].row()))

    def event_of(self, row):
        """What ``row`` is about, wherever it was sorted to; None if it has none."""
        return self._events[self.item(row, 0).data(EVENT_ROLE)]

    def mark_time(self, day, hours):
        """What was on at ``hours`` of ``day`` has a bar at the left of its row;
        ``None``: no time is marked."""
        self._moment = day, hours
        if self.rows_on() != self._on:
            self.viewport().update(0, 0, ON_BAR, self.viewport().height())

    def rows_on(self):
        """The rows of what was on at the time marked."""
        day, hours = self._moment
        if hours is None:
            return []
        events = ((row, self.event_of(row)) for row in range(self.rowCount()))
        return [row for row, event in events if event is not None and event["day"] == day and on_at([event], hours)]

    def paintEvent(self, event):
        super().paintEvent(event)
        self._on = self.rows_on()
        if self._on:
            painter = QPainter(self.viewport())
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(theme_manager.palette["accent_text"]))
            for row in self._on:
                if not self.isRowHidden(row):
                    height = self.rowHeight(row) - 2 * SPACE_XS
                    painter.drawRoundedRect(QRectF(0, self.rowViewportPosition(row) + SPACE_XS, ON_BAR, height), 1.5, 1.5)
            painter.end()

    def mark_event(self, event):
        """The row of ``event`` is the selected one, with nothing more said about
        it; none is, if it has no row here. The row the keys are at stays."""
        if any(self.event_of(index.row()) is event for index in self.selectionModel().selectedRows()):
            return
        blocked = self.blockSignals(True)
        try:
            self.clearSelection()
            row = next((r for r in range(self.rowCount()) if event is not None and self.event_of(r) is event), None)
            if row is not None:
                self.selectRow(row)
                self.scrollToItem(self.item(row, 0))
        finally:
            self.blockSignals(blocked)

    def set_empty_text(self, text):
        self.empty_note.setText(text)

    def _show_empty_note(self):
        self.empty_note.setVisible(all(self.isRowHidden(row) for row in range(self.rowCount())))

    def clear_rows(self):
        """No rows, and the columns that had nothing to say in them back."""
        blocked = self.blockSignals(True)  # (that a selected row goes is not a choice)
        self.setRowCount(0)
        self.blockSignals(blocked)
        self._events = []
        self.hide_empty_columns()

    def hide_empty_columns(self):
        """A column the source has nothing for stays out of the way."""
        for col in range(self.columnCount()):
            cells = [self.item(row, col).text() for row in range(self.rowCount())]
            self.setColumnHidden(col, bool(cells) and all(text == "—" for text in cells))
        self.fit_columns()

    def fit_columns(self):
        """Each column as wide as what it holds, and what is left of the width
        shared out, so a scroll bar only shows when they do not fit. That takes
        a while: a table that is not on show has it done once it is."""
        self._to_fit = not self.isVisible()
        if self._to_fit:
            return
        self.resizeColumnsToContents()
        header = self.horizontalHeader()
        if header.length() > self.viewport().width():
            # Most of a header's width is padding for a sort arrow not shown
            words = QFontMetrics(text_font(FONT_CAPTION, "medium"))  # (as the stylesheet has them)
            for col in range(self.columnCount()):
                label = self.horizontalHeaderItem(col).text()
                header.resizeSection(
                    col, max(self.sizeHintForColumn(col), words.horizontalAdvance(label) + 2 * SPACE_S + SPACE_XS)
                )
        spare = self.viewport().width() - header.length()
        for col in self.give_way:
            if spare < 0 and header.sectionSize(col) > GIVE_WAY_WIDTH:
                header.resizeSection(col, max(GIVE_WAY_WIDTH, header.sectionSize(col) + spare))
                spare = self.viewport().width() - header.length()
        shown = [col for col in range(self.columnCount()) if not self.isColumnHidden(col)]
        if spare > 0 and shown:
            for col in shown:
                extra = spare // len(shown) + (spare % len(shown) if col == shown[-1] else 0)
                header.resizeSection(col, header.sectionSize(col) + extra)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.empty_note.setGeometry(self.viewport().rect().adjusted(SPACE_L, 0, -SPACE_L, 0))
        self.fit_columns()

    def showEvent(self, event):
        super().showEvent(event)
        if self._to_fit:
            self.fit_columns()

    @contextmanager
    def filling(self):
        """For adding many rows: each one costs a sort and a resize of every
        column otherwise, which grows with the rows already there."""
        sorting = self.isSortingEnabled()
        self.setSortingEnabled(False)
        self.setUpdatesEnabled(False)
        self._filling = True
        try:
            yield
        finally:
            self._filling = False
            self.fit_columns()
            self.setSortingEnabled(sorting)
            self.setUpdatesEnabled(True)

    def add_event_row(self, values: list, tones: dict = None, tooltips: dict = None, keys: dict = None, event=None):
        """Add a row with optional cell tones (palette keys), tooltips and
        sort keys for the cells whose text does not sort as it should. ``event``
        is what it is about."""
        # Temporarily disable sorting to prevent row movement during insertion
        sorting_enabled = self.isSortingEnabled()
        self.setSortingEnabled(False)

        row = self.rowCount()
        self.insertRow(row)
        for col, value in enumerate(values):
            item = _EventItem(str(value))
            if tones and tones.get(col):
                set_cell_tone(item, tones[col])
            if tooltips and tooltips.get(col):
                item.setToolTip(str(tooltips[col]))
            if keys and keys.get(col) is not None:
                item.setData(SORT_ROLE, keys[col])
            self.setItem(row, col, item)
        self.item(row, 0).setData(EVENT_ROLE, len(self._events))
        self._events.append(event)

        # Re-enable sorting
        self.setSortingEnabled(sorting_enabled)
        if not self._filling:
            self.fit_columns()
