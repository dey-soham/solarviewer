"""
Small helpers of the window Save video: its formats and sizes, lengths of time in
words, boxes that keep what they say under other words, and images of the main window.
"""

import os

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QWidget

from ...processing.fits_io import is_casa_image
from ...processing.planes import cube_of
from ...ui.styles import CONTROL_HEIGHT, SPACE_S
from ...utils.reasons import capital, why_failed

OUTPUT_FORMATS = [
    ("MP4 (H.264)", ".mp4"),
    ("WebM (VP9)", ".webm"),
    ("GIF", ".gif"),
    ("AVI", ".avi"),
    ("PNG frames", ".png"),
]

# How high the frames are, in pixels (0: the longer side has 1,000)
SIZE_PRESETS = [
    ("720 px high", 720),
    ("1080 px high", 1080),
    ("1440 px high", 1440),
    ("2160 px high (4K)", 2160),
    ("1000 px, longer side", 0),
]

OWN_TIP = Qt.UserRole + 1  # an item's tooltip while it is offered (set_item_enabled)
KEPT_AS = Qt.UserRole + 2  # what settings that are kept have for an item, if not its words


IMAGES_UNREAD, FOLDER_UNREAD = "The images could not be read", "The folder could not be read"  # what another try can mend


def reason_of(error):
    """Why something failed, as a note of its own."""
    return capital(why_failed(error))


def hint(text):
    """A word between the controls of a row."""
    label = QLabel(text)
    label.setObjectName("Label")
    return label


def beside(*items, stretch=False):
    """Controls side by side in one row: a string is a word between them, and a
    (widget, stretch) pair shares the row's width. ``stretch`` leaves the rest of
    the row free."""
    row = QWidget()
    row.setMinimumHeight(CONTROL_HEIGHT)
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(SPACE_S)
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


def may_be_narrow(box):
    """``box``, of numbers, may share a row: it need not have room for the longest
    number that it takes."""
    box.setMinimumWidth(CONTROL_HEIGHT * 3)
    return box


def enable_with_reason(widget, enabled, tip, reason=""):
    """Enable ``widget``, with its tooltip ``tip``, or disable it, with a
    tooltip that says why."""
    widget.setEnabled(enabled)
    widget.setToolTip(tip if enabled else reason)


# --- boxes with a list

def offer(combo, items):
    """Fill ``combo`` with ``items``, each (its words, its data) or, where the
    settings of 1.4 have other words for it, (its words, its data, those)."""
    for words, data, *kept_as in items:
        combo.addItem(words, data)
        if kept_as:
            combo.setItemData(combo.count() - 1, kept_as[0], KEPT_AS)


def kept_text(combo):
    """What settings that are kept have for the item of ``combo`` that is chosen."""
    return combo.currentData(KEPT_AS) or combo.currentText()


def index_of_kept(combo, text):
    """The item of ``combo`` for what settings have: its words, as they are now or
    were, in any case (older files say "Fixed Range"); -1 for none."""
    index = combo.findData(text, KEPT_AS, Qt.MatchFixedString)
    return index if index >= 0 else combo.findText(text, Qt.MatchFixedString)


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


# --- in words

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


def counted(number, what):
    """"1 image", "59 images"."""
    return f"{number:,} {what}{'' if number == 1 else 's'}"


# --- images

def is_image(path):
    """Whether ``path`` is an image the video can show: a FITS file (also
    compressed), a CASA image or a plane of a cube (planes.plane_path)."""
    from ...processing.fits_io import is_fits

    path = cube_of(path)[0]
    return is_casa_image(path) or os.path.isfile(path) and is_fits(path)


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
    frame, unit = tab.converted_to()
    return tab.source_path(), {"solar": "hpc", None: "native"}.get(frame, frame), unit or "native"
