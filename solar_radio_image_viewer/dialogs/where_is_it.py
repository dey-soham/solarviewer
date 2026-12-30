"""
Help > Where is it now?: what the versions before had, in their main window and
in the others, beside what it is called now and where it is: under the menus and
windows that it was in, with a field to find something by its old name, its new
one, or an everyday word. A click on one shows the place in the main window.
"""

from PyQt5.QtCore import QAbstractListModel, QEvent, QModelIndex, QRectF, QSize, Qt
from PyQt5.QtGui import QColor, QFontMetrics, QPainter
from PyQt5.QtWidgets import (
    QDialog,
    QLabel,
    QLineEdit,
    QListView,
    QStyle,
    QStyledItemDelegate,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from ..core.keys import native
from ..core.moved import BEFORE, KNOWN_BY, by_place
from ..core.places import COMMANDS, Command
from ..ui.command_palette import Entry, found
from ..ui.geometry import bring_forward, fit_to_screen, go_aside
from ..ui.icons import as_search_field
from ..ui.item_delegates import draw_mark
from ..ui.styles import FONT_BODY, FONT_CAPTION, RADIUS_S, SPACE_M, SPACE_S, SPACE_XS, text_font, theme_manager
from ..ui.widgets import ElidedLabel, FootFade, button_bar, empty_note, link_button, rule
from ..ui.work_window import layout_with_foot

ROW, HEADING = 44, 34  # pixels: two lines, and the words over some rows
ARROW = 28  # the arrow between then and now, with the room round it
WIDE = 860
_ROOT = QModelIndex()


class _Rows(QAbstractListModel):
    """What the field finds, as the records of ``BEFORE``; a heading is its words."""

    def __init__(self, parent):
        super().__init__(parent)
        self.rows = []

    def show(self, rows):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def rowCount(self, parent=_ROOT):
        return 0 if parent.isValid() else len(self.rows)

    def flags(self, index):
        return Qt.NoItemFlags if isinstance(self.rows[index.row()], str) else super().flags(index)

    def data(self, index, role=Qt.DisplayRole):
        one = self.rows[index.row()]
        heads = isinstance(one, str)
        if role == Qt.UserRole:
            return None if heads else one
        if role in (Qt.DisplayRole, Qt.AccessibleTextRole):
            return one if heads else f"{one.name}, {one.place}: now {one.new_name}, {one.new_place}"
        return None


class _Row(QStyledItemDelegate):
    """Then at the left, now at the right: the name, under it the place, and at
    the end the key."""

    def sizeHint(self, option, index):
        return QSize(100, HEADING if index.data(Qt.UserRole) is None else ROW)

    def paint(self, painter, option, index):
        one, palette = index.data(Qt.UserRole), theme_manager.palette
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        row = QRectF(option.rect).adjusted(0, 1, 0, -1)
        if one is None:
            painter.setFont(text_font(FONT_BODY, "medium"))
            painter.setPen(QColor(palette["text"]))
            painter.drawText(row.adjusted(SPACE_M, 0, -SPACE_M, -SPACE_XS), Qt.AlignLeft | Qt.AlignBottom, index.data())
            painter.restore()
            return
        if option.state & QStyle.State_Selected:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(palette["accent_soft"]))
            painter.drawRoundedRect(row, RADIUS_S, RADIUS_S)
        then, now, key = self._rooms(one, row)
        painter.setFont(text_font(FONT_CAPTION))
        painter.setPen(QColor(palette["text_2"]))
        painter.drawText(row.adjusted(0, 0, -SPACE_M, 0), Qt.AlignRight | Qt.AlignVCenter, key)
        self._write(painter, then, one.name, one.place, palette["text_2"], palette["text_3"])
        self._write(painter, now, one.new_name, one.new_place, palette["text"], palette["text_2"])
        draw_mark(painter, "arrow-right", QRectF(now.left() - ARROW, row.top(), ARROW - SPACE_S, row.height()), "text_3")
        painter.restore()

    def helpEvent(self, event, view, option, index):
        """What a row has no room for, whole."""
        one = index.data(Qt.UserRole)
        if one is None or event.type() != QEvent.ToolTip:
            return super().helpEvent(event, view, option, index)
        then, now, _key = self._rooms(one, QRectF(option.rect))
        cut = [
            words for room, *both in ((then, one.name, one.place), (now, one.new_name, one.new_place))
            for words, points in zip(both, (FONT_BODY, FONT_CAPTION))
            if QFontMetrics(text_font(points)).horizontalAdvance(words) > room.width()
        ]
        QToolTip.showText(event.globalPos(), "\n".join(cut), view.viewport(), option.rect)
        return True

    @staticmethod
    def _rooms(one, row):
        """The room in ``row`` for what it was and for what it is now, and the key at the end."""
        then, now = columns(row.adjusted(SPACE_M, 0, -SPACE_M, 0))
        key = native(one.keys[0]).replace("-", "−") if one.keys else ""  # (as wide as the plus over it)
        if key:
            now.setRight(now.right() - QFontMetrics(text_font(FONT_CAPTION)).horizontalAdvance(key) - SPACE_M)
        return then, now, key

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


class _List(QListView):
    """Its last row in sight fades while there is more below, as a page does."""

    def __init__(self):
        super().__init__()
        self._fade = FootFade(self)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fade.follow()


class _Heads(QWidget):
    """The words over the two columns of ``view``."""

    def __init__(self, texts, view):
        super().__init__()
        self._texts, self._view = texts, view
        self.setFixedHeight(20)
        view.verticalScrollBar().rangeChanged.connect(self.update)  # (the rows have less room beside it)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setFont(text_font(FONT_CAPTION, "medium"))
        painter.setPen(QColor(theme_manager.palette["text_2"]))
        rows = QRectF(self._view.viewport().rect()).translated(self._view.viewport().x(), 0)
        for text, room in zip(self._texts, columns(rows.adjusted(SPACE_M, 0, -SPACE_M, 0))):
            room.setHeight(self.height())
            painter.drawText(room, Qt.AlignLeft | Qt.AlignVCenter, text)
        painter.end()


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
        # (what the list finds one by: as in the finder, but its old name counts first)
        self._entries = [
            Entry(one.name, one.place, lambda one=one: one, was=one.new_place, first=known.first,
                  once=tuple(name.lower().rstrip("…") for name in one.names),
                  also=f"{one.new_name} {one.now if known.place else ''} {known.also} {KNOWN_BY.get(one.key, '')}".lower())
            for one in BEFORE
            for known in (COMMANDS.get(one.now, Command("")) if isinstance(one.now, str) else Command(""),)
        ]

        layout, foot = layout_with_foot(self)
        said = QLabel(
            "SolarViewer 2.0 has other menus and other words: look here for what you knew. "
            "What kept its name and its place is listed when you look for it.")
        said.setObjectName("Hint")
        said.setWordWrap(True)
        layout.addWidget(said)
        self.list = _List()
        self.list.setObjectName("RowList")
        self.search = _Field(self.list)
        self.search.setPlaceholderText("What it was called, or what you want to do")
        self.search.setAccessibleName("What to look for")
        as_search_field(self.search)
        self.search.textChanged.connect(self.show_matching)
        self.search.returnPressed.connect(lambda: self._show(self.list.currentIndex()))
        layout.addWidget(self.search)

        layout.addWidget(_Heads(("Before", "Now"), self.list))
        layout.addWidget(rule())
        self.model = _Rows(self.list)
        self.list.setModel(self.model)
        self.list.setItemDelegate(_Row(self.list))
        self.list.setMouseTracking(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setVerticalScrollMode(QListView.ScrollPerPixel)
        self.list.clicked.connect(self._show)
        layout.addWidget(self.list, 1)
        self._none = QWidget()
        nothing = QVBoxLayout(self._none)
        nothing.addStretch()
        nothing.addWidget(empty_note("No old name has these letters."))
        nothing.addWidget(link_button("Look for it with Find a command (Ctrl+K)", self._ask_the_finder), 0, Qt.AlignHCenter)
        nothing.addStretch()
        self._none.hide()
        layout.addWidget(self._none, 1)

        self.said = ElidedLabel("A click shows it in the window", role="Caption", mode=Qt.ElideRight)
        foot.addWidget(self.said, 1)
        box, _ = button_bar(secondary=("Close", self.accept))
        foot.addWidget(box)

        self.setMinimumSize(520, 360)
        fit_to_screen(self, WIDE, 640)
        self.show_matching("")
        self.search.setFocus()

    def show_matching(self, text):
        """List what ``text`` finds, the best first; without one all that have another
        name or place now, under the menus and windows that they were in."""
        if text.strip():
            rows = [entry.run() for entry in found(text, self._entries)]
        else:
            rows = [row for heading, ones in by_place() for row in (heading, *ones)]
        self.model.show(rows)
        self.list.setVisible(bool(rows))
        self._none.setVisible(not rows)
        if rows:
            self.list.setCurrentIndex(self.model.index(int(isinstance(rows[0], str))))
            self.list.scrollToTop()

    def _show(self, index):
        """Show the place of the one at ``index`` in the main window, or say why
        it is not there to be seen now."""
        one = index.data(Qt.UserRole) if index.isValid() else None
        if one is None:
            return
        if self._main.show_place(one, self._back):
            go_aside(self)
            self._main.activateWindow()
        else:
            self.said.setFullText(f"{one.new_name}: {one.new_place}. {self._main.why_no_place(one)}.")

    def _ask_the_finder(self):
        """The finder of the main window, with the words typed here."""
        typed = self.search.text()
        self.accept()
        self._main.find_command(typed)

    def _back(self):
        bring_forward(self)
        self.search.setFocus()

    def done(self, result):
        self._main.pointer.leave()
        super().done(result)
