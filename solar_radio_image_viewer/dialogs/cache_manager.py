"""
The page Storage of the preferences (dialogs/preferences.py): what SolarViewer
keeps on this computer, how much room it takes, and clearing it. Measuring and
clearing are the main window's (core/remote_mode.py).
"""

from functools import partial
from typing import NamedTuple

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSizePolicy, QWidget

from ..ui.activity import ActivityLabel
from ..ui.styles import SPACE_M, set_tone
from ..ui.widgets import discard, link_button
from ..utils.sizes import size_text
from ..utils.words import counted
from .settings_page import SettingRow, SettingsPage


class Kept(NamedTuple):
    """Something that is kept on this computer."""

    key: str
    name: str
    holds: str  # what it is, in a sentence
    where: str  # its folder
    size: int  # bytes
    files: int
    lost: bool  # cleared, it does not come back by itself


class StoragePage(SettingsPage):
    """``show_kept`` fills it. What is to be cleared goes out in ``clearRequested``, as the
    keys of what is kept."""

    clearRequested = pyqtSignal(list)

    def __init__(self, measure, parent=None):
        super().__init__("Storage", "What SolarViewer keeps on this computer, to have it at once the next time.", parent)
        self.kept = []  # what is on the page
        self.buttons = {}  # key: the button that clears it
        self._groups = []  # the widgets that show it

        head = QWidget()
        row = QHBoxLayout(head)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SPACE_M)
        self.total = ActivityLabel(label=QLabel())
        self.total.label.setObjectName("Heading")
        self.total.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)
        self.again = link_button("Try again", measure)
        self.all_button = QPushButton("Clear all…")
        self.all_button.clicked.connect(lambda: self.clearRequested.emit(list(self.buttons)))
        for button in (self.again, self.all_button):
            button.setAutoDefault(False)  # (Enter clears nothing)
            button.hide()
        row.addWidget(self.total)
        row.addWidget(self.again)
        row.addStretch()
        row.addWidget(self.all_button)
        self.add(head)
        self.total.start("Measuring…")

    def show_kept(self, kept):
        """``kept``, a list of ``Kept``; None if it could not be measured."""
        at = next((n for n, button in enumerate(self.buttons.values()) if button.hasFocus()), None)
        for widget in self._groups:
            discard(widget)
        self.kept, self.buttons, self._groups = kept or [], {}, []
        set_tone(self.total.label, "error" if kept is None else None)
        self.again.setVisible(kept is None)
        self.all_button.setVisible(bool(kept) and len(kept) > 1)
        self.total.stop(
            "It could not be measured" if kept is None
            else f"{size_text(sum(one.size for one in kept))} in all" if kept
            else "Nothing is kept now"
        )
        for lost, heading in ((False, "Comes back when it is needed"), (True, "Gone for good once it is cleared")):
            some = sorted((one for one in self.kept if one.lost == lost), key=lambda one: -one.size)
            if some:
                group = self.add_group(heading)
                self._groups.append(group)
                for one in some:
                    group.add(self._row(one))
                group.show()  # (at once: Qt would do it after the next painting, and the page was empty in that)
        if at is not None and self.buttons:
            list(self.buttons.values())[min(at, len(self.buttons) - 1)].setFocus(Qt.OtherFocusReason)

    def _row(self, one):
        size = QLabel(size_text(one.size))
        clear = QPushButton("Clear")
        clear.setAutoDefault(False)
        clear.setAccessibleName(f"Clear: {one.name}")
        clear.clicked.connect(partial(self._clear, one.key))
        self.buttons[one.key] = clear
        both = QWidget()
        line = QHBoxLayout(both)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(SPACE_M)
        line.addWidget(size)
        line.addWidget(clear)
        row = SettingRow(one.name, one.holds, both)
        row.setToolTip(f"{counted(one.files, 'file')} in {one.where}")
        return row

    def _clear(self, key, *_checked):
        self.clearRequested.emit([key])
