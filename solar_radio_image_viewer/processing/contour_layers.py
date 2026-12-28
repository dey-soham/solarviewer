"""
Contour layers: the settings of one contour set each (source, Stokes,
levels, style), their names, levels and legend entries.

Shared by the main viewer and video frames, so this module must not import
Qt.
"""

import logging
import os
import uuid
from datetime import datetime

import numpy as np

from .image_meta import casa_info, fits_header, header_of_record, observation_time, plane_frequency
from .instruments import image_source
from .planes import image_planes
from .regions import statistics
from .rms import noise_box

logger = logging.getLogger(__name__)

MAX_CONTOUR_LAYERS = 10

# Default colours of new layers, in order: the Okabe-Ito palette, which stays
# distinguishable with the common kinds of colour blindness, plus white, grey
# and black; brightest first for dark solar images
CONTOUR_LAYER_COLORS = [
    "white",
    "#E69F00",
    "#56B4E9",
    "#F0E442",
    "#D55E00",
    "#009E73",
    "#CC79A7",
    "#0072B2",
    "#999999",
    "black",
]
CONTOUR_COLOR_NAMES = {
    "white": "White",
    "#E69F00": "Orange",
    "#56B4E9": "Sky blue",
    "#F0E442": "Yellow",
    "#D55E00": "Vermilion",
    "#009E73": "Bluish green",
    "#CC79A7": "Reddish purple",
    "#0072B2": "Blue",
    "#999999": "Grey",
    "black": "Black",
}

# Keys of a layer that hold loaded data rather than settings: the plane, its
# coordinate system and the file they were read from, or why there is none
_LAYER_RUNTIME_KEYS = ("contour_data", "contour_wcs", "loaded_path", "why_not")

# Settings whose change means a layer's data must be loaded again
_LAYER_LOAD_KEYS = (
    "source",
    "external_image",
    "plane",
    "stokes",
    "threshold",
    "use_default_rms_region",
    "rms_box",
)


def new_contour_layer(index=0, **settings):
    """A contour layer: one contour set (source, Stokes, levels, style).

    ``index`` picks its default colour. Runtime keys (``contour_data``,
    ``contour_wcs``, ...) hold the loaded data and are filled in by
    :meth:`ContoursMixin.load_contour_data`.
    """
    color = CONTOUR_LAYER_COLORS[index % len(CONTOUR_LAYER_COLORS)]
    layer = {
        "id": uuid.uuid4().hex,
        "enabled": True,
        "label": "",  # empty: named after its source and Stokes
        "source": "same",
        "external_image": "",
        # Whether, of the folder of an external image, that of its kind is drawn
        # which is the nearest in time to the image shown
        "follows": False,
        "plane": 0,  # of an external image that is a cube: the number of the one drawn
        "stokes": "I",
        "threshold": 5.0,
        "pos_levels": [0.1, 0.3, 0.5, 0.7, 0.9],
        "neg_levels": [0.1, 0.3, 0.5, 0.7, 0.9],
        "level_type": "fraction",
        "pos_color": color,
        "neg_color": color,
        "pos_linewidth": 1.0,
        "neg_linewidth": 1.0,
        "pos_linestyle": "-",
        "neg_linestyle": "--",
        "show_labels": False,
        "use_default_rms_region": True,
        "rms_box": (0, 200, 0, 130),
        "contour_data": None,
        "contour_wcs": None,
        "loaded_path": None,
        "why_not": None,
    }
    layer.update(settings)
    return layer


def forget_loaded(layer):
    """``layer`` is read again when it is next drawn."""
    layer.update(dict.fromkeys(_LAYER_RUNTIME_KEYS))


def default_contour_options():
    """Settings shared by all contour layers."""
    return {
        "show_legend": True,
        "legend_loc": "upper right",
        "legend_fontsize": 8,
        "legend_show_negative": False,  # entries for negative contours too
        "legend_levels": True,  # which levels they are at (in the viewer)
        "show_full_extent": True,  # If False, only contours within 1.5x the base image
        "downsample": True,
    }


def contour_layer_name(layer, image_name="Current image"):
    """The layer's label, or one made from its source and Stokes (a layer on
    the image shown itself is called ``image_name``)."""
    if layer.get("label"):
        return layer["label"]
    if layer.get("source") == "external":
        path = layer.get("external_image")
        source = _short_source_name(path) + _of_plane(path, layer.get("plane", 0)) if path else "No image chosen"
    elif layer.get("source") == "series":
        series = layer.get("series_files") or []
        if series:
            source = _short_source_name(series[0])
        elif layer.get("series_dir"):  # not scanned yet: the folder's name
            source = os.path.basename(os.path.normpath(layer["series_dir"])) or "Series"
        else:
            source = "No folder chosen"
    else:
        source = image_name
    return f"{source} · {layer.get('stokes', 'I')}"


def _short_source_name(path):
    """The telescope that took an image (from its header), else its file name."""
    try:
        if os.path.isdir(path):
            telescope = casa_info(path).csys_record.get("telescope", "")
        else:
            telescope = fits_header(path).get("TELESCOP", "")
        telescope = str(telescope).strip()
        if telescope and telescope.upper() not in ("UNKNOWN", "NONE"):
            return telescope
    except Exception:
        pass
    name = os.path.basename(os.path.normpath(path))
    for suffix in (".fits", ".fts", ".fit", ".image"):
        if name.lower().endswith(suffix):
            name = name[: -len(suffix)]
            break
    return name if len(name) <= 24 else name[:23] + "…"


def _of_plane(path, plane):
    """" · 109.20 MHz", which ``plane`` of a cube, or its number where the
    file says no more; "" of an image that is none."""
    try:
        shown = image_planes(path)[plane]
    except Exception:  # (why it is not drawn is said when it is read)
        return ""
    return f" · {shown.value or shown.name}" if shown.name else ""


# What the products are called that are worked out of the Stokes planes
_PRODUCTS = {"Lfrac": "L/I", "Vfrac": "V/I", "PANG": "Polarization angle"}


def product_words(product):
    """"Stokes V", "L/I": what is drawn of an image."""
    return f"Stokes {product}" if product in ("I", "Q", "U", "V") else _PRODUCTS.get(product, product)


def _few(levels):
    """Up to eight numbers in full, of more the first and the last."""
    from .composite_words import figure_text

    numbers = [figure_text(level) for level in levels]
    return ", ".join(numbers) if len(numbers) <= 8 else f"{', '.join(numbers[:3])} … {numbers[-1]}"


def level_words(layer, above=None, below=None, of=None):
    """At which levels the contours of ``layer`` are: "±10, 30, 50% of the peak",
    "3, 6, 12 × noise", "500, 1,000 Jy/beam". ``above`` and ``below`` zero: those
    that are drawn, in the numbers of the layer (None: all it has). ``of``: what
    they are parts of, as (its value, its unit), or of absolute ones their unit;
    "" leaves the peak out."""
    scale = 100 if layer["level_type"] == "fraction" else 1
    above, below = (
        sorted({scale * abs(level) for level in (layer[key] if drawn is None else drawn)})
        for key, drawn in (("pos_levels", above), ("neg_levels", below))
    )
    if above == below:
        numbers = f"±{_few(above)}" if above else ""
    else:
        numbers = " and ".join(filter(None, [_few(above), ", ".join(f"−{one}" for one in _few(below).split(", ")) if below else ""]))
    if not numbers:
        return "No levels"
    if layer["level_type"] == "absolute":
        return f"{numbers} {of or ''}".rstrip()
    value = f"{_few(of[:1])} {of[1]}".rstrip() if of else ""
    if layer["level_type"] == "sigma":
        return f"{numbers} × noise" + (f" ({value})" if value else "")
    return f"{numbers}%" if of == "" else f"{numbers}% of {value or 'the peak'}"


def in_legend(layer):
    """What the legend says of the image of ``layer``, which is another than the
    one shown: its telescope and frequency ("LOFAR · 110.74 MHz · I"), of light
    its wavelength ("SDO AIA 171 Å"); and when it was taken, None where its file
    does not say."""
    path, number = layer["external_image"], layer.get("plane", 0)
    record = casa_info(path).csys_record if os.path.isdir(path) else None
    header = fits_header(path) if record is None else header_of_record(record)
    planes = image_planes(path)
    plane, frequency = planes[number], plane_frequency(header, record)
    of_plane = planes.frequency_text(number) if plane.time else plane.value or plane.name
    if not of_plane and frequency is not None:
        of_plane = f"{frequency * 1e-6:.2f} MHz"
    telescope = _short_source_name(path)
    source = f"{telescope} · {of_plane}" if of_plane else image_source(header) or telescope
    stokes = layer.get("stokes", "I")
    if of_plane or stokes != "I":  # (there is no Stokes I to tell from others in a picture of light)
        source = f"{source} · {stokes}"
    return source, plane.time or observation_time(header, path, plain_date=True)


def contour_layer_settings(layer):
    """Copy of a layer without its loaded data."""
    return {k: v for k, v in layer.items() if k not in _LAYER_RUNTIME_KEYS}


def merge_contour_layers(old_layers, new_layers):
    """``new_layers`` (settings from the dialog), keeping the loaded data of
    layers whose source settings did not change."""
    old_by_id = {layer.get("id"): layer for layer in old_layers}
    def same_source(old, new):
        keys = _LAYER_LOAD_KEYS
        if old.get("use_default_rms_region", True) and new.get(
            "use_default_rms_region", True
        ):
            # The box is then worked out when loading, not set by the user
            keys = [k for k in keys if k != "rms_box"]
        return all(old.get(k) == new.get(k) for k in keys)

    merged = []
    for layer in new_layers:
        layer = dict(layer)
        old = old_by_id.get(layer.get("id"))
        if old is not None and same_source(old, layer):
            for key in _LAYER_RUNTIME_KEYS:
                layer[key] = old.get(key)
        else:
            forget_loaded(layer)
        merged.append(layer)
    return merged


def rms_box_of(layer, usual):
    """The box that the noise of ``layer`` is measured in: its own if it has one, else
    the ``usual`` one of the image it is of."""
    return tuple(usual if layer.get("use_default_rms_region", True) else layer["rms_box"])


def box_rms(contour_data, rms_box):
    """The noise that sigma levels are multiples of: the RMS of
    ``contour_data`` in ``rms_box``, or where the image's own statistics
    measure it when that box is blank (processing/rms.py); the standard
    deviation of all of it when there is no noise in either."""
    box, _note = noise_box(contour_data, rms_box)
    if box is not None:
        rms = statistics(contour_data[box[0] : box[1], box[2] : box[3]])[0]["RMS"]
        if rms > 0:
            return rms
    logger.warning("There is no noise in the noise box: that of the contours is the standard deviation of the whole image")
    return np.nanstd(contour_data)


def contour_levels(layer, contour_data, abs_max=None, rms=None):
    """(positive, negative) contour levels of ``layer`` for ``contour_data``:
    fractions of the peak, multiples of the RMS in its noise box, or absolute.
    ``abs_max`` / ``rms`` give the peak / RMS to use instead of the data's.
    Negative levels are given with or without their minus. None of either
    sign for data without a value (a ratio with nothing above its threshold):
    there is nothing to draw a contour of.
    """
    if not np.isfinite(contour_data).any():
        return [], []
    unit = 1.0
    if layer["level_type"] == "fraction":
        unit = np.nanmax(np.abs(contour_data)) if abs_max is None else abs_max
    elif layer["level_type"] == "sigma":
        unit = box_rms(contour_data, layer.get("rms_box", (0, 200, 0, 130))) if rms is None else rms
    # (Matplotlib takes them in increasing order, each once)
    positive = sorted({level * unit for level in layer["pos_levels"]})
    negative = sorted({-abs(level) * unit for level in layer["neg_levels"]})
    if layer["level_type"] == "fraction":
        positive = positive if np.nanmax(contour_data) > 0 else []
        negative = negative if np.nanmin(contour_data) < 0 else []
    return positive, negative


def legend_handles(layer, drawn, image_name="Current image", name=None, levels=()):
    """Legend entries for a layer's drawn positive/negative contours: the first
    has the time of an image that is not the one shown, for contour_legend, unless
    the user has named the layer. ``name``: what they are called in place of
    their image and product; ``levels``: words for those of each of ``drawn``."""
    from matplotlib.lines import Line2D

    taken = None
    if name is None:
        name = contour_layer_name(layer, image_name)
        if layer.get("source") == "external" and not layer.get("label"):
            try:
                name, taken = in_legend(layer)
            except Exception as e:  # (its contours are there: the file has gone since)
                logger.warning(f"No time and frequency for the legend of {name}: {e}")
    handles = []
    for sign, at in zip(drawn, levels or [""] * len(drawn)):
        says = name if sign == "pos" or at else f"{name} (−)"  # (levels have their own minus)
        handles.append(
            Line2D(
                [],
                [],
                color=layer.get(f"{sign}_color", "white"),
                linewidth=layer.get(f"{sign}_linewidth", 1.0),
                linestyle=layer.get(f"{sign}_linestyle", "-" if sign == "pos" else "--"),
                label=_lines(says, at),
            )
        )
        handles[-1]._says, taken = (says, taken, at), None
    return handles


def _lines(*words):
    return "\n".join(filter(None, words))


LEGEND_ALPHA = 0.6  # (the image is seen through its ground)


def contour_legend(ax, handles, options, shown=None):
    """The legend of contours, in the corner of the image that the
    ``options`` say; ``shown``: when that image was taken. Returns it."""
    legend = ax.legend(
        handles=handles,
        loc=options.get("legend_loc", "upper right"),
        fontsize=options.get("legend_fontsize", 8),
        framealpha=LEGEND_ALPHA,
    )
    legend.set_zorder(10)
    colour_legend(legend)
    if any(taken for _name, taken, _levels in (handle._says for handle in handles)):
        legend._of = [handle._says for handle in handles]
        say_times(legend, shown)
    return legend


def say_times(legend, shown):
    """The ``legend`` of contours says of those of other images when these were
    taken, and how long before or after the image they lie on (``shown``: when
    that was taken, None where it is not known)."""
    for text, (name, taken, levels) in zip(legend.get_texts(), legend._of):
        if taken is not None:
            text.set_text(_lines(name, _time_text(taken, shown), levels))


def _time_text(taken, shown):
    """"13:25:00" and "9 min 45 s earlier" under it, with the day if it is another
    than that of ``shown``; no more than the time where the two are of one second.
    (On lines of their own they are no wider than the name of most images: the
    legend of a small one has little room, and it keeps its size as images play.)"""
    from .composite_words import offset_text

    if not isinstance(taken, datetime):  # (a day alone)
        return str(taken)
    if not isinstance(shown, datetime):
        return f"{taken:%Y-%m-%d %H:%M:%S}"
    text = f"{taken:%H:%M:%S}" if taken.date() == shown.date() else f"{taken:%Y-%m-%d %H:%M:%S}"
    gap = (taken - shown).total_seconds()
    return f"{text}\n{offset_text(gap)[1:]} {'later' if gap > 0 else 'earlier'}" if abs(gap) > 1 else text


def colour_legend(legend):
    """The ``legend`` of contours in the colours of the look that is set. If
    its lines are lost on that ground, over the image, the ground and the
    words change places: white contours, those one starts with, were not to
    be seen in the legend of a figure for paper, nor black ones on the dark."""
    from matplotlib import rcParams
    from matplotlib.colors import to_rgb

    from .colour_mixing import contrast
    from .sun_artists import ground_at

    ax, along = legend.axes, np.linspace(0.05, 0.95, 7)
    places = (ax.transAxes - ax.transData).transform([(x, y) for x in along for y in along])
    image = np.median(ground_at(ax, places), axis=0)

    def seen(ground):
        """How well the line is seen that is seen the worst."""
        ground = LEGEND_ALPHA * np.array(to_rgb(ground)) + (1 - LEGEND_ALPHA) * image
        return min(contrast(to_rgb(line.get_color()), ground) for line in legend.get_lines())

    ground, words = rcParams["axes.facecolor"], rcParams["text.color"]
    if seen(ground) < 3 and seen(words) > seen(ground):
        ground, words = words, ground
    legend.get_frame().set_facecolor(ground)
    for text in legend.get_texts():
        text.set_color(words)
