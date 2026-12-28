"""
Help > Where is it now?: every command of SolarViewer 1.4 beside what it is
called now and where it is, with a field to find one by its old name, its new
one, or an everyday word. A click on one shows the place in the main window.
"""

from PyQt5.QtCore import QAbstractListModel, QModelIndex, QRectF, QSize, Qt
from PyQt5.QtGui import QColor, QFontMetrics, QPainter
from PyQt5.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListView,
    QStyle,
    QStyledItemDelegate,
    QWidget,
)

from ..core.keys import native
from ..core.moved import MOVED, Now
from ..core.places import COMMANDS, Command
from ..core.pointing import Pointer, part_of
from ..ui.command_palette import Entry, found
from ..ui.geometry import fit_to_screen
from ..ui.icons import as_search_field
from ..ui.item_delegates import draw_mark
from ..ui.styles import FONT_BODY, FONT_CAPTION, RADIUS_S, SPACE_M, SPACE_S, text_font, theme_manager
from ..ui.widgets import ElidedLabel, button_bar, dialog_layout, empty_note, rule

ROW = 44  # pixels: two lines
ARROW = 28  # the arrow between then and now, with the room round it
WIDE = 780
_ROOT = QModelIndex()


class _Rows(QAbstractListModel):
    """What the field finds, as the records of ``MOVED``."""

    def __init__(self, parent):
        super().__init__(parent)
        self.rows = list(MOVED)

    def show(self, rows):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def rowCount(self, parent=_ROOT):
        return 0 if parent.isValid() else len(self.rows)

    def data(self, index, role=Qt.DisplayRole):
        one = self.rows[index.row()]
        if role == Qt.UserRole:
            return one
        if role in (Qt.DisplayRole, Qt.AccessibleTextRole):
            return f"{one.name}, {one.place}: now {one.new_name}, {one.new_place}"
        return None


class _Row(QStyledItemDelegate):
    """Then at the left, now at the right: the name, under it the place, and at
    the end the key."""

    def sizeHint(self, option, index):
        return QSize(100, ROW)

    def paint(self, painter, option, index):
        one, palette = index.data(Qt.UserRole), theme_manager.palette
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        row = QRectF(option.rect).adjusted(0, 1, 0, -1)
        if option.state & QStyle.State_Selected:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(palette["accent_soft"]))
            painter.drawRoundedRect(row, RADIUS_S, RADIUS_S)
        then, now = columns(row.adjusted(SPACE_M, 0, -SPACE_M, 0))
        key = native(one.keys[0]) if one.keys else ""
        if key:
            painter.setFont(text_font(FONT_CAPTION))
            painter.setPen(QColor(palette["text_2"]))
            painter.drawText(now, Qt.AlignRight | Qt.AlignVCenter, key)
            now.setRight(now.right() - painter.fontMetrics().horizontalAdvance(key) - SPACE_M)
        self._write(painter, then, one.name, one.place, palette["text_2"], palette["text_3"])
        self._write(painter, now, one.new_name, one.new_place, palette["text"], palette["text_2"])
        draw_mark(painter, "arrow-right", QRectF(now.left() - ARROW, row.top(), ARROW - SPACE_S, row.height()), "text_3", 14)
        painter.restore()

    @staticmethod
    def _write(painter, room, name, place, ink, faint):
        for words, points, colour, top in (
            (name, FONT_BODY, ink, room.top() + 3), (place, FONT_CAPTION, faint, room.center().y() + 1)
        ):
            font = text_font(points)
            painter.setFont(font)
            painter.setPen(QColor(colour))
            line = QRectF(room.left(), top, room.width(), room.height() / 2 - 3)
            said = QFontMetrics(font).elidedText(words, Qt.ElideRight, int(line.width()))
            painter.drawText(line, Qt.AlignLeft | Qt.AlignVCenter, said)


def columns(room):
    """``room`` for what it was, and for what it is now."""
    half = (room.width() - ARROW) / 2
    return QRectF(room.left(), room.top(), half, room.height()), QRectF(room.right() - half, room.top(), half, room.height())


class _Heads(QWidget):
    """The words over the two columns."""

    def __init__(self, texts):
        super().__init__()
        self._texts = texts
        self.setFixedHeight(20)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setFont(text_font(FONT_CAPTION, "medium"))
        painter.setPen(QColor(theme_manager.palette["text_2"]))
        for text, room in zip(self._texts, columns(QRectF(self.rect()).adjusted(SPACE_M, 0, -SPACE_M, 0))):
            painter.drawText(room, Qt.AlignLeft | Qt.AlignVCenter, text)


class _Field(QLineEdit):
    """The arrows go through the list while one types."""

    def __init__(self, view):
        super().__init__()
        self._view = view

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Up, Qt.Key_Down, Qt.Key_PageUp, Qt.Key_PageDown):
            self._view.keyPressEvent(event)
        elif event.key() == Qt.Key_Escape and self.text():  # (then it closes the window)
            self.clear()
        else:
            super().keyPressEvent(event)


class WhereIsItDialog(QDialog):
    """Stands beside the main window, its parent; goes out of the way while a
    place is shown there, and is back with "Back to the list"."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Where is it now?")
        self._main = parent
        self._pointer = Pointer(parent) if parent is not None else None
        # (what the list finds one by: as in the finder, but its old name counts first)
        self._entries = [
            Entry(one.name, one.place, lambda one=one: one, was=one.new_place, first=known.first,
                  also=f"{one.new_name} {one.now if known.place else ''} {known.also}".lower())
            for one in MOVED
            for known in (COMMANDS.get(one.now, Command("")) if isinstance(one.now, str) else Command(""),)
        ]

        layout = dialog_layout(self)
        said = QLabel("SolarViewer 2.0 has other menus and other words. Nothing is gone: look here for what you knew.")
        said.setObjectName("Hint")
        said.setWordWrap(True)
        layout.addWidget(said)
        self.list = QListView()
        self.list.setObjectName("PlainList")
        self.search = _Field(self.list)
        self.search.setPlaceholderText("What it was called, or what you want to do")
        self.search.setAccessibleName("What to look for")
        as_search_field(self.search)
        self.search.textChanged.connect(self.show_matching)
        self.search.returnPressed.connect(lambda: self._show(self.list.currentIndex()))
        layout.addWidget(self.search)

        layout.addWidget(_Heads(("In 1.4", "Now")))
        layout.addWidget(rule())
        self.model = _Rows(self.list)
        self.list.setModel(self.model)
        self.list.setItemDelegate(_Row(self.list))
        self.list.setUniformItemSizes(True)
        self.list.setMouseTracking(True)
        self.list.setCursor(Qt.PointingHandCursor)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setVerticalScrollMode(QListView.ScrollPerPixel)
        self.list.clicked.connect(self._show)
        layout.addWidget(self.list, 1)
        self._none = empty_note("Nothing of 1.4 was called so. The finder (Ctrl+K) looks through everything there is now.")
        self._none.hide()
        layout.addWidget(self._none, 1)

        foot = QHBoxLayout()
        self.said = ElidedLabel("A click shows it in the window", role="Meta", mode=Qt.ElideRight)
        foot.addWidget(self.said, 1)
        box, _ = button_bar(secondary=("Close", self.accept))
        foot.addWidget(box)
        layout.addLayout(foot)

        self.setMinimumSize(520, 360)
        fit_to_screen(self, WIDE, 640)
        self.list.setCurrentIndex(self.model.index(0))
        self.search.setFocus()

    def show_matching(self, text):
        """List what ``text`` finds, the best first; without one all of them, as
        1.4 had them."""
        rows = [entry.run() for entry in found(text, self._entries)] if text.strip() else list(MOVED)
        self.model.show(rows)
        self.list.setVisible(bool(rows))
        self._none.setVisible(not rows)
        if rows:
            self.list.setCurrentIndex(self.model.index(0))
            self.list.scrollToTop()

    def _show(self, index):
        """Show the place of the one at ``index`` in the main window, or say why
        it is not there to be seen now."""
        one = index.data(Qt.UserRole) if index.isValid() else None
        if one is None or self._pointer is None:
            return
        if self.point_at(one):
            self.hide()
            self._main.activateWindow()
        else:
            self.said.setFullText(f"{one.new_name}: {one.new_place}. {self._why_not(one)}".rstrip())

    def point_at(self, one):
        """Whether the place of ``one``, a record of MOVED, can be shown."""
        command = one.now if isinstance(one.now, str) else one.now.part if one.now.part in COMMANDS else ""
        if command:
            action = self._main.commands.get(command)
            return action is not None and self._pointer.point_at_command(
                action, one.new_name, one.new_place, one.keys, self._back)
        pane = self._main.tab_widget.currentWidget()
        part = part_of(pane, one.now.part) if one.now.part else None
        return part is not None and self._pointer.point_at_part(part, one.new_name, one.new_place, self._back)

    def _why_not(self, one):
        """Why it cannot be shown; "" for what is nothing to point at, a gesture."""
        action = self._main.commands.get(one.now) if isinstance(one.now, str) else None
        if action is not None and action.statusTip():
            return f"Not in the menu now: {action.statusTip()[:1].lower()}{action.statusTip()[1:]}"
        return "" if isinstance(one.now, Now) and not one.now.part else "It is not to be seen just now."

    def _back(self):
        self.show()
        self.raise_()
        self.activateWindow()
        self.search.setFocus()

    def done(self, result):
        if self._pointer is not None:
            self._pointer.leave()
        super().done(result)
