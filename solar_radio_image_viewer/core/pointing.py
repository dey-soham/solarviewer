"""
Points at where something is in the main window, for "Where is it now?"
(dialogs/where_is_it.py): the menu it is in, as it looks when it is open, with a
ring round its entry, or a ring round the control itself, on its page of the
inspector; beside that a small card says it in words.

All of it lies in the window, as child widgets: a popup needs a click in the
window itself, or Wayland does not show it. It goes with the next click or key;
a click on the picture of a menu opens that menu.
"""

from PyQt5.QtCore import QEvent, QObject, QPoint, QRect, QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QPen
from PyQt5.QtWidgets import (
    QAbstractButton,
    QAction,
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QMenuBar,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..ui.controls import Section
from ..ui.focus_ring import REACH, FocusRing
from ..ui.folding_page import FoldingPage
from ..ui.overlay_row import OverlayRow
from ..ui.popups import Shade
from ..ui.styles import RADIUS_S, SPACE_L, SPACE_M, SPACE_S, SPACE_XS, set_hand_cursor, theme_manager
from ..ui.widgets import key_caps, link_button
from .moved import PAGE
from .places import BETWEEN

TO_THE_LIST = "Back to the list"  # of "Where is it now?"
# What takes it away (of the key of a command the window hears the second of these alone)
ENDS = (QEvent.MouseButtonPress, QEvent.ShortcutOverride, QEvent.KeyPress, QEvent.Wheel, QEvent.Resize)


class _Picture(QWidget):
    """An open menu, drawn, with ``row`` marked: with a ring round it, or, where
    it only leads to the next menu, on the ground of an entry pointed at."""

    pressed = pyqtSignal()

    def __init__(self, window, menu, row, leads):
        super().__init__(window)
        menu.ensurePolished()
        menu.resize(menu.sizeHint())  # (adjustSize keeps to two thirds of the screen)
        self._picture, self._row, self._leads = menu.grab(), QRectF(row), leads
        self.setFixedSize(menu.size())

    def paintEvent(self, _event):
        painter, palette = QPainter(self), theme_manager.palette
        painter.setRenderHint(QPainter.Antialiasing)
        painter.drawPixmap(0, 0, self._picture)
        if self._leads:
            ground = QColor(palette["accent_text"])
            ground.setAlpha(36)
            painter.setPen(Qt.NoPen)
            painter.setBrush(ground)
            painter.drawRoundedRect(self._row, RADIUS_S, RADIUS_S)
        else:
            painter.setPen(QPen(QColor(palette["accent_text"]), 2))
            painter.drawRoundedRect(self._row.adjusted(1, 1, -1, -1), RADIUS_S, RADIUS_S)
        painter.end()

    def mousePressEvent(self, _event):
        self.pressed.emit()


class _Card(QFrame):
    """What it is called, where, its keys; ``said``: why it cannot act now, or
    what brings it; and the way ``back``, which the link ``returns`` names."""

    def __init__(self, window, name, place, keys, said, back, returns):
        super().__init__(window)
        self.setObjectName("OverlayCard")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE_L, SPACE_M, SPACE_L, SPACE_M)
        layout.setSpacing(SPACE_XS)
        head = QHBoxLayout()
        head.setSpacing(SPACE_M)
        title = QLabel(name)
        title.setObjectName("Heading")
        head.addWidget(title)
        if keys:
            head.addWidget(key_caps(keys[:1]))
        head.addStretch()
        layout.addLayout(head)
        for words in filter(None, (place, said)):
            line = QLabel(words)
            line.setObjectName("Hint")
            line.setWordWrap(True)
            line.setMinimumWidth(min(line.fontMetrics().horizontalAdvance(words) + 2, 320))
            layout.addWidget(line)
        if back is not None:
            layout.addSpacing(SPACE_XS)
            layout.addWidget(link_button(returns, back, flush=True), 0, Qt.AlignLeft)
        set_hand_cursor(self)


class Pointer(QObject):
    """Points at one thing of ``window`` at a time."""

    def __init__(self, window):
        super().__init__(window)
        self._window, self._shown, self._shades = window, [], []
        self.card = self._ring = self._watched = None

    def point_at_command(self, action, name, place, keys, said="", back=None, returns=TO_THE_LIST):
        """Show the entry ``action`` in its menu. False if it is not in one now."""
        self.leave()
        path = _menus_of(action)
        if not path or not action.isVisible():
            return False
        bar, title = path[0]
        if bar.isNativeMenuBar() or not bar.isVisible() or not bar.height():  # (on the full screen it has none)
            return False
        self._ring = QFrame(self._window)
        self._ring.setObjectName("FocusRing")
        self._ring.setAttribute(Qt.WA_TransparentForMouseEvents)
        word = QRect(bar.mapTo(self._window, bar.actionGeometry(title).topLeft()), bar.actionGeometry(title).size())
        self._ring.setGeometry(word.adjusted(-2, -2, 2, 2))
        self._shown = [self._ring]
        place_of, room = word.bottomLeft() + QPoint(0, SPACE_XS + 1), self._window.rect()
        before = None
        for menu, entry in path[1:]:
            menu.aboutToShow.emit()  # (which fills it, and greys what cannot act)
            if entry is action and not entry.isEnabled():
                said = entry.statusTip()
            picture = _Picture(self._window, menu, menu.actionGeometry(entry), entry is not action)
            menu.aboutToHide.emit()
            left = place_of.x()
            if left + picture.width() > room.right():  # (then to the left of the one before)
                left = max(SPACE_S, (room.right() if before is None else before.x()) - picture.width())
            top = min(place_of.y(), max(word.bottom(), room.bottom() - picture.height() - SPACE_S))
            picture.move(left, top)
            picture.pressed.connect(lambda: QTimer.singleShot(0, lambda: bar.setActiveAction(title)))
            self._shown.append(picture)
            before = picture
            row = menu.actionGeometry(entry)
            place_of = picture.pos() + QPoint(picture.width() - SPACE_XS, row.top() - SPACE_XS)
        around = self._shown[1].geometry()
        for picture in self._shown[2:]:
            around |= picture.geometry()
        self._say(name, place, keys, said, back, returns)
        below = QPoint(around.left(), around.bottom() + SPACE_M)
        if below.y() + self.card.height() > room.bottom() - SPACE_S:
            below = QPoint(around.right() + SPACE_M, around.top())
        self._show_at(below)
        return True

    def point_at_part(self, widget, name, place, keys=(), said="", back=None, returns=TO_THE_LIST):
        """Put a ring round ``widget``, on whatever page it is. False if it is
        not to be seen now."""
        self.leave()
        page = self._window.tab_widget.currentPage()
        bring_up(page, widget)
        if not widget.isVisible():
            return False
        # (the words of a section begin at its very edge)
        self._ring = FocusRing(self._window, SPACE_S if _is_section(widget) else REACH)
        self._ring.go_round(widget)
        self._shown = [self._ring]
        self._say(name, place, keys, said if widget.isEnabled() else widget.toolTip(), back, returns)
        self._ring.installEventFilter(self)  # (it follows the control as the page takes its place)
        self._beside_ring()
        return True

    def leave(self):
        """Point at nothing."""
        if self._watched is not None:
            self._watched.removeEventFilter(self)
            self._watched = None
        if isinstance(self._ring, FocusRing):
            self._ring.removeEventFilter(self)
            self._ring.leave()
        for thing in self._shown + self._shades:
            thing.hide()
            thing.deleteLater()
        self._shown, self._shades = [], []
        self.card = self._ring = None

    # ------------------------------------------------------------------ inside
    def _say(self, name, place, keys, said, back, returns):
        def leave_and_return():
            self.leave()
            back()

        self.card = _Card(self._window, name, place, keys, said, None if back is None else leave_and_return, returns)
        self.card.adjustSize()
        self._shown.append(self.card)

    def _show_at(self, place):
        """All of it, the card at ``place``, until the next click or key."""
        room = self._window.rect()
        self.card.move(
            max(SPACE_S, min(place.x(), room.right() - self.card.width() - SPACE_S)),
            max(SPACE_S, min(place.y(), room.bottom() - self.card.height() - SPACE_S)))
        for thing in self._shown:
            if thing is not self._ring:
                shade = Shade(self._window)
                shade.lie_under(QRect(self._window.mapToGlobal(thing.pos()), thing.size()))
                self._shades.append(shade)
        for thing in self._shown:
            thing.show()
            thing.raise_()
        self._watched = self._window.windowHandle()
        if self._watched is not None:
            self._watched.installEventFilter(self)

    def _beside_ring(self):
        """The card beside the control: over the picture for what is in the panel,
        all of which can be seen then; else under it, or over it, or in it where it
        takes the window."""
        ring, card = self._ring.geometry(), self.card
        panel = self._window.tab_widget.currentPage().inspector_tabs
        edge = panel.mapTo(self._window, QPoint()).x()
        under, over = ring.bottom() + SPACE_M, ring.top() - card.height() - SPACE_M
        if panel.isVisible() and ring.left() >= edge:
            place = QPoint(edge - card.width() - SPACE_M, ring.top())
        elif under + card.height() <= self._window.height() - SPACE_S:
            place = QPoint(ring.left(), under)
        else:
            place = QPoint(ring.left(), over) if over >= SPACE_S else ring.topLeft() + QPoint(SPACE_L, SPACE_L)
        for shade in self._shades:
            shade.hide()
            shade.deleteLater()
        self._shades = []
        self._show_at(place)

    def eventFilter(self, watched, event):
        kind = event.type()
        if watched is self._ring:
            if kind in (QEvent.Move, QEvent.Resize):
                self._beside_ring()
        elif kind in ENDS and not (
            kind == QEvent.MouseButtonPress and self.card is not None and self.card.geometry().contains(event.pos())
        ):
            QTimer.singleShot(0, self.leave)  # (once what was pressed has had the click)
        return False


def _menus_of(action):
    """The way to ``action``: [(the menu bar, the menu's title), (the menu, its
    entry), ...], the last entry being ``action``; [] if it is in none of the
    menu bar's. (Buttons have menus with the same entries.)"""
    for source in action.associatedWidgets():
        if isinstance(source, QMenuBar):
            return [(source, action)]
        above = _menus_of(source.menuAction()) if isinstance(source, QMenu) else []
        if above:
            return [*above, (source, action)]
    return []


def _is_section(widget):
    """Whether it is a block of a page, and not one control."""
    return isinstance(widget, Section) or type(widget) is QWidget


def part_of(pane, path):
    """The widget that ``path`` names, from the ``pane`` on ("vmin_entry",
    "timeline.strip"), from its frame among several ("frame.close_button") or
    from its window ("window.status_line"), the tabs, or a section of the panel
    ("Page Display > Range"); of an action the button that has it. None if there
    is none."""
    if path.startswith(PAGE):
        return _on_page(pane, path)
    window, (first, *others) = pane.window(), path.split(".")
    begin = {"window": window, "tabs": window.tab_widget.tabBar(), "frame": pane.page.frames[pane]}
    found = begin[first] if first in begin else getattr(pane, first, None)
    for name in others:
        found = getattr(found, name, None)
    if isinstance(found, QAction):
        found = next((w for w in found.associatedWidgets() if isinstance(w, QAbstractButton)), None)
    if not isinstance(found, QWidget):
        return None
    row = found.parentWidget()  # (of a switch, its row: the mark for its settings comes there with the pointer)
    return row if isinstance(row, OverlayRow) else found


def _on_page(pane, place):
    """The section that ``place`` names ("Page Display > On the picture, the mark
    in its row"), or its page; None if that is not there now."""
    name, _, section = place.partition(",")[0].removeprefix(PAGE).partition(BETWEEN)
    tabs = pane.page.inspector_tabs
    root = next((tabs.widget(i) for i in range(tabs.count()) if tabs.tabText(i) == name and tabs.isTabVisible(i)), None)
    if isinstance(root, QStackedWidget):  # (each pane has a page of its own)
        root = root.currentWidget()
    if root is None or not section:
        return root
    if section == "Region":  # (its heading is the name of the region)
        return pane.region_block
    return next(
        (heading.parentWidget() for heading in root.findChildren(QWidget)
         if heading.objectName() in ("Heading", "FoldHeading") and heading.text() == section.split(BETWEEN)[0]
         and heading.parentWidget().isVisibleTo(root)), None)


def bring_up(page, widget):
    """Have the ``page`` show ``widget``: its tab of the inspector, unfolded, scrolled to
    where it is; the blocks that it is in are open, and so is itself."""
    tabs = page.inspector_tabs
    for index in range(tabs.count()):
        if tabs.widget(index).isAncestorOf(widget) and tabs.isTabVisible(index):
            page.unfold_inspector(True)
            tabs.setCurrentIndex(index)
    way = [widget]
    while way[-1].parentWidget() not in (None, page):
        way.append(way[-1].parentWidget())
    for part in reversed(way):  # (from the page on)
        if isinstance(part, FoldingPage):  # (it would fold again what is not opened by itself)
            part.bring(widget)
        elif isinstance(part, Section) and not part.is_open():
            part.put_open(True)
            QApplication.sendPostedEvents(None, QEvent.LayoutRequest)  # (where all of it is now)
    for part in way[1:]:
        if isinstance(part, QScrollArea):
            part.widget().layout().activate()
            part.ensureWidgetVisible(widget, SPACE_L, SPACE_L)
