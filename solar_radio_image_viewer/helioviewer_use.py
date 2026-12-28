"""
A Helioviewer frame in the viewer: the archive's JPEG 2000 image, written
as a helioprojective FITS file (``helioviewer_api.fits_for``), opened as a
new tab, beside the radio image, as a contour layer, or saved.

The functions take the browser's ``opener`` (the pane or the main window it
was opened from) and find the viewer from it; each fetches the FITS behind
the existing work dialog (the ``whole`` image, or a smaller one), says its
outcome through ``say`` and returns what it made, or None.
"""

import logging
import os
import shutil
from pathlib import Path

from PyQt5.QtWidgets import QApplication, QWidget

from . import helioviewer_api as hv
from .ui.errors import show_error
from .video.ui.progress import run_with_dialog

logger = logging.getLogger(__name__)

NOTE = "Helioviewer display values (8-bit, log-scaled), not DN"
NO_RADIO_IMAGE = "Open a radio image in SolarViewer first"


def describe(frame, name):
    """``AIA 171 2024-05-14 16:49:57 UTC``: the frame as its tab or layer is named."""
    return f"{name} {frame.observed:%Y-%m-%d %H:%M:%S} UTC"


def source_note(frame, name):
    """What the opened pane is told of its image."""
    return f"{describe(frame, name)} · {NOTE} · Helioviewer.org"


# ---------------------------------------------------------------- finding the viewer


def main_window(widget):
    """The SolarViewer main window ``widget`` belongs to (the one with
    ``open_path`` and ``add_new_tab``), or None."""
    seen = widget
    while seen is not None:
        if hasattr(seen, "open_path") and hasattr(seen, "add_new_tab") and hasattr(seen, "tab_widget"):
            return seen
        seen = seen.parent() if isinstance(seen, QWidget) else None
    for top in QApplication.topLevelWidgets():
        if hasattr(top, "open_path") and hasattr(top, "add_new_tab") and hasattr(top, "tab_widget") and top.isVisible():
            return top
    return None


def pane_of(widget):
    """The image pane ``widget`` is or belongs to, else the main window's
    current one; None without a viewer."""
    seen = widget
    while seen is not None:
        if hasattr(seen, "open_image_path") and hasattr(seen, "contour_layers"):
            return seen
        seen = seen.parent() if isinstance(seen, QWidget) else None
    window = main_window(widget)
    if window is None:
        return None
    pane = window.tab_widget.currentWidget()
    return pane if hasattr(pane, "open_image_path") else None


def why_not_tab(opener):
    """Why there is no tab to open an image in, "" when there is."""
    return "" if main_window(opener) is not None else "SolarViewer's main window is not open"


def why_not_beside(opener):
    """Why nothing can be opened beside the radio image, "" when it can."""
    from .core.compare import MAX_PANES

    pane = pane_of(opener)
    if pane is None or not getattr(pane, "imagename", ""):
        return NO_RADIO_IMAGE
    page = getattr(pane, "page", None)
    if page is not None and len(page.panes) >= MAX_PANES:
        return f"The tab already shows {MAX_PANES} images, the most it can"
    return ""


def why_not_under(opener):
    """Why nothing can lie under the radio image, "" when it can."""
    pane = pane_of(opener)
    if pane is None or not getattr(pane, "imagename", ""):
        return NO_RADIO_IMAGE
    if pane.image_kind() != "radio":
        return "The image open in SolarViewer is a picture of the Sun itself"
    return ""


def why_not_contours(opener):
    """Why no contour layer can be added to the radio image, "" when one can."""
    from .processing.contour_layers import MAX_CONTOUR_LAYERS

    pane = pane_of(opener)
    if pane is None or not getattr(pane, "imagename", ""):
        return NO_RADIO_IMAGE
    if len(pane.contour_layers) >= MAX_CONTOUR_LAYERS:
        return f"The image already has {MAX_CONTOUR_LAYERS} contour layers, the most it can"
    return ""


# ---------------------------------------------------------------- the FITS file


def _widget(*candidates):
    """The first of ``candidates`` a dialog can have as its parent, else None."""
    return next((c for c in candidates if isinstance(c, QWidget)), None)


class _Cancelled(Exception):
    """The user pressed Cancel between two requests."""


def fits_file(opener, frame, name, whole=False, say=None, dialog_parent=None):
    """The FITS of ``frame``'s archive image, fetched and written behind a
    work dialog; its path, or None if that was cancelled or failed (said)."""
    what = f"{name} {frame.observed:%H:%M:%S} UTC"
    dialog_parent = _widget(dialog_parent, opener)
    trouble = []

    def work(progress, cancelled):
        def check():
            if cancelled():
                raise _Cancelled()

        try:
            return str(hv.fits_for(frame, name, whole, check=check))
        except Exception as e:
            trouble.append(e)
            raise

    outcome = run_with_dialog(
        dialog_parent, "Preparing the FITS file",
        f"Fetching the whole archive image of {what}…" if whole else f"Fetching the archive image of {what}…", work,
        wait=False,
    )
    if outcome.cancelled:
        if say:
            say("Cancelled")
        return None
    if trouble:
        logger.warning("No FITS for %s (id %s): %r", what, frame.image_id, trouble[0])
        show_error(dialog_parent, f"Could not get the archive image of {what}", hv.explained(trouble[0]), outcome.error)
        return None
    return Path(outcome.result)


def _tell(pane, text):
    """Tell the pane's window what it shows: the status line, and the pane's
    note for anything that reads it."""
    try:
        pane.source_note = text
    except Exception:
        pass
    if hasattr(pane, "show_status_message"):
        try:
            pane.show_status_message(text)
        except Exception as e:
            logger.debug("No status message: %s", e)


def _come_forward(pane, text):
    """The viewer's window in front with the ``pane`` that has the picture now,
    which says so."""
    from .noaa_events.widgets import bring_up
    from .ui.messages import toast

    window = pane.window()
    bring_up(window)
    toast(pane, text)


def _not_opened(loaded, path):
    """What is said when the viewer did not show the file (``loaded`` is None
    after a Cancel)."""
    return "Cancelled" if loaded is None else f"The viewer could not open {path.name}"


# ---------------------------------------------------------------- the actions


def open_as_new_tab(opener, frame, name, whole=False, say=None, dialog_parent=None):
    """The frame as a new tab of the viewer; the pane, or None."""
    why_not = why_not_tab(opener)
    if why_not:
        if say:
            say(why_not)
        return None
    path = fits_file(opener, frame, name, whole, say, dialog_parent)
    if path is None:
        return None
    window = main_window(opener)
    before = window.tab_widget.currentIndex()
    pane = window.add_new_tab(describe(frame, name))
    page = pane.page
    loaded = window.open_path(str(path), tab=pane)
    if not loaded:
        if page in window.tabs:  # no empty tab is left behind
            window.close_tab(window.tabs.index(page))
            window.tab_widget.setCurrentIndex(before)
        if say:
            say(_not_opened(loaded, path))
        return None
    _tell(pane, source_note(frame, name))
    _come_forward(pane, f"{describe(frame, name)} is open in a tab of its own")
    return pane


def open_beside(opener, frame, name, whole=False, say=None, dialog_parent=None):
    """The frame in a new pane of the radio image's page, both in Solar X and
    Y (a radio image in RA/Dec is turned to it: the frame would else stand
    askew beside it, and small in its wide field); the pane, or None."""
    why_not = why_not_beside(opener)
    if why_not:
        if say:
            say(why_not)
        return None
    pane = pane_of(opener)
    page = pane.page
    path = fits_file(opener, frame, name, whole, say, dialog_parent)
    if path is None:
        return None
    if pane.show_view(frame="solar", quiet=True) is None:
        if say:
            say("Cancelled")
        return None
    before = list(page.panes)
    loaded = page.open_in_new_pane(str(path))
    if not loaded:
        if say:
            say(_not_opened(loaded, path))
        return None
    new = next((p for p in page.panes if p not in before), page.active_pane)
    _tell(new, source_note(frame, name))
    _come_forward(pane, f"{describe(frame, name)} is beside your image")
    return new


def put_under(opener, frame, name, whole=False, say=None, dialog_parent=None, kind="euv"):
    """The frame under the radio image, as the composite that the card Combine
    makes of the two: ``kind`` is its row there, "euv" or "corona" (that one
    has a picture of the Sun in its middle too). Whether it was made."""
    from .processing.composite_choices import Choice, Option

    why_not = why_not_under(opener)
    if why_not:
        if say:
            say(why_not)
        return False
    pane = pane_of(opener)
    path = fits_file(opener, frame, name, whole, say, dialog_parent)
    if path is None:
        return False
    pane.make_choice(Choice(kind, "", describe(frame, name), options=(Option(name, path=str(path)),), chosen=(0,)))
    if pane.composite is None:
        return False  # (cancelled, or said why)
    _come_forward(pane, f"{describe(frame, name)} is under your image")
    return True


def add_contour_layer(opener, frame, name, whole=False, say=None, dialog_parent=None):
    """The frame's contours on the radio image, as a new external contour
    layer that is loaded and switched on; the layer, or None."""
    from .processing.contour_layers import new_contour_layer

    why_not = why_not_contours(opener)
    if why_not:
        if say:
            say(why_not)
        return None
    pane = pane_of(opener)
    path = fits_file(opener, frame, name, whole, say, dialog_parent)
    if path is None:
        return None
    layer = new_contour_layer(
        len(pane.contour_layers), source="external", external_image=str(path), label=describe(frame, name), enabled=True
    )
    switch = getattr(pane, "show_contours_checkbox", None)
    pane.contour_layers.append(layer)
    pane.load_contour_data(layer)
    if layer.get("contour_data") is None:
        pane.contour_layers.remove(layer)
        if say:
            why = layer.get("why_not")
            say(f"Could not read contours from {path.name}: {why}" if why else "Cancelled")
        return None
    if switch is not None and not switch.isChecked():
        switch.setChecked(True)  # (draws the layers it has, this one loaded)
    elif hasattr(pane, "on_checkbox_changed"):
        pane.on_checkbox_changed()
    _come_forward(pane, f"The contours of {describe(frame, name)} are on your image")
    return layer


def save_fits(opener, frame, name, whole=False, say=None, dialog_parent=None):
    """The frame's FITS copied where the user says; the path, or None."""
    from .ui.saving import show_in_folder
    from .ui.saving import ask_save_path
    from .utils.whole_files import whole_file

    dialog_parent = _widget(dialog_parent, opener)
    default_name = f"{hv.safe_name(name)}_{frame.observed:%Y%m%d_%H%M%S}.fits"
    file_path, _ = ask_save_path(dialog_parent, "Save FITS", default_name, "FITS image (*.fits)", ".fits", ".fit", ".fts")
    if not file_path:
        return None
    path = fits_file(opener, frame, name, whole, say, dialog_parent)
    if path is None:
        return None
    try:
        with whole_file(file_path) as unfinished:
            shutil.copyfile(path, unfinished)
    except OSError as e:
        show_error(dialog_parent, "Could not save the FITS file", f"The file could not be written:\n{file_path}", e)
        return None
    if say:
        say(f"Saved {os.path.basename(file_path)}", ("Show in folder", lambda: show_in_folder(file_path)))
    return Path(file_path)
