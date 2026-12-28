"""
Telling the user, in plain words, that something went wrong or is missing: the
subject as a heading, what happened and what to do under it, and the technical
detail (the exception, a traceback) behind "Show details…". And asking, before
something would be lost. What needs no answer and stops nobody is said another
way (ui/messages.py).

A command that needs an image or a region while there is none says so with
``say_image_needed`` or ``say_region_needed``, so that it reads the same
everywhere. (The menus grey such commands, with the same words: core/menus.py.)
"""

from PyQt5 import sip
from PyQt5.QtCore import QEvent, Qt
from PyQt5.QtWidgets import QDialogButtonBox, QFrame, QGridLayout, QLabel, QLineEdit, QMessageBox, QTextEdit, QVBoxLayout

from ..core.places import menu_path, menu_path_and_key
from .icons import icon_pixmap
from .styles import SPACE_L, SPACE_M, SPACE_S, SPACE_XL, themed
from .widgets import as_typed

WIDE = 400  # a box, in pixels, and
WIDE_WITH_DETAILS = 640
_SIGNS = {
    QMessageBox.Critical: ("circle-alert", "error"),
    QMessageBox.Warning: ("triangle-alert", "warning"),
    QMessageBox.Information: ("info", "info"),
}

IMAGE_NEEDED = f"Open an image first: {menu_path_and_key('open')}, or drop one on the window"
REGION_NEEDED = "Draw a region first, with the tool Region (B)"
REGIONS_NEEDED = f"There are no regions on this image: draw one, or take those of a file ({menu_path('load regions')})"
SELECTION_NEEDED = "Select a region first: draw one, or click one on the picture"
SELECTED_NEEDED = "Select a region, a line or an annotation first: click it on the picture"
COMPOSITE_NEEDED = f"Make a composite first: {menu_path_and_key('composite')}"
ONE_IMAGE_NEEDED = "The composite has its own colours: show this image alone (C) to change those of the image"
SERIES_NEEDED = "There is no other image to play"  # (the player says more: Player.why_not)
FREQUENCIES_NEEDED = "This needs images at several frequencies, in one folder or in folders named FREQ_…MHz beside each other"
CUBE_NEEDED = "This image is no cube: it has one channel"
RADIO_NEEDED = "This is no radio image: its noise is not measured"
POLARIZATION_NEEDED = "This image has one Stokes parameter, or none"
UNIT_NEEDED = "This needs an image in Jy/beam or K that says what its beam is"
VALUES_NEEDED = "This needs values in Jy/beam or K, not a ratio or an angle, and the size of the beam"
PLACE_NEEDED = "This needs an image with coordinates on the sky"
NOT_ON_SERVER = "These images are on a server, and this reads all of the folder: copy it to this computer first"
BACKGROUND_NEEDED = "This image has no background stored with it, as the prepared images of LASCO, COR1 and COR2 have"
ITSELF_NEEDED = f"Not of a difference: show the image itself first ({menu_path('image itself')})"
SERVER_NEEDED = f"Connect to a server first: {menu_path_and_key('connect')}"
IN_SOLAR_XY = f"Of a difference: show it in Solar XY, then save it ({menu_path('save fits')})"
IN_KELVIN = f"Of a difference: show it in K, then save it ({menu_path('save fits')})"
OPEN_FAILED = "The window could not be opened. Try again; the details say what went wrong."


def dress(box):
    """Give the message box ``box``, about to show, the look of the program's:
    its subject as a heading, what it says under it, a small sign of what kind
    it is unless it asks, and its buttons, all in a width of its own. A box
    with one text (``QMessageBox.warning``, or one of Qt's own) has its title
    for a subject. ``box.text()`` and the like stay as they are."""
    box.ensurePolished()  # (with its style Qt lays it out anew)
    if box.layout().objectName() == "BoxLayout":
        return
    for name in ("qt_msgbox_label", "qt_msgbox_informativelabel", "qt_msgboxex_icon_label"):
        label = box.findChild(QLabel, name)
        if label is not None:
            label.hide()
    subject, said = box.text(), box.informativeText()
    if not said:
        subject, said = box.windowTitle(), box.text()

    sip.delete(box.layout())
    grid = QGridLayout(box)
    grid.setObjectName("BoxLayout")
    grid.setContentsMargins(SPACE_XL, SPACE_XL, SPACE_XL, SPACE_L)
    grid.setSpacing(0)
    grid.setColumnStretch(1, 1)
    grid.setRowMinimumHeight(0, 20)
    beside = 0
    sign = _SIGNS.get(box.icon())
    if sign is not None:
        # (no IconLabel: Python lets go of a box that Qt made, and of what is painted in Python on it)
        picture = QLabel(box)
        picture.setObjectName("BoxSign")
        themed(picture, lambda palette: picture.setPixmap(icon_pixmap(sign[0], 20, palette[sign[1]])))
        picture.show()
        grid.addWidget(picture, 0, 0, Qt.AlignTop)
        beside = 20 + SPACE_M
    grid.setColumnMinimumWidth(0, beside)
    grid.setColumnMinimumWidth(1, WIDE - 2 * SPACE_XL - beside)
    for row, (text, role) in enumerate(((subject, "Heading"), (said, "BoxText"))):
        label = QLabel(text, box)
        label.setObjectName(role)
        label.setTextFormat(box.textFormat())
        label.setWordWrap(True)
        # A path or a command in it is there to be copied
        label.setTextInteractionFlags(Qt.TextBrowserInteraction)
        label.setFocusPolicy(Qt.NoFocus)  # (the keys are for the buttons)
        label.setOpenExternalLinks(True)
        label.setContentsMargins(0, SPACE_S if row else 0, 0, 0)
        label.setVisible(bool(text))
        grid.addWidget(label, row, 1)
    if box.checkBox() is not None:
        grid.addWidget(box.checkBox(), 2, 1)
    details = next((part for part in box.children() if part.metaObject().className() == "QMessageBoxDetailsText"), None)
    if details is not None:
        text = details.findChild(QTextEdit)
        text.ensurePolished()
        lines = text.toPlainText().count("\n") + 1
        text.setFixedHeight(min(max(lines, 4), 14) * text.fontMetrics().lineSpacing() + 2 * SPACE_S)
        details.layout().setContentsMargins(0, SPACE_L, 0, 0)
        details.findChild(QFrame, options=Qt.FindDirectChildrenOnly).setVisible(False)  # (a line over it)
        details.setMinimumWidth(WIDE_WITH_DETAILS - 2 * SPACE_XL)
        grid.addWidget(details, 3, 0, 1, 2)
    grid.setRowMinimumHeight(4, SPACE_XL)
    row = box.findChild(QDialogButtonBox)
    row.layout().setSpacing(SPACE_S)
    grid.addWidget(row, 5, 0, 1, 2)
    for button in box.buttons():
        # (Qt gave it the look of a button without a role as the box got it: what deletes was not red)
        button.style().unpolish(button)
        button.style().polish(button)
        button.updateGeometry()
    # (Qt would squeeze them down to the least width that the style sheet gives a
    # button: of three with long names the words were cut off)
    grid.setColumnMinimumWidth(1, max(WIDE - 2 * SPACE_XL, row.sizeHint().width()) - beside)


def word_details_button(box):
    """Sentence case on the details button of ``box``, after its
    setDetailedText and setWindowModality: Qt writes "Show Details..." back
    then, and on every press (after which it is worded again: queued)."""
    button = next(button for button in box.buttons() if box.buttonRole(button) == QMessageBox.ActionRole)
    # Qt made this button: held by its own handler alone, both would go in
    # Python's next garbage collection, and a press then crash
    box.details_button = button
    button.setObjectName("GhostButton")
    button.setText("Show details…")
    button.clicked.connect(
        lambda: button.setText("Hide details…" if button.text().startswith("Hide") else "Show details…"),
        Qt.QueuedConnection,
    )


def add_log_button(box, window, path):
    """The way from the message box ``box`` to the log file ``path`` of what
    it tells of, which the main window ``window`` opens."""
    button = box.addButton("Show the log", QMessageBox.ActionRole)
    button.setToolTip(f"Open {as_typed(str(path))} in the Log files window")
    button.clicked.disconnect()  # (it would close the box, which says where the report is)
    button.clicked.connect(lambda: window.show_log(path))
    box.setEscapeButton(QMessageBox.Ok)  # (with a second button Qt knows of none)


class _Box(QMessageBox):
    def setVisible(self, visible):
        if visible:
            dress(self)
        super().setVisible(visible)

    def changeEvent(self, event):
        if event.type() == QEvent.StyleChange and self.layout().objectName() == "BoxLayout":
            self.updateGeometry()  # (the theme was changed: QMessageBox would lay itself out in its own way)
        else:
            super().changeEvent(event)


def message_box(parent, icon, title, message, detail=None, buttons=QMessageBox.Ok, modality=None):
    """A box saying ``title`` (what it is about, as a heading) over
    ``message``, with ``detail`` (an exception or text) for a bug report. The
    title is in the box as well as on its title bar, which some desktops do
    not show. To wait for it, ``exec_()`` it; to show it and go on, give its
    ``modality``. (``message`` may hold formatting: names in it go through
    ``widgets.as_typed``, as the functions below see to themselves.)"""
    box = _Box(icon, title, as_typed(title), buttons, parent)
    if modality is not None:
        box.setWindowModality(modality)
    box.setInformativeText(message)
    if detail:
        box.setDetailedText(str(detail))
        word_details_button(box)
    if buttons & QMessageBox.Ok:
        box.setDefaultButton(QMessageBox.Ok)  # (not Show details, which comes first)
    return box


def show_error(parent, title, message, detail=None):
    """What went wrong: waits until it is read."""
    message_box(parent, QMessageBox.Critical, title, as_typed(message), detail).exec_()


def show_warning(parent, title, message, detail=None):
    """What cannot be done as things are, and what to do: waits until it is read."""
    message_box(parent, QMessageBox.Warning, title, as_typed(message), detail).exec_()


def ask(parent, title, message, yes, no="Cancel", icon=QMessageBox.Question, harmless=False, loses=True):
    """Whether to go on, before something would be lost: ``title`` is the
    question ("Delete 3 regions?"), ``message`` what would be lost, and the
    buttons say what they do ("Delete them", "Keep them"). ``no`` is what Enter
    and Esc press: what cannot be undone takes a click, on a red button (not
    where it ``loses`` nothing). Enter presses ``yes`` where that is
    ``harmless``."""
    box = message_box(parent, icon, title, as_typed(message), buttons=QMessageBox.NoButton)
    go_on = box.addButton(yes, QMessageBox.AcceptRole)
    stop = box.addButton(no, QMessageBox.RejectRole)
    stop.setObjectName("GhostButton" if harmless else "PlainButton")
    if loses and not harmless:
        go_on.setObjectName("DangerButton")
    box.setDefaultButton(go_on if harmless else stop)
    box.setEscapeButton(stop)
    box.exec_()
    return box.clickedButton() is go_on


def ask_text(parent, title, message, name, text, yes, select=None, empty=None):
    """One line that ``title`` needs, as a box: the field, its ``name`` for a
    screen reader, begins with ``text``, the first ``select`` letters of it (all)
    marked to be typed over. The button that takes it says ``yes``, and Enter
    presses it. Left empty it is no answer, unless ``empty`` says in the field
    what it is then. Returns the line, or None if there is to be none."""
    box = message_box(parent, QMessageBox.Question, title, as_typed(message), buttons=QMessageBox.NoButton)
    go_on = box.addButton(yes, QMessageBox.AcceptRole)
    stop = box.addButton("Cancel", QMessageBox.RejectRole)
    stop.setObjectName("GhostButton")
    box.setDefaultButton(go_on)
    box.setEscapeButton(stop)
    dress(box)
    field = QLineEdit(text)
    field.setAccessibleName(name)
    if empty is None:
        field.textChanged.connect(lambda typed: go_on.setEnabled(bool(typed.strip())))
    else:
        field.setPlaceholderText(empty)
    under = QVBoxLayout()
    under.setContentsMargins(0, SPACE_M, 0, 0)
    under.addWidget(field)
    box.layout().addLayout(under, 2, 1)
    field.ensurePolished()  # (so that it knows its letters)
    field.setMinimumWidth(min(field.fontMetrics().horizontalAdvance(text) + 2 * SPACE_L, 480))  # (to see all of it)
    field.setFocus()
    field.setSelection(0, len(text) if select is None else select)
    box.exec_()
    return field.text().strip() if box.clickedButton() is go_on else None


def say_image_needed(widget):
    """Say in the status bar of the main window ``widget`` is in, or was
    opened from, that a command needs an image."""
    _say(widget, IMAGE_NEEDED)


def say_region_needed(widget):
    """The same of a region."""
    _say(widget, REGION_NEEDED)


def _say(widget, text):
    window = widget.window()
    while not hasattr(window, "statusBar"):
        window = window.parentWidget().window()
    window.statusBar().showMessage(text, 8000)
