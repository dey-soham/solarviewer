"""
What a session keeps of a pane (``core/session.py``): how its image is read and
shown, its overlays, contours, plot style, zoom, regions, annotations, the line
of its time-distance map and file filter. And ``open_as_kept``, which shows an
image with all of that.

An entry goes on the pane while it is empty, quietly (no handler of a control
runs): the image is then read once and drawn once, with its last settings. What
a feature of its own module arranges it adds there, with ``pane_entry``.
"""

import copy
import logging
import math
import os

from matplotlib.colors import is_color_like
from PyQt5 import sip

from ..coordinates.sun_globe import SPACINGS
from ..dialogs.form import LINE_STYLES
from ..processing.contour_layers import contour_layer_settings, default_contour_options, new_contour_layer
from ..processing.differences import WORDS, Difference
from ..processing.plasma import HARMONICS, MODELS
from ..processing.plot_style import (
    DEFAULT_BEAM_STYLE,
    DEFAULT_GRID_STYLE,
    DEFAULT_PLOT_SETTINGS,
    DEFAULT_SCALE_BAR_STYLE,
    DEFAULT_SOLAR_DISK_STYLE,
    DEFAULT_SUN_GRID_STYLE,
    default_style,
)
from ..processing.ranges import RULES
from ..processing.sky_view import KeptView
from ..processing.sun_artists import ARC, MEGAMETRES, RADII
from ..tools.annotation_model import LISTS
from ..tools.converted_view import CONVERTING, Kept
from ..tools.roi_stats import Region
from ..ui.controls import show_state
from ..ui.looks import DIFFERENCE_COLORMAPS
from ..utils.reasons import GONE
from ..utils.words import told_path
from .compare import draw_overlay, overlay_box, overlay_is_drawn, overlay_style
from .difference import DIFFERENCE, RATIO, Look
from .file_navigation import ServerImage
from .display_page import LARGEST
from .presets import AUTO_RANGES
from .session import pane_entry, restore_pane, unknown_entries

logger = logging.getLogger(__name__)


def open_as_kept(pane, state, path, files, image=None):
    """Show the file ``path`` (the copy of ``image``, a ServerImage, if it is
    one of a server's) in the empty ``pane`` as ``state``, its entry in a
    session, has it. Returns what on_visualization_changed does."""
    restore_pane(pane, state, files)
    kept = state.get("image")
    kept = kept if isinstance(kept, dict) else {}
    # (a view that only a later version knows is left: the file's own is shown)
    frame, unit = (kept.get(name) if str(kept.get(name)) in CONVERTING else None for name in ("frame", "unit"))
    if image is None:  # (the images of a server have no timeline)
        pane.timeline.look_beside(path)
    try:
        if frame or unit:
            loaded = pane.open_converted(path, frame, unit, image)
        else:
            loaded = pane._open_from(path, image)
    finally:
        pane._converting = pane._step_view = pane._marks_carried = pane._plane_asked = None
    if not loaded:
        pane.timeline.look_beside(None)
        pane._show_no_image()
        return loaded
    pane.session_unknown = pane.source_path(), unknown_entries(state)
    restore_pane(pane, state, files, shown=True)
    return True


def wait_for_server(pane, state, files):
    """The empty ``pane`` shows the image of ``state``, one of a server's,
    once SolarViewer is connected to that (``open_waiting``). What else it
    names, of this computer, ``files`` finds."""
    pane.session_waiting, pane.session_files = state, files
    pane.dir_entry.setText(place_of(state))
    pane.page.pane_renamed(pane, os.path.basename(state["file"]["path"]))
    pane.empty_canvas.refresh()


def place_of(state):
    """Where the image of ``state`` is on its server: "me@server:/data/a.fits"."""
    return f"{state['file']['server']}:{state['file']['path']}"


def open_waiting(pane, connection):
    """Fetch the image ``pane`` waits for over ``connection``, and show it as
    it was. Returns as on_visualization_changed does."""
    state, files = pane.session_waiting, pane.session_files
    path = state["file"]["path"]
    copy = pane._load_remote_file(path, connection)
    if not copy:
        return copy
    image = ServerImage.of(connection, path, copy)
    for other in _others_on(image.server, state):
        if pane._load_remote_file(other, connection) is None:
            return None
    pane.prepare_unseen()
    loaded = open_as_kept(pane, state, copy, files, image)
    if loaded:
        pane._remote_file_list = []
        pane._populate_remote_file_list(lambda: _with_its_difference(pane))
    else:
        wait_for_server(pane, state, files)
    return loaded


def _others_on(server, state):
    """The other images of the ``server`` that the one of ``state`` is shown
    with: those its contours are of, and what it is less."""
    contours, difference = (state.get(name) or {} for name in ("contours", "difference"))
    named = [layer.get("external_image") for layer in contours.get("layers", [])] + [difference.get("base")]
    return [image["path"] for image in named if isinstance(image, dict) and image.get("server") == server]


def _with_its_difference(pane):
    """What an image of a server is less is known once its folder is listed."""
    if not sip.isdeleted(pane) and pane.difference is not None and pane.compared is None:
        pane.set_difference(pane.difference)


# ----------------------------------------------- the image, and how it is read
def _save_image(pane, _files):
    frame, unit = pane.converted_to()
    return {
        "frame": frame,  # converted to it ("solar", "radec"), or null: the file's own
        "unit": unit,  # likewise ("k", "jy")
        "stokes": pane.range_key()[0],
        "threshold": pane._loaded_threshold,
        "within": pane.sun_limit(),
        "rms_box": pane.current_rms_box,
        "fast_load": pane.downsample_toggle.isChecked(),
    }


def _restore_image(pane, saved, _files):
    pane.downsample_toggle.setChecked(bool(saved["fast_load"]))
    combo, stokes = pane.stokes_combo, str(saved["stokes"])
    if combo.findText(stokes) < 0:
        pane.stokes_picker.offer_correlations([stokes])
    combo.blockSignals(True)
    combo.setCurrentText(stokes)
    combo.blockSignals(False)
    pane._loaded_threshold = float(saved["threshold"])
    pane.threshold_entry.setText(f"{pane._loaded_threshold:g}")
    pane._sun_limit = float(saved["within"])
    pane.sun_limit_entry.setText(f"{pane._sun_limit:g}")
    pane.current_rms_box = [int(edge) for edge in saved["rms_box"]]


pane_entry("image", _save_image, _restore_image)


# --------------------------------------------------- the other images of a pane
def _name_image(pane, path, files):
    """The image ``path`` as the session has it: the copy of a server's by
    where that is."""
    cache = pane.window().remote_cache
    source = cache.remote_source(path) if cache is not None else None
    return {"server": source[0], "path": source[1]} if source else files.name(path)


def _find_image(pane, named, files):
    """Where that image, or the copy of it, is now; its old path if it is
    nowhere."""
    if "server" not in named:
        return files.find(named)
    cache = pane.window().remote_cache
    copy = cache.copy_of(named["server"], named["path"]) if cache is not None else None
    return copy or named["path"]


def _why_missing(named):
    """What a note says of such an image that is nowhere here."""
    return f"it is on {named['server']}, and was not fetched" if "server" in named else GONE


# ---------------------------------------------- the difference to another image
def _save_difference(pane, files):
    asked = pane.difference
    if asked is None:
        return None
    return {
        "kind": asked.kind,
        "steps": asked.steps,
        "seconds": asked.seconds,
        "base": _name_image(pane, asked.base, files) if asked.base else None,  # (null: the first of the images)
        "base_plane": asked.plane,
        "shown": pane._look_kind is not None,  # (not of an image that has none before it, say)
        # How the image itself was shown, or differences where it is shown now
        "looks": {
            kind or "image": _look_to_save(pane, look, files)
            for kind, look in pane._looks.items() if kind != pane._look_kind
        },
    }


def _look_to_save(pane, look, files):
    return {
        **look._asdict(),
        "image": look.image and [_name_image(pane, look.image[0], files), look.image[1]],
        "opened": None,  # (1.4 asks for it, and has no difference without)
    }


def _rule(name):
    """The rule a range was found by, None if there is none of that ``name``:
    1.4 had two more for pictures in the EUV (zero_max, zero_p99.5)."""
    return name if name in RULES else None


def _kept_look(pane, saved, files):
    image, display = saved["image"], saved["display"]
    if display:
        of, low, high = display
        display = tuple(of), float(low), float(high)
    stretch, colormap, gamma = saved["controls"]
    return Look(
        image and (_find_image(pane, image[0], files), int(image[1])),
        (stretch, colormap, float(gamma)),
        tuple(saved["filters"]),
        _rule(saved["rule"]),
        display,
        bool(saved.get("by_hand")),
        _rule(saved.get("chosen")),
    )


def _restore_difference(pane, saved, files):
    kind, base = saved["kind"], _find_image(pane, saved["base"], files) if saved["base"] else ""
    if kind not in WORDS:
        raise ValueError(f"No difference is called {kind!r}")
    if base and not files.is_there(base):
        why = _why_missing(saved["base"])
        files.notes.append(f"An image is shown in place of its difference: it was compared with {told_path(base)}, but {why}.")
        kind = None
    pane._looks = {
        None if of == "image" else of: _kept_look(pane, look, files) for of, look in saved["looks"].items()
    }
    if kind is not None:
        pane.difference = Difference(
            kind, int(saved["steps"]), float(saved["seconds"]), base, int(saved["base_plane"])
        )
        if kind == "running":
            pane.running_over = pane.difference
    if saved["shown"]:
        # (its look comes with the display; without a base the pane goes over
        # to that of the image once that is read)
        pane._look_kind = RATIO if saved["kind"] == "ratio" else DIFFERENCE
        pane.cmap_combo.offer(DIFFERENCE_COLORMAPS)


def _note_base(pane, _saved, _files):
    """The base stays that of the images stepped through, which are listed
    after this."""
    asked, server = pane.difference, pane._is_remote_mode
    if asked is not None and asked.base:
        folder = pane._remote_base_dir if server else os.path.dirname(os.path.abspath(pane.source_path()))
        pane.base, pane._base_folder = (asked.base, asked.plane), (server, folder)


pane_entry("difference", _save_difference, _restore_difference, _note_base)


# ------------------------------------------------------------------ the display
def _save_display(pane, _files):
    # (an image that passes before the pane's own is in a display of its own;
    # with none, it opens in the range it has by itself)
    shown = pane._shown_display() if pane.passing is None else pane.passing.display
    (product, unit), low, high = shown or (pane.range_key(), None, None)
    return {
        "range": [low, high],
        "of": [product, unit],
        "range_rule": pane.range_rule,
        # (the range the user set, if it is that: opened side by side, images may be in others)
        "by_hand": [low, high] if pane.range_by_hand else None,
        "stretch": pane.stretch_combo.currentText(),
        "gamma": pane._current_gamma(),
        "colormap": pane.cmap_combo.currentText(),
        "radial_filter": pane.radial_filter,
        "less_background": pane.background_subtracted,
        "keep_for_next": pane.range_locked,
        "rule_for_next": pane.range_chosen,
        "by_preset": bool(getattr(pane, "_was_preset_image", False)),
        "opened": None,  # (1.4 asks for it, and says without that this could not be read)
    }


def _restore_display(pane, saved, _files):
    low, high = saved["range"]
    if low is not None and high is not None and max(abs(float(low)), abs(float(high))) <= LARGEST:
        # The image is drawn in this range if it still is of what that is
        # (its Stokes product and unit)
        pane._converting = Kept((tuple(saved["of"]), float(low), float(high)), True)
        pane.show_range(low, high)
    # (1.4 kept the range of one image for the next, however that was found: one range by a rule is of them all now)
    given = bool(saved["keep_for_next"]) and "rule_for_next" not in saved
    rule = None if given else saved["range_rule"]
    # (found by a rule there is no more, it is the usual one of such an image, and stays)
    found = _rule(rule) or (rule and (low, high))
    pane.show_range_preset(found, by_hand=saved.get("by_hand") == saved["range"])
    pane._set_look(saved["stretch"], saved["colormap"], float(saved["gamma"]))
    pane.set_radial_filter(saved["radial_filter"], redraw=False)
    # (set_background_subtraction asks for the image's header, not read yet)
    pane._subtract_background = bool(saved["less_background"])
    show_state(pane.background_checkbox, saved["less_background"])
    show_state(pane.keep_range_switch, saved["keep_for_next"])
    pane._was_preset_image = bool(saved["by_preset"])


def _hold_rule(pane, saved, _files):
    """The rule chosen for the range is that of the images stepped to from here, too."""
    rule = saved.get("rule_for_next")
    pane.range_chosen = rule if rule in AUTO_RANGES else None


pane_entry("display", _save_display, _restore_display, _hold_rule)


# ------------------------------------------------------------------- the overlays
USUAL_STYLES = {
    "beam": DEFAULT_BEAM_STYLE,
    "grid": DEFAULT_GRID_STYLE,
    "solar_disk": DEFAULT_SOLAR_DISK_STYLE,
    "sun_grid": DEFAULT_SUN_GRID_STYLE,
    "scale_bar": DEFAULT_SCALE_BAR_STYLE,
}
# What there is to choose from in these, beside colours, numbers and switches
CHOICES = {
    "linestyle": [style for _name, style in LINE_STYLES],
    "density_model": MODELS,
    "frame": ("stonyhurst", "carrington"),
    "spacing": ("auto", *SPACINGS),
    "unit": ("auto", ARC, RADII, MEGAMETRES),
    "corner": ("lower right", "lower left", "upper right", "upper left"),
}
LIMITS = {"alpha": (0, 1), "density_times": (0.001, 1000)}  # (other numbers are from 0 on)


def _save_overlays(pane, _files):
    saved = {
        name: {"on": overlay_is_drawn(pane, name), **overlay_style(pane, name)}
        for name in USUAL_STYLES
    }
    if not pane.edge_on_composites:
        saved["solar_disk"]["edge_on_composites"] = False
    if not pane.solar_disk_auto_compute and pane.solar_disk_center is not None:
        saved["solar_disk"].update(centre=pane.solar_disk_center, diameter=pane.solar_disk_diameter_arcmin)
    return saved


def _can_be_drawn(key, value, usual):
    """Whether an overlay's style can have this ``value`` for its ``key``:
    a session of a later version may have others than there are here."""
    try:
        if key in CHOICES:
            return value in CHOICES[key]
        if key == "plasma_levels":
            return set(value) <= {number for number, *_names in HARMONICS}
        if isinstance(usual, str):
            return value == usual or is_color_like(value)
        least, most = LIMITS.get(key, (0, math.inf))
        return math.isfinite(value) and least <= value <= most
    except TypeError:
        return False


def _restore_overlays(pane, saved, files):
    for name, usual in USUAL_STYLES.items():
        kept = saved.get(name, {})
        draw_overlay(pane, name, kept.get("on"))
        style = {key: kept.get(key, value) for key, value in usual.items()}
        odd = {key: value for key, value in style.items() if not _can_be_drawn(key, value, usual[key])}
        if odd:
            # (Matplotlib would fail over it with every drawing of the image)
            overlay = overlay_box(pane, name).text()
            logger.warning(f"The settings of “{overlay}” in a session have {odd}, which cannot be drawn")
            note = f"The “{overlay}” has its usual settings: those in the session could not be read."
            if note not in files.notes:  # (nor of another image)
                files.notes.append(note)
            style = default_style(usual)
        overlay_style(pane, name).update(style)
    disk = saved.get("solar_disk", {})
    pane.set_edge_on_composites(bool(disk.get("edge_on_composites", True)))
    if disk.get("centre"):
        pane.solar_disk_auto_compute = False
        pane.solar_disk_center = tuple(disk["centre"])
        pane.solar_disk_diameter_arcmin = float(disk["diameter"])
    pane.refresh_overlay_rows()


pane_entry("overlays", _save_overlays, _restore_overlays)


def _save_contours(pane, files):
    layers = []
    for layer in pane.contour_layers:
        settings = contour_layer_settings(layer)
        del settings["id"]
        if settings["external_image"]:
            settings["external_image"] = _name_image(pane, settings["external_image"], files)
        layers.append(settings)
    on = pane.show_contours_checkbox.isChecked()
    usual = contour_layer_settings(new_contour_layer())
    del usual["id"]
    if not on and layers == [usual] and pane.contour_options == default_contour_options():
        return None
    return {"on": on, "layers": layers, "options": pane.contour_options}


def _restore_contours(pane, saved, files):
    layers = []
    for index, kept in enumerate(saved["layers"]):
        settings = {**kept, "rms_box": tuple(kept["rms_box"])}
        named = settings["external_image"]
        if named:
            image = settings["external_image"] = _find_image(pane, named, files)
            if not files.is_there(image):
                files.notes.append(f"The contours of {told_path(image)} are not drawn: {_why_missing(named)}.")
        layers.append(new_contour_layer(index, **settings))
    pane.contour_layers = layers
    pane.contour_options.update(saved["options"])
    show_state(pane.show_contours_checkbox, saved["on"])
    pane.refresh_overlay_rows()


pane_entry("contours", _save_contours, _restore_contours)


# ----------------------------------------------------------------- the plot style
def _save_plot_style(pane, _files):
    style = pane.plot_style()
    return style if style != DEFAULT_PLOT_SETTINGS else None


def _restore_plot_style(pane, saved, _files):
    style = default_style(DEFAULT_PLOT_SETTINGS)
    for key, usual in style.items():
        value = saved.get(key, usual)
        # (Matplotlib cannot get rid of axes that have such a value)
        if not isinstance(usual, str):
            float(value)
        elif key.endswith("_color") and value != "auto" and not is_color_like(value):
            raise ValueError(f"{key} is {value!r}")
        style[key] = value
    pane.plot_settings = style
    pane._labels_were_of = {}


def _name_what_the_labels_are_of(pane, _saved, _files):
    pane._labels_were_of = pane._labels_are_of()


pane_entry("plot_style", _save_plot_style, _restore_plot_style, _name_what_the_labels_are_of)


# ------------------------------------------------- the view, and what is marked
def _save_zoom(pane, _files):
    view = pane._view_shown()
    # The limits are in pixels, of an image of that size in that sky frame
    return {"x": view.xlim, "y": view.ylim, "pixels": view.shape, "frame": view.kind}


def _restore_zoom(pane, saved, _files):
    pane._step_view = KeptView(
        tuple(saved["pixels"]), tuple(saved["x"]), tuple(saved["y"]), False, saved["frame"], None, {}
    )


pane_entry("zoom", _save_zoom, _restore_zoom)


def _save_regions(pane, _files):
    return [
        {
            "shape": region.shape,
            "corners": region.corners,
            "angle": region.angle,
            "name": region.name,
            # (of one that came from another image: where it really is)
            "carried": region.carried,
            # (of one the image has no place for: where it was before)
            "away": region.away,
            # (the same region in two linked panes has the same one)
            "key": region.key,
            "selected": region is pane.selected_region,
            # (the source fitted in it: with what, not what was found)
            "fit": pane.fits.asked(region),
        }
        for region in pane.regions
    ] or None


def _restore_regions(pane, saved, _files):
    pane.regions = [
        Region(
            kept["shape"], kept["corners"], int(kept["key"]), float(kept["angle"]),
            str(kept.get("name") or f"Region {n}"), tuple(tuple(map(float, box)) for box in kept.get("carried") or ()),
        )
        for n, kept in enumerate(saved, 1)  # (the first sessions had no names)
    ]
    for region, kept in zip(pane.regions, saved):
        region.away = kept.get("away")
        if isinstance(kept.get("fit"), dict):
            pane.fits.ask_again(region, kept["fit"])
    pane.selected_region = next((r for r, kept in zip(pane.regions, saved) if kept["selected"]), None)
    pane._measured_data = None  # (measured once the image is drawn)


pane_entry("regions", _save_regions, _restore_regions)


def without_fits(state):
    """``state``, the entry of a pane, for another image: the sources that were
    fitted stay with the pane that has them."""
    regions = [{**region, "fit": None} for region in state.get("regions") or ()]
    return {**state, "regions": regions} if regions else state


def _save_annotations(pane, _files):
    saved = {kind: copy.deepcopy(items) for kind, items in pane.annotation_lists().items() if items}
    return saved or None


def _restore_annotations(pane, saved, _files):
    for kind, name in LISTS.items():
        setattr(pane, name, list(saved.get(kind, [])))


pane_entry("annotations", _save_annotations, _restore_annotations)


def _save_distance_line(pane, files):
    """The line of a time-distance map, and the speeds measured along it."""
    line = pane.distance_line
    if line is None:
        return None
    speeds = [
        # (of the images in a folder, or of the planes of a cube)
        {**speed._asdict(), "images": {**files.name(speed.images[0]), "plane": speed.images[1]}} for speed in line.speeds
    ]
    return {"points": line.points, "width": line.width, "speeds": speeds, "away": line.away}


def _restore_distance_line(pane, saved, files):
    from ..analysis.speeds import Speed
    from ..tools.distance_line import DistanceLine

    line = DistanceLine([(float(x), float(y)) for x, y in saved["points"]], max(int(saved["width"]), 1))
    if len(line.points) < 2:
        raise ValueError("a line has two points at least")
    for kept in saved["speeds"]:
        start, end, steps = (tuple(map(float, kept[name])) for name in ("start", "end", "steps"))
        images = files.find(kept["images"]), kept["images"]["plane"]
        line.speeds.append(Speed(kept["frequency"], start, end, steps, images))
    line.away = saved.get("away")
    pane.distance_line = line


pane_entry("distance_line", _save_distance_line, _restore_distance_line)


# --------------------------------------------------------------------- the rest
def _restore_file_filter(pane, saved, _files):
    pane._file_filter_pattern = str(saved)


pane_entry("file_filter", lambda pane, _files: pane._file_filter_pattern, _restore_file_filter)
pane_entry(
    "timeline", lambda pane, _files: pane.timeline.state(), lambda pane, saved, _files: pane.timeline.restore(saved)
)
# Whether it follows the other panes of its page: from when all are there
# (core/session_window.py), so that they do not follow each other as they open
pane_entry("linked", lambda pane, _files: pane.linked)
