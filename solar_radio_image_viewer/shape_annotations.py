"""
How the annotations of an image are drawn: its shapes (circle, ellipse,
square, rectangle), text and arrows, and the circles at solar radii.

What an annotation is is in ``tools/annotation_model.py``; the tool that
makes and changes them is in ``tools/annotations.py``.
"""

import logging
import math

from matplotlib.patches import Circle, Ellipse, Rectangle
from matplotlib.patheffects import withStroke

# (the tools take both from here)
from .processing.image_meta import pixel_scales_deg, world_degrees  # noqa: F401
from .processing.sun_artists import outline_of

logger = logging.getLogger(__name__)
CASING = 0.9  # points of it at each side of a line
CASING_ALPHA = 0.7
LETTERS = 0.6  # as if letters had a line of so many points round them


# ---------------------------------------------------------------------------
# Drawing
# ---------------------------------------------------------------------------

def _get_pixel_scale_deg(tab):
    """Return the pixel scale in degrees from the tab's WCS, or None."""
    if not tab.current_wcs:
        return None
    try:
        return pixel_scales_deg(tab.current_wcs)[0]
    except Exception:
        return None


def _arcsec_to_pixels(arcsec, tab):
    """Convert an arcsec value to pixels using the tab's WCS."""
    dx_deg = _get_pixel_scale_deg(tab)
    if dx_deg is None or dx_deg == 0:
        return arcsec  # fallback: treat as pixels
    return (arcsec / 3600.0) / dx_deg


def _mark(artist, kind, annotation):
    """``artist`` is the drawing of ``annotation`` (of ``kind``: shape,
    text or arrow): known as such, to be taken away or found again."""
    setattr(artist, f"_{kind}_annotation", True)
    artist._annotation = annotation
    return artist


def _annotation_artists(ax):
    return [
        artist
        for artist in list(ax.patches) + list(ax.texts)
        if any(getattr(artist, f"_{kind}_annotation", False) for kind in ("shape", "text", "arrow"))
    ]


def annotation_artists(ax, annotation):
    """The artists on ``ax`` that draw ``annotation``."""
    return [a for a in _annotation_artists(ax) if getattr(a, "_annotation", None) is annotation]


def _remove(ax, kind):
    for artist in _annotation_artists(ax):
        if getattr(artist, f"_{kind}_annotation", False):
            artist.remove()


def _on_image(annotations):
    """Those of ``annotations`` that the image has a place for (core/marks.py)."""
    return [one for one in annotations if not one.get("away")]


def draw_shape_annotations(tab, ax):
    """Draw all shape annotations stored in *tab* onto matplotlib *ax*.

    Call this during every plot refresh. Old patches are removed first.
    """
    _remove(ax, "shape")
    for shape in _on_image(getattr(tab, "shape_annotations", [])):
        try:
            draw_shape(tab, ax, shape)
        except Exception as e:
            logger.warning(f"Failed to draw shape annotation: {e}")


def draw_text_annotations(tab, ax):
    """Draw all tracked text annotations onto *ax*."""
    _remove(ax, "text")
    for a in _on_image(getattr(tab, "text_annotations", [])):
        try:
            draw_text(ax, a)
        except Exception as e:
            logger.warning(f"Failed to draw text annotation: {e}")


def draw_arrow_annotations(tab, ax):
    """Draw all tracked arrow annotations onto *ax*."""
    _remove(ax, "arrow")
    for a in _on_image(getattr(tab, "arrow_annotations", [])):
        try:
            draw_arrow(ax, a)
        except Exception as e:
            logger.warning(f"Failed to draw arrow annotation: {e}")


def draw_annotations(tab, ax):
    """Every annotation of ``tab`` on ``ax``, in place of those drawn before."""
    draw_shape_annotations(tab, ax)
    draw_text_annotations(tab, ax)
    draw_arrow_annotations(tab, ax)


def redraw_annotation(tab, ax, kind, annotation):
    """One annotation (``kind``: shape, text or arrow) drawn again as it is
    now, in place of its drawing before. Returns its new artists."""
    for artist in annotation_artists(ax, annotation):
        artist.remove()
    if kind == "shape":
        return draw_shape(tab, ax, annotation)
    return draw_text(ax, annotation) if kind == "text" else draw_arrow(ax, annotation)


def _casing(a, width, color):
    """The path effects of the annotation ``a`` for what is drawn of it with a
    line of ``width`` points in ``color``: the thin line round that, which is seen
    on any image; none for one without."""
    if not a.get("casing"):
        return None
    alpha = CASING_ALPHA * a.get("alpha", 1.0)
    return [withStroke(linewidth=width + 2 * CASING, foreground=outline_of(color), alpha=alpha)]


def _words(ax, a, x, y, text, color, alpha, **look):
    """``text`` of the annotation ``a`` at (x, y), and the thin line round its
    letters as a text of its own under it: as an effect of the words themselves it
    would make outlines of them in an SVG or a PDF, which nobody can select or
    write anew. Returns the artists."""
    # (By the box of the axes, too: the outline of these axes is a path, which
    # texts do not heed)
    look.update(clip_on=True, clip_box=ax.bbox)
    texts, casing = [], None if look.get("bbox") else _casing(a, LETTERS, color)
    if casing:
        texts.append(
            ax.text(x, y, text, color=outline_of(color), alpha=CASING_ALPHA * alpha, path_effects=casing, **look)
        )
    return [*texts, ax.text(x, y, text, color=color, alpha=alpha, **look)]


def draw_text(ax, a):
    """Draw the text annotation ``a``; returns its artists."""
    bbox_props = None
    if a.get("background"):
        bbox_props = dict(boxstyle="round,pad=0.3", facecolor=a["background"], alpha=0.7)
    texts = _words(
        ax, a, a["x"], a["y"], a["text"], a.get("color", "yellow"), a.get("alpha", 1.0),
        fontsize=a.get("fontsize", 12),
        fontweight=a.get("fontweight", "normal"),
        fontstyle=a.get("fontstyle", "normal"),
        bbox=bbox_props,
    )
    return [_mark(text, "text", a) for text in texts]


def draw_arrow(ax, a):
    """Draw the arrow annotation ``a`` (its head exactly at its end);
    returns its artists."""
    color, width = a.get("color", "red"), a.get("linewidth", 2.0)
    ann = ax.annotate(
        "",
        xy=(a["x2"], a["y2"]),
        xytext=(a["x1"], a["y1"]),
        arrowprops=dict(
            arrowstyle="-|>",
            color=color,
            lw=width,
            mutation_scale=a.get("head_width", 8),
            shrinkA=0,
            shrinkB=0,
        ),
        alpha=a.get("alpha", 1.0),
        annotation_clip=False,  # (or all of it goes once its head is out of view)
    )
    ann.arrow_patch.set(clip_box=ax.bbox, path_effects=_casing(a, width, color))
    return [_mark(ann, "arrow", a)]


def _outline(s, width, height, **look):
    """The patch that is the shape ``s``, ``width`` x ``height`` pixels large, in
    ``look``; None for one of a type that there is not."""
    cx, cy, angle = s["center_x"], s["center_y"], s.get("angle", 0.0)
    if s["type"] == "circle":
        return Circle((cx, cy), radius=width / 2.0, **look)
    if s["type"] == "ellipse":
        return Ellipse((cx, cy), width=width, height=height, angle=angle, **look)
    if s["type"] == "square":
        return Rectangle((cx - width / 2.0, cy - width / 2.0), width, width, angle=0, **look)
    if s["type"] == "rectangle":
        # Turned about its centre (a Rectangle turns about its corner)
        t = math.radians(angle)
        corner = (
            cx - (width / 2.0) * math.cos(t) + (height / 2.0) * math.sin(t),
            cy - (width / 2.0) * math.sin(t) - (height / 2.0) * math.cos(t),
        )
        return Rectangle(corner, width, height, angle=angle, **look)
    return None


def draw_shape(tab, ax, s):
    """Draw a single shape dict *s* onto *ax*; returns its artists."""
    color, linewidth, alpha = s.get("color", "white"), s.get("linewidth", 1.5), s.get("alpha", 0.8)
    fill, facecolor = s.get("fill", False), s.get("facecolor", "none")
    width = s["width"]
    height = s.get("height", width)
    if s.get("unit", "pixels") == "arcsec":
        width, height = _arcsec_to_pixels(width, tab), _arcsec_to_pixels(height, tab)

    looks = [dict(
        fill=fill, facecolor=facecolor if fill else "none", edgecolor=color, linestyle=s.get("linestyle", "-"),
        linewidth=linewidth, alpha=alpha,
    )]
    casing = _casing(s, linewidth, color)
    if fill and casing:
        # (with a casing a patch would be filled twice over: its ground is one of its own)
        looks = [dict(facecolor=facecolor, edgecolor="none", linewidth=0, alpha=alpha), {**looks[0], "fill": False}]
    artists = []
    for look in looks:
        patch = _outline(s, width, height, **look)
        if patch is None:
            return []
        artists.append(_mark(patch, "shape", s))
        ax.add_patch(patch)
    artists[-1].set_path_effects(casing)

    # Optional label
    label = s.get("label", "")
    if label:
        texts = _words(
            ax, s, s["center_x"], s["center_y"], f"  {label}", color, alpha, fontsize=9, verticalalignment="center"
        )
        artists += [_mark(text, "shape", s) for text in texts]
    return artists


# ---------------------------------------------------------------------------
# Solar radii presets
# ---------------------------------------------------------------------------

def _resolve_solar_center(tab):
    """Return (center_x, center_y) in pixel coords: the solar disk's centre."""
    if tab.solar_disk_center is None:
        if tab.current_image_data is None:
            return None
        tab._compute_solar_disk_center(tab.current_image_data.shape)
    return tab.solar_disk_center


def sun_has_a_place(tab):
    """Whether this image's sky reaches the Sun (it may lie beside the image)."""
    center = _resolve_solar_center(tab)
    return center is not None and all(math.isfinite(float(v)) for v in center)


def solar_radius_circle(tab, multiplier):
    """A dashed circle at *multiplier* × 1 R☉ centred on the solar disk, as
    a shape annotation; None without an image, or with the Sun somewhere
    this image's sky does not reach."""
    if not sun_has_a_place(tab):
        return None
    center = tab.solar_disk_center
    tab._say_if_disk_is_a_guess("Circle")

    # The Sun's size on the image's date, or 960 arcsec without it
    if getattr(tab, "solar_disk_auto_compute", True):
        diam_arcmin = getattr(tab, "solar_disk_diameter_arcmin", 32.0)
        radius_arcsec = (diam_arcmin / 2.0) * 60.0 * multiplier
    else:
        radius_arcsec = 960.0 * multiplier

    return {
        "type": "circle",
        "center_x": center[0],
        "center_y": center[1],
        "width": radius_arcsec * 2.0,
        "height": radius_arcsec * 2.0,
        "unit": "arcsec",
        "color": "white",
        "linestyle": "--",
        "linewidth": 1.2,
        "alpha": 0.7,
        "fill": False,
        "facecolor": "none",
        "angle": 0.0,
        "label": "",
    }
