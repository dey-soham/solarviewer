"""
What a session keeps of a pane (``core/session.py``): how its image is read and
shown, itself or less another one, its overlays, contours, plot style, zoom,
regions, annotations and file filter. And ``open_as_kept``, which shows an
image with all of that.

An entry goes on the pane while it is empty, quietly (no handler of a control
runs): the image is then read once and drawn once, with its last settings. What
a feature of its own module arranges it adds there, with ``pane_entry``.
"""

import copy
import os
from dataclasses import asdict, fields

from matplotlib.colors import is_color_like

from ..processing.contour_layers import contour_layer_settings, default_contour_options, new_contour_layer
from ..processing.differences import WORDS, Difference
from ..processing.plot_style import DEFAULT_PLOT_SETTINGS, default_style
from ..processing.sky_view import KeptView
from ..tools.annotation_model import LISTS
from ..tools.converted_view import CONVERTING, Kept
from ..tools.roi_stats import Region
from ..ui.looks import DIFFERENCE_COLORMAPS
from .compare import SHARED_OVERLAYS, overlay_box, overlay_style
from .difference import DIFFERENCE, RATIO, DifferenceMixin, Look
from .file_navigation import ServerImage
from .panels import LARGEST
from .presets import Preset
from .session import pane_entry, restore_pane, unknown_entries


def open_as_kept(pane, state, path, files, image=None):
    """Show the file ``path`` (the copy of ``image``, a ServerImage, if it is
    one of a server's) in the empty ``pane`` as ``state``, its entry in a
    session, has it. Returns what on_visualization_changed does."""
    restore_pane(pane, state, files)
    kept = state.get("image") or {}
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
        pane._show_no_image()
        return loaded
    pane.session_unknown = pane.source_path(), unknown_entries(state)
    restore_pane(pane, state, files, shown=True)
    return True


def wait_for_server(pane, state):
    """The empty ``pane`` shows the image of ``state``, one of a server's,
    once SolarViewer is connected to that (``open_waiting``)."""
    pane.session_waiting = state
    pane.dir_entry.setText(place_of(state))
    pane.page.pane_renamed(pane, os.path.basename(state["file"]["path"]))
    pane.empty_canvas.refresh()


def place_of(state):
    """Where the image of ``state`` is on its server: "me@server:/data/a.fits"."""
    return f"{state['file']['server']}:{state['file']['path']}"


def open_waiting(pane, connection, files):
    """Fetch the image ``pane`` waits for over ``connection``, and show it as
    it was. Returns as on_visualization_changed does."""
    state = pane.session_waiting
    path = state["file"]["path"]
    copy = pane._load_remote_file(path, connection)
    if not copy:
        return copy
    pane.prepare_unseen()
    loaded = open_as_kept(pane, state, copy, files, ServerImage.of(connection, path, copy))
    if loaded:
        pane._remote_file_list = []
        pane._populate_remote_file_list(on_done=pane.compare_once_listed)
    else:
        wait_for_server(pane, state)
    return loaded


def _set_quietly(box, on):
    box.blockSignals(True)
    box.setChecked(bool(on))
    box.blockSignals(False)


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


# ------------------------------------------------------------------ the display
def _look_saved(look):
    """How an image is shown, a Look, as a session has it."""
    (product, unit), low, high = look.display
    stretch, colormap, gamma = look.controls
    radial, less_background = look.filters
    opened, opened_product = look.opened
    return {
        "range": [low, high],
        "of": [product, unit],
        "range_rule": look.rule,
        "stretch": stretch,
        "gamma": gamma,
        "colormap": colormap,
        "radial_filter": radial,
        "less_background": less_background,
        # (what Reset goes back to)
        "opened": opened and {**asdict(opened), "product": opened_product},
    }


def _look_from(saved):
    """The Look that ``_look_saved`` made ``saved`` of."""
    low, high = saved["range"]
    display = opened = product = None
    if low is not None and high is not None and max(abs(float(low)), abs(float(high))) <= LARGEST:
        display = tuple(saved["of"]), float(low), float(high)
    if saved["opened"]:
        known = {field.name: saved["opened"][field.name] for field in fields(Preset) if field.name in saved["opened"]}
        if isinstance(known["range"], list):
            known["range"] = tuple(known["range"])
        opened, product = Preset(**known), saved["opened"]["product"]
    return Look(
        None,
        (saved["stretch"], saved["colormap"], float(saved["gamma"])),
        (saved["radial_filter"], bool(saved["less_background"])),
        saved["range_rule"],
        display,
        (opened, product),
    )


def _save_display(pane, _files):
    return {
        **_look_saved(pane.look_now()),
        "keep_for_next": pane.range_locked,
        "by_preset": bool(getattr(pane, "_was_preset_image", False)),
    }


def _restore_display(pane, saved, _files):
    look = _look_from(saved)
    if look.display is not None:
        # The image is drawn in this range if it still is of what that is
        # (its Stokes product and unit, or a difference)
        pane._converting = Kept(look.display, True)
        pane.show_range(*look.display[1:])
    pane.show_range_preset(look.rule)
    pane._set_look(*look.controls)
    radial, less_background = look.filters
    pane.set_radial_filter(radial, redraw=False)
    # (set_background_subtraction asks for the image's header, not read yet)
    pane._subtract_background = less_background
    _set_quietly(pane.background_checkbox, less_background)
    pane.keep_range_switch.setChecked(bool(saved["keep_for_next"]))
    pane._was_preset_image = bool(saved["by_preset"])
    if look.opened[0] is not None:
        pane._opened_display, pane._opened_product = look.opened


pane_entry("display", _save_display, _restore_display)


# ---------------------------------------------------- the image less another one
def _name_image(pane, path, files):
    """The image ``path`` as the session has it: of a copy of a server's, where
    that is."""
    cache = pane.window().remote_cache
    there = cache.remote_source(path) if cache is not None else None
    return {"server": there[0], "path": there[1]} if there else files.name(path)


def _find_image(pane, named, files):
    """Where that image, or the copy of it, is now, or None."""
    if "server" in named:
        cache = pane.window().remote_cache
        return cache.copy_of(named["server"], named["path"]) if cache is not None else None
    path = files.find(named)
    return path if files.is_there(path) else None


def _save_difference(pane, files):
    asked, (base, plane) = pane.difference, pane.base_chosen()
    looks = {kind: look for kind, look in pane._looks.items() if kind != pane._look_kind and look.display}
    if asked is None and not base and not looks and pane.running_over == DifferenceMixin.running_over:
        return None
    image = pane.source_path(), pane.plane
    return {
        "shown": asked and {**asked._asdict(), "base": asked.base and _name_image(pane, asked.base, files)},
        "running_over": [pane.running_over.steps, pane.running_over.seconds],
        "base": base and {**_name_image(pane, base, files), "plane": plane},
        # Whose look the display is: that of the image, or of its differences
        "display_of": pane._look_kind or "image",
        # How the other of the two was shown last, and whether that was here
        "looks": {
            kind or "image": {**_look_saved(look), "of_this_image": look.image == image}
            for kind, look in looks.items()
        },
    }


def _restore_difference(pane, saved, files):
    kinds = {"image": None, DIFFERENCE: DIFFERENCE, RATIO: RATIO}
    looks = {kinds[kind]: _look_from(look) for kind, look in saved["looks"].items()}
    steps, seconds = saved["running_over"]
    pane.running_over = Difference("running", int(steps), float(seconds))
    pane._looks, pane._look_kind = looks, kinds[saved["display_of"]]
    if pane._look_kind is not None:
        pane.cmap_combo.offer(DIFFERENCE_COLORMAPS)
    if saved["base"]:
        pane.base = _find_image(pane, saved["base"], files) or "", int(saved["base"]["plane"])
    shown = saved["shown"]
    if not shown:
        return
    how, base = WORDS[shown["kind"]], shown["base"] and _find_image(pane, shown["base"], files)
    if base is None:
        name = os.path.basename(shown["base"]["path"].rstrip("/"))
        files.missing.append(f"The images are not shown {how} {name}: it is not there any more.")
        return
    pane.difference = Difference(shown["kind"], int(shown["steps"]), float(shown["seconds"]), base, int(shown["plane"]))


def _name_what_was_compared(pane, saved, _files):
    if pane.base[0]:
        pane._base_folder = pane._folder_stepped_through()
    for kind, look in saved["looks"].items():
        kind = None if kind == "image" else kind
        if look["of_this_image"] and kind in pane._looks:
            pane._looks[kind] = pane._looks[kind]._replace(image=(pane.source_path(), pane.plane))


pane_entry("difference", _save_difference, _restore_difference, _name_what_was_compared)


# ------------------------------------------------------------------- the overlays
def _save_overlays(pane, _files):
    saved = {
        name: {"on": overlay_box(pane, name).isChecked(), **overlay_style(pane, name)}
        for name in SHARED_OVERLAYS
    }
    if not pane.solar_disk_auto_compute and pane.solar_disk_center is not None:
        saved["solar_disk"].update(centre=pane.solar_disk_center, diameter=pane.solar_disk_diameter_arcmin)
    return saved


def _restore_overlays(pane, saved, _files):
    for name in SHARED_OVERLAYS:
        kept, style = saved.get(name, {}), overlay_style(pane, name)
        _set_quietly(overlay_box(pane, name), kept.get("on"))
        style.update({key: kept[key] for key in style if key in kept})
    disk = saved.get("solar_disk", {})
    if disk.get("centre"):
        pane.solar_disk_auto_compute = False
        pane.solar_disk_center = tuple(disk["centre"])
        pane.solar_disk_diameter_arcmin = float(disk["diameter"])
    _refresh_rows(pane)


def _refresh_rows(pane):
    """The rows of the overlays show what their switches say."""
    for row in pane._overlay_rows:
        row.refresh()


pane_entry("overlays", _save_overlays, _restore_overlays)


def _save_contours(pane, files):
    layers = []
    for layer in pane.contour_layers:
        settings = contour_layer_settings(layer)
        del settings["id"]
        if settings["external_image"]:
            settings["external_image"] = files.name(settings["external_image"])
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
        if settings["external_image"]:
            settings["external_image"] = files.find(settings["external_image"])
            if not files.is_there(settings["external_image"]):
                files.missing.append(f"The contours of {settings['external_image']} are not drawn: it does not exist.")
        layers.append(new_contour_layer(index, **settings))
    pane.contour_layers = layers
    pane.contour_options.update(saved["options"])
    _set_quietly(pane.show_contours_checkbox, saved["on"])
    _refresh_rows(pane)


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
            # (the same region in two linked panes has the same one)
            "key": region.key,
            "selected": region is pane.selected_region,
        }
        for region in pane.regions
    ] or None


def _restore_regions(pane, saved, _files):
    pane.regions = [Region(kept["shape"], kept["corners"], int(kept["key"]), float(kept["angle"])) for kept in saved]
    pane.selected_region = next((r for r, kept in zip(pane.regions, saved) if kept["selected"]), None)
    pane._measured_data = None  # (measured once the image is drawn)


pane_entry("regions", _save_regions, _restore_regions)


def _save_annotations(pane, _files):
    saved = {kind: copy.deepcopy(items) for kind, items in pane.annotation_lists().items() if items}
    return saved or None


def _restore_annotations(pane, saved, _files):
    for kind, name in LISTS.items():
        setattr(pane, name, list(saved.get(kind, [])))


pane_entry("annotations", _save_annotations, _restore_annotations)


# --------------------------------------------------------------------- the rest
def _restore_file_filter(pane, saved, _files):
    pane._file_filter_pattern = str(saved)


pane_entry("file_filter", lambda pane, _files: pane._file_filter_pattern, _restore_file_filter)
# Whether it follows the other panes of its page: from when all are there
# (core/session_window.py), so that they do not follow each other as they open
pane_entry("linked", lambda pane, _files: pane.linked)
