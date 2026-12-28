"""
File > Manage cache…: what SolarViewer keeps on this computer, and clearing it.
Measuring and clearing are the main window's (core/remote_mode.py).
"""

from PyQt5.QtCore import pyqtSignal
from PyQt5.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QStyle,
    QStyleOptionButton,
    QVBoxLayout,
    QWidget,
)

from ..ui.geometry import available_size, needed_height
from ..ui.styles import SPACE_M, SPACE_S, SPACE_XS, set_hand_cursor, set_tone
from ..ui.widgets import button_bar, dialog_layout, empty_note, foot_buttons


class CacheDialog(QDialog):
    """``caches``: [(key, name, what it holds, where it is, bytes, files)];
    ``size_text(bytes)`` writes a size. What to clear goes out in
    ``clearRequested``, as the keys of the caches ticked."""

    clearRequested = pyqtSignal(list)

    def __init__(self, caches, size_text, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Manage cache")
        self.setMinimumWidth(500)
        self._size_text = size_text
        self._sizes = {key: size for key, _name, _holds, _where, size, _files in caches}
        self.boxes = {}  # key: its check box
        self._scroll = None
        layout = dialog_layout(self)

        if not caches:
            layout.addWidget(empty_note("Nothing is kept: the caches are empty."), 1)
            box, _ = button_bar(secondary=("Close", self.reject))
            layout.addWidget(box)
            return

        about = QLabel(
            "What SolarViewer keeps on this computer. What is cleared is fetched again when it is "
            "needed, unless it says otherwise."
        )
        about.setObjectName("Hint")
        about.setWordWrap(True)
        layout.addWidget(about)

        cards = QWidget()
        column = QVBoxLayout(cards)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(SPACE_S)
        for key, name, holds, where, size, files in caches:
            files = "1 file" if files == 1 else f"{files:,} files"
            column.addWidget(self._card(key, name, holds, where, f"{size_text(size)} · {files}"))
        column.addStretch()
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setWidget(cards)
        layout.addWidget(self._scroll, 1)

        row = QHBoxLayout()
        row.setSpacing(SPACE_S)
        self.all_button = QPushButton("Select all")
        self.all_button.setToolTip("Tick every cache of the list")
        self.all_button.clicked.connect(lambda: [box.setChecked(True) for box in self.boxes.values()])
        self.chosen = QLabel()
        self.chosen.setObjectName("Hint")
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        self.clear_button = QPushButton("Clear selected")
        self.clear_button.clicked.connect(lambda: self.clearRequested.emit(self.selected()))
        for button in (self.all_button, cancel):
            button.setObjectName("GhostButton")
        for button in (self.all_button, cancel, self.clear_button):
            button.setAutoDefault(False)  # (Enter clears nothing)
        foot_buttons(cancel, self.clear_button)
        row.addWidget(self.all_button)
        row.addSpacing(SPACE_XS)
        row.addWidget(self.chosen)
        row.addStretch()
        row.addWidget(cancel)
        row.addWidget(self.clear_button)
        layout.addLayout(row)
        self._follow_choice()
        set_hand_cursor(self)

    def _card(self, key, name, holds, where, size):
        """One cache: its check box and size, and what it holds under them."""
        card = QFrame()
        card.setObjectName("Card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(SPACE_M, SPACE_S, SPACE_M, SPACE_S)
        layout.setSpacing(SPACE_XS)
        box = QCheckBox(name)
        box.setToolTip(f"In {where}")
        box.toggled.connect(self._follow_choice)
        self.boxes[key] = box
        size_label = QLabel(size)
        size_label.setObjectName("Meta")
        row = QHBoxLayout()
        row.addWidget(box, 1)
        row.addWidget(size_label)
        layout.addLayout(row)
        about = QLabel(holds)
        about.setObjectName("Hint")
        about.setWordWrap(True)
        box.ensurePolished()
        option = QStyleOptionButton()
        box.initStyleOption(option)
        # (under the name, past the box)
        about.setIndent(box.style().subElementRect(QStyle.SE_CheckBoxContents, option, box).left())
        layout.addWidget(about)
        return card

    def selected(self):
        """The keys of the caches ticked."""
        return [key for key, box in self.boxes.items() if box.isChecked()]

    def _follow_choice(self):
        """How much would go. Clear selected only with something ticked, Select
        all only with something left to tick."""
        chosen, whole = self.selected(), sum(self._sizes.values())
        some = sum(self._sizes[key] for key in chosen)
        self.chosen.setText(
            f"{self._size_text(some)} of {self._size_text(whole)}" if chosen else f"{self._size_text(whole)} in all"
        )
        self.clear_button.setEnabled(bool(chosen))
        self.clear_button.setToolTip(
            "Delete what the ticked caches hold" if chosen else "Tick what to clear first"
        )
        # (in red only while it can clear: the tone has no dimmed look)
        set_tone(self.clear_button, "error" if chosen else None)
        self.all_button.setEnabled(len(chosen) < len(self.boxes))

    def showEvent(self, event):
        """As tall as the list, the screen allowing: it scrolls from there on."""
        super().showEvent(event)
        if self._scroll is None or event.spontaneous():  # (back from being minimised)
            return
        # (beside a scroll bar: Qt keeps one that has shown, unless there is
        # room for the list as it is with the bar)
        beside = self._scroll.width() - self._scroll.verticalScrollBar().sizeHint().width()
        needed = needed_height(self._scroll.widget(), beside)
        self.layout().activate()
        needed += self.height() - self._scroll.height()  # (what is around it)
        self.setMinimumHeight(min(needed, 300))
        self.resize(self.width(), min(needed, int(available_size(self).height() * 0.9)))
