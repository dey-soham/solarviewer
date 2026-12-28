"""
The keys of a window and what they do, in groups, with a field to find one: those
of the main one (Help > Keyboard shortcuts), and F1 in the windows for other
files.
"""

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..ui.geometry import fit_to_screen, needed_height
from ..ui.icons import as_search_field
from ..ui.styles import SPACE_M, SPACE_S
from ..ui.widgets import button_bar, dialog_layout, empty_note, key_caps, key_parts

# What a key does is given at least this width (pixels)
TEXT_WIDTH = 250
OTHERS = "The other windows have keys of their own, shown in their menus and tooltips."


class ShortcutsDialog(QDialog):
    """``columns``: groups of shortcuts, a list of them for each of two
    columns, which stand side by side where the window is wide enough and
    one under the other where it is not. A group is (title, rows), a row
    (keys, what they do) or, with more words to find it by, which its
    tooltip shows, (keys, what they do, more); keys that do the same are
    written with "  or  " between them. ``note`` stands under them."""

    def __init__(self, columns, parent=None, note=OTHERS):
        super().__init__(parent)
        self.setWindowTitle("Keyboard shortcuts")
        self._groups = []  # (group box, its title, its rows as (widgets, words, keys))
        self._side_by_side = None

        layout = dialog_layout(self)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find a key or what it does: zoom, save, Ctrl+S…")
        self.search.setToolTip("Keeps the shortcuts with all these words, or with this key. Esc empties it")
        as_search_field(self.search)
        self.search.textChanged.connect(self.show_matching)
        layout.addWidget(self.search)

        self._none_found = empty_note("No shortcut matches. Clear the field to see them all.")
        self._none_found.hide()
        layout.addWidget(self._none_found, 1)

        content = QWidget()
        self._across = QHBoxLayout(content)
        self._across.setContentsMargins(0, 0, SPACE_S, 0)
        self._across.setSpacing(SPACE_M)
        self._columns = []
        for _ in columns:
            column = QVBoxLayout()
            column.setSpacing(SPACE_M)
            column.addStretch()
            self._across.addLayout(column)
            self._columns.append(column)
        self._boxes = [[self._group(title, rows) for title, rows in groups] for groups in columns]

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setWidget(content)
        layout.addWidget(self._scroll, 1)

        note = QLabel(note)
        note.setObjectName("Hint")
        note.setWordWrap(True)
        layout.addWidget(note)
        box, _ = button_bar(secondary=("Close", self.accept))
        layout.addWidget(box)

        # The keys' column is as wide as the widest keys, in every group, so
        # that what they do lines up
        self._arrange(False)
        content.ensurePolished()  # (the caps' size is the stylesheet's)
        keys_width = max(
            caps.sizeHint().width() for _, _, rows in self._groups for (caps, _), _, _ in rows
        )
        for group, _, _ in self._groups:
            group.layout().setColumnMinimumWidth(0, keys_width)
        self._column_width = keys_width + TEXT_WIDTH + 2 * SPACE_M
        width = self._column_width + 4 * SPACE_M
        self.setMinimumSize(width, max(320, needed_height(self, width)))
        fit_to_screen(self, 2 * self._column_width + 5 * SPACE_M, 760)
        self.search.setFocus()

    def _group(self, title, rows):
        group = QGroupBox(title)
        grid = QGridLayout(group)
        grid.setContentsMargins(0, 0, 0, SPACE_M)
        grid.setHorizontalSpacing(SPACE_M)
        grid.setVerticalSpacing(SPACE_S)
        grid.setColumnStretch(1, 1)
        shown = []
        for number, (keys, text, *more) in enumerate(rows):
            keys = [key.strip() for key in keys.split("  or  ")]
            caps = key_caps(keys)
            label = QLabel(text)
            label.setWordWrap(True)
            label.setToolTip(" ".join(more))
            grid.addWidget(caps, number, 0, Qt.AlignTop)
            grid.addWidget(label, number, 1)
            words = " ".join([*keys, text, *more]).lower()
            whole = {key.lower() for key in keys} | {part.lower() for key in keys for part in key_parts(key)}
            shown.append(((caps, label), words, whole))
        self._groups.append((group, title.lower(), shown))
        return group

    def _arrange(self, side_by_side):
        """The groups in their two columns, or all in the first one."""
        if side_by_side == self._side_by_side:
            return
        self._side_by_side = side_by_side
        for number, groups in enumerate(self._boxes):
            self._across.setStretch(number, 1 if side_by_side or number == 0 else 0)
            column = self._columns[number if side_by_side else 0]
            for group in groups:
                for layout in self._columns:
                    layout.removeWidget(group)
                column.insertWidget(column.count() - 1, group)  # (before the stretch)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._arrange(self.width() >= 2 * self._column_width + 5 * SPACE_M)

    def show_matching(self, text):
        """Show the shortcuts ``text`` is a key of ("r", "ctrl+s"), else
        those with all its words in their keys or in what they do, and the
        groups titled so ("mouse"), else those with them in the two."""
        text = text.lower().strip()
        words = text.split()
        ways = [
            lambda title, row, keys: all(word in row for word in words) or set(words) <= set(title.split()),
            lambda title, row, keys: all(word in f"{title} {row}" for word in words),
        ]
        if len(text) == 1 or "+" in text:
            ways.insert(0, lambda title, row, keys: text in keys)
        for matches in ways:
            found = [[matches(title, row, keys) for _, row, keys in rows] for _, title, rows in self._groups]
            if any(map(any, found)):
                break
        for (group, _, rows), hits in zip(self._groups, found):
            for (widgets, _, _), hit in zip(rows, hits):
                for widget in widgets:
                    widget.setVisible(hit)
            group.setVisible(any(hits))
        self._scroll.setVisible(any(map(any, found)))
        self._none_found.setVisible(not any(map(any, found)))

    def keyPressEvent(self, event):
        # Esc empties the field first, and closes the window when it is empty
        if event.key() == Qt.Key_Escape and self.search.text():
            self.search.clear()
            return
        super().keyPressEvent(event)
