"""
Small helpers of the Create Video window: output formats, frame size
presets, durations, its form controls, and images of the main window.
"""

import math
import os

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ...processing.fits_io import is_casa_image


OUTPUT_FORMATS = [
    ("MP4 (H.264)", ".mp4"),
    ("WebM (VP9)", ".webm"),
    ("GIF", ".gif"),
    ("AVI", ".avi"),
    ("PNG frames", ".png"),
]


OWN_TIP = Qt.UserRole + 1  # an item's tooltip while it is offered (set_item_enabled)

SIZE_PRESETS = [
    ("Auto (1000 px)", 0),
    ("720 px tall", 720),
    ("1080 px tall", 1080),
    ("1440 px tall", 1440),
    ("2160 px tall (4K)", 2160),
]


def hint(text):
    """A form row's name, or a word between its controls."""
    label = QLabel(text)
    label.setObjectName("Hint")
    return label


def tab_page():
    """A tab's scrolling page: (its scroll area, the layout to fill)."""
    scroll = QScrollArea()
    scroll.setFocusPolicy(Qt.NoFocus)  # (Tab goes from control to control)
    scroll.setWidgetResizable(True)
    content = QWidget()
    layout = QVBoxLayout(content)
    layout.setContentsMargins(0, 12, 8, 12)
    layout.setSpacing(12)
    scroll.setWidget(content)
    return scroll, layout


class Form(QFormLayout):
    """Rows of a name and its controls, or of controls alone, some of which
    can be hidden: out of the layout then, as Qt leaves the gap of a row
    whose widgets are hidden."""

    def __init__(self, parent):
        super().__init__(parent)
        self.rows = []  # [(name, controls) or (None, controls)], shown or not

    def addRow(self, *widgets):
        super().addRow(*widgets)
        self.rows.append((None, *widgets)[-2:])

    def show_row(self, controls, visible=True):
        """Show or hide the row of the widget ``controls``."""
        if visible == (self.indexOf(controls) >= 0):
            return
        index = [widget for _, widget in self.rows].index(controls)
        widgets = [widget for widget in self.rows[index] if widget is not None]
        if visible:
            above = sum(self.indexOf(widget) >= 0 for _, widget in self.rows[:index])
            self.insertRow(above, *widgets)
        else:
            self.takeRow(controls)
        for widget in widgets:
            widget.setVisible(visible)


def form_group(title, layout):
    """A titled group of rows (a name and its controls) added to ``layout``:
    (the group, its Form)."""
    group = QGroupBox(title)
    form = Form(group)
    form.setContentsMargins(12, 4, 12, 8)
    form.setVerticalSpacing(8)
    form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
    layout.addWidget(group)
    return group, form


def controls_row(*items, stretch=False):
    """Controls side by side in one row of a form: a string is a word between
    them, and a (widget, stretch) pair shares the row's width. ``stretch``
    leaves the rest of the row free."""
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(8)
    for item in items:
        if isinstance(item, str):
            layout.addWidget(hint(item))
        elif isinstance(item, tuple):
            layout.addWidget(*item)
        else:
            layout.addWidget(item)
    if stretch:
        layout.addStretch()
    return row


def enable_with_reason(widget, enabled, tip, reason=""):
    """Enable ``widget``, with its tooltip ``tip``, or disable it, with a
    tooltip that says why."""
    widget.setEnabled(enabled)
    widget.setToolTip(tip if enabled else reason)


def same_width(*labels):
    """Give ``labels`` the width of the widest: words between controls in
    rows one above the other ("Min" / "Low"), so the controls line up."""
    width = max(label.sizeHint().width() for label in labels)
    for label in labels:
        label.setMinimumWidth(width)


def line_up_forms(container):
    """Give the row names of every form in ``container`` (a tab's groups,
    each a form of its own) one width, so their fields start at one x."""
    labels = [name for form in container.findChildren(Form) for name, _ in form.rows if name]
    if labels:
        same_width(*labels)


class NumberEdit(QLineEdit):
    """A field for a number of any size: shown with six figures, as the main
    window shows its range, and kept in full. A number counts as it is
    typed; text that is none goes back to the number on leaving the field."""

    valueChanged = pyqtSignal(float)

    def __init__(self, value=0.0, parent=None):
        super().__init__(parent)
        self._value = math.nan
        self.textEdited.connect(self._typed)
        self.editingFinished.connect(self._show)
        self.setValue(value)

    @staticmethod
    def _number(text):
        """The number ``text`` says, or None."""
        try:
            value = float(text.strip())
        except ValueError:
            return None
        return value if math.isfinite(value) else None

    def value(self):
        return self._value

    def setValue(self, value):
        value = float(value)
        changed = value != self._value
        self._value = value
        self._show()
        if changed:
            self.valueChanged.emit(value)

    def _typed(self, text):
        value = self._number(text)
        if value is not None and value != self._value:
            self._value = value
            self.valueChanged.emit(value)

    def _show(self):
        if self._number(self.text()) != self._value:  # (else as it was typed)
            self.setText(f"{self._value:.6g}")
        # A long number would otherwise show its end, hiding sign and digits
        self.setCursorPosition(0)


def _format_duration(seconds):
    """'0.3 s', '45 s', '3 min', '1 h 20 min'."""
    if seconds < 10:
        return f"{seconds:.1f} s"
    seconds = int(round(seconds))
    if seconds < 60:
        return f"{seconds} s"
    minutes = round(seconds / 60)
    if minutes < 60:
        return f"{minutes} min"
    return f"{minutes // 60} h {minutes % 60} min"


def is_image(path):
    """Whether ``path`` is an image the video can show: a FITS file (also
    compressed) or a CASA image."""
    from ...processing.fits_io import FITS_SUFFIXES

    return is_casa_image(path) or (
        os.path.isfile(path) and path.lower().endswith(FITS_SUFFIXES)
    )


def stretch_name(stretch):
    """The Display tab's name of a stretch as the main window names it."""
    return {"zscale": "ZScale", "histeq": "Histogram equalization"}.get(stretch, stretch.capitalize())


def viewer_tab(main_window):
    """The main window's current tab, or None."""
    tab_widget = getattr(main_window, "tab_widget", None)
    return tab_widget.currentWidget() if tab_widget is not None else None


def viewer_image(main_window):
    """(image file, coordinates, unit) of the main window's current tab: the
    file that was opened, and what it is shown converted to with the controls
    RA/Dec | Solar XY ("radec", "hpc") and Jy/beam | K ("jy", "k"), "native"
    where it is shown as the file is."""
    tab = viewer_tab(main_window)
    if not getattr(tab, "imagename", None):
        return None, "native", "native"
    if hasattr(tab, "converted_to"):
        path, (frame, unit) = tab.source_path(), tab.converted_to()
    else:
        path, (frame, unit) = _opened_file(tab), tab._converted_view()[:2]
    return path, {"solar": "hpc", None: "native"}.get(frame, frame), unit or "native"


def _opened_file(tab):
    """The file opened in ``tab``: not the converted copy of it, in the
    temporary folder, that the tab may show."""
    from ...core.compare import image_path, is_own_copy

    path = image_path(tab)
    if is_own_copy(path):
        # Converted twice, a tab has forgotten the file itself, but not its
        # place among the files of its folder
        files, index = getattr(tab, "_file_list", []), getattr(tab, "_file_list_index", -1)
        path = files[index] if 0 <= index < len(files) else None
    return path


def set_item_enabled(combo, index, enabled, reason=""):
    """Offer the item ``index`` of ``combo``, with its own tooltip, or grey it
    with one that says why it is not. Quietly: the item chosen stays."""
    item = combo.model().item(index)
    flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable
    was_blocked = combo.blockSignals(True)
    try:
        if item.data(OWN_TIP) is None:
            item.setData(item.toolTip(), OWN_TIP)
        item.setFlags(item.flags() | flags if enabled else item.flags() & ~flags)
        item.setToolTip(item.data(OWN_TIP) if enabled else reason)
    finally:
        combo.blockSignals(was_blocked)
