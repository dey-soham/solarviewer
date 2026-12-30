"""
A Helioviewer frame in the viewer: the archive's JPEG 2000 image, which the
window has written as a helioprojective FITS file (``helioviewer_api.fits_for``),
under the radio image or beside it, as a contour layer, or in a tab of its own.

The functions take the window's ``opener`` (the pane or the main window it was
opened from) and find the viewer from it. Each has the ``path`` of the FITS
file, the frame and its instrument's name, says its outcome through ``say`` and
returns what it made, or None. ``why_not`` says beforehand what is in the way.
"""

import logging

import numpy as np
from PyQt5.QtWidgets import QApplication, QWidget

from . import helioviewer_api as hv
from .utils.reasons import because, clause

logger = logging.getLogger(__name__)

NOTE = "Helioviewer display values (8-bit, log-scaled), not DN"
NO_RADIO_IMAGE = "Open a radio image in SolarViewer first"
BRIGHTEST = 97, 99.5  # percentiles: round what is brighter than so much of a picture its contours go at first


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
    pane = pane_of(opener)
    if pane is None or not getattr(pane, "imagename", ""):
        return NO_RADIO_IMAGE
    from .processing.combine_choices import MOST_BESIDE, NO_ROOM  # (loads CASA, which the main window has done)

    page = getattr(pane, "page", None)
    return NO_ROOM if page is not None and len(page.panes) >= MOST_BESIDE else ""


def why_not_under(opener):
    """Why nothing can lie under the radio image, "" when it can."""
    pane = pane_of(opener)
    if pane is None or not getattr(pane, "imagename", ""):
        return NO_RADIO_IMAGE
    if pane.image_kind() != "radio":
        return "The image open in SolarViewer is a picture of the Sun itself"
    return ""


def why_not_contours(opener):
    """Why no contours can be added to the radio image, "" when they can."""
    pane = pane_of(opener)
    if pane is None or not getattr(pane, "imagename", ""):
        return NO_RADIO_IMAGE
    from .processing.contour_layers import MAX_CONTOUR_LAYERS  # (loads CASA, too)

    if len(pane.contour_layers) >= MAX_CONTOUR_LAYERS:
        return f"The image has {MAX_CONTOUR_LAYERS} sets of contours, and there can be no more: remove one first"
    return ""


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


def _not_opened(loaded, path):
    """What is said when the viewer did not show the file (``loaded`` is None
    after a Cancel)."""
    return f"Stopped: {path.name} was not opened" if loaded is None else f"{path.name} could not be opened"


def shows_all(pane) -> bool:
    """Whether the pane shows the whole of its image, not a part of it."""
    axes, (width, height) = pane.image_plot.axes, pane.current_image_data.shape[:2]
    (x1, x2), (y1, y2) = sorted(axes.get_xlim()), sorted(axes.get_ylim())
    return x1 <= 0 and y1 <= 0 and x2 >= width - 1 and y2 >= height - 1


# ---------------------------------------------------------------- the actions


def open_as_new_tab(opener, path, frame, name, say):
    """The frame as a new tab of the viewer; the pane, or None."""
    window = main_window(opener)
    before = window.tab_widget.currentIndex()
    pane = window.add_new_tab(describe(frame, name))
    page = pane.page
    loaded = window.open_path(str(path), tab=pane)
    if not loaded:
        if page in window.tabs:  # no empty tab is left behind
            window.close_tab(window.tabs.index(page))
            window.tab_widget.setCurrentIndex(before)
        say(_not_opened(loaded, path))
        return None
    _tell(pane, source_note(frame, name))
    say(f"{name} of {frame.observed:%H:%M:%S} UTC is in a tab of its own")
    return pane


def open_beside(opener, path, frame, name, say):
    """The frame in a new pane of the radio image's page, both in Solar X and
    Y (a radio image in RA/Dec is turned to it: the frame would else stand
    askew beside it). A radio image that is shown whole goes to the Sun, and
    the frame with it: its field is many Suns wide, and both were specks. The
    pane, or None: then the radio image is as it was, in its own frame and with
    all the room."""
    pane = pane_of(opener)
    page = pane.page
    whole, sky = shows_all(pane), pane._view_kind()[0]
    if pane.show_view(frame="solar", quiet=True) is None:
        say("Stopped: the frame was not opened")
        return None
    before = list(page.panes)
    with page.places_for(1):
        loaded = page.open_in_new_pane(str(path))
    if not loaded:
        if not page.closed:
            pane.show_view(frame=sky, quiet=True)
        say(_not_opened(loaded, path))
        return None
    new = next((p for p in page.panes if p not in before), page.active_pane)
    if whole:
        pane.show_the_sun()
    _tell(new, source_note(frame, name))
    say(f"{name} of {frame.observed:%H:%M:%S} UTC is beside your image")
    return new


def put_under(opener, path, frame, name, say, kind="euv"):
    """The frame under the radio image, as the composite that the card Combine
    makes of the two: ``kind`` is its row there, "euv" or "corona" (that one
    has a picture of the Sun in its middle too). Whether it was made: a frame
    that cannot be drawn (all of it black, say) leaves the pane as it was."""
    from .processing.composite_choices import Choice, Option

    pane = pane_of(opener)
    before, sky = pane.composite, pane._view_kind()[0]
    pane.make_choice(Choice(kind, "", describe(frame, name), options=(Option(name, path=str(path)),), chosen=(0,)))
    if pane.composite is None or pane.composite is before:
        return False  # (cancelled, or the viewer said why)
    why = pane.why_not_drawn(str(path))
    if why:
        pane.set_composite(before)
        pane.show_view(frame=sky, quiet=True)
        words = f"{name} could not be put under your image: {why}"
        pane.show_status_message(words)
        say(words)
        return False
    say(f"{name} of {frame.observed:%H:%M:%S} UTC lies under your image")
    return True


def _outlines(data):
    """The levels that go round the brightest of a picture of the Sun, as parts
    of its peak: those a radio image has at first (10 to 90 %) cover the whole
    disk with lines."""
    values = data[np.isfinite(data)]
    peak = values.max() if values.size else 0
    levels = {round(float(level / peak), 2) for level in np.percentile(values, BRIGHTEST)} if peak > 0 else set()
    return sorted(level for level in levels if 0 < level < 1)


def add_contour_layer(opener, path, frame, name, say):
    """Outlines of the brightest of the frame on the radio image, as a new
    external contour layer that is loaded and switched on; the layer, or None."""
    from .processing.contour_layers import new_contour_layer

    pane = pane_of(opener)
    layer = new_contour_layer(
        len(pane.contour_layers), source="external", external_image=str(path), label=describe(frame, name), enabled=True
    )
    switch = getattr(pane, "show_contours_checkbox", None)
    pane.contour_layers.append(layer)
    pane.load_contour_data(layer)
    if layer.get("contour_data") is None:
        pane.contour_layers.remove(layer)
        why = layer.get("why_not")
        say(because(f"The contours of {path.name} could not be read", clause(why)) if why else f"Stopped: {path.name} was not read")
        return None
    layer["pos_levels"] = _outlines(np.asarray(layer["contour_data"])) or layer["pos_levels"]
    if switch is not None and not switch.isChecked():
        switch.setChecked(True)  # (draws the layers it has, this one loaded)
    elif hasattr(pane, "on_checkbox_changed"):
        pane.on_checkbox_changed()
    say(f"{name} of {frame.observed:%H:%M:%S} UTC lies on your image as contours")
    return layer


_IN_THE_WAY = {
    open_as_new_tab: why_not_tab, open_beside: why_not_beside, put_under: why_not_under, add_contour_layer: why_not_contours,
}


def why_not(action, opener) -> str:
    """Why the viewer has no place for a frame as ``action`` would put it, ""
    when it has."""
    return _IN_THE_WAY[action](opener)


def into_viewer(action, opener, path, frame, name, **more):
    """Do ``action``, one of the above, with the FITS file: the main window
    comes forward then, and says it. If it was not done, what is to be said in
    the window it was asked for in: a list of what its ``say`` takes."""
    from .ui.geometry import bring_forward
    from .ui.messages import toast

    in_the_way, said = why_not(action, opener), []  # (things have changed while the file came, perhaps)
    if in_the_way:
        return [(in_the_way,)]
    pane = pane_of(opener)
    if pane is not None:
        pane.page.player.stop()  # (it is for the image on the screen)
    done = action(opener, path, frame, name, lambda *words: said.append(words), **more)
    viewer = main_window(opener) if done else None
    if viewer is None:
        return said
    bring_forward(viewer, stays=True)
    toast(viewer, *(words[0] for words in said[-1:]))
    return []


def ask_where(parent, frame, name):
    """Where the frame's FITS file is to be saved, "" for nowhere."""
    from .ui.saving import ask_save_path

    default_name = f"{hv.safe_name(name)}_{frame.observed:%Y%m%d_%H%M%S}.fits"
    return ask_save_path(parent, "Save FITS", default_name, "FITS image (*.fits)", ".fits", ".fit", ".fts")[0]
