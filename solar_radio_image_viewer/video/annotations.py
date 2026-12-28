"""
The main window's annotations (shapes, text and arrows) on video frames.

When copied from the main window they are tied to the sky: positions become
coordinates (helioprojective or RA/Dec, through the main window image's
WCS) and sizes arcseconds, so each frame draws them where they belong in
its own image, whatever its grid, region or pointing. An image without sky
coordinates keeps pixel positions, and so do, as in the main window, images in
RA/Dec, which may be pointed at the Sun, and cut-outs that follow its rotation:
those of the image they were made on. In an image with other pixels, or taken from
elsewhere in space, they are at the same place on the Sun, too.

No Qt here (frames are drawn in worker processes).
"""

import logging
from contextlib import suppress

import numpy as np

from ..processing.planes import plane_path
from ..processing.sky_view import moved_boxes, place_of_shape, put_shape
from ..utils.words import counted

logger = logging.getLogger(__name__)


def annotations_from_viewer(tab):
    """The annotations of main window tab ``tab`` (None if it has none),
    in sky coordinates where its image has them."""
    shapes, texts, arrows = (  # (one that its image has no place for is ``away``: core/marks.py)
        [one for one in getattr(tab, name, None) or () if not one.get("away")]
        for name in ("shape_annotations", "text_annotations", "arrow_annotations")
    )
    if not (shapes or texts or arrows):
        return None

    frame, wcs, arcsec_per_pixel = "pixel", None, None
    display_wcs = getattr(tab, "_cached_wcs_obj", None)
    if display_wcs is not None:
        try:
            from astropy.wcs.utils import proj_plane_pixel_scales

            from ..processing.layer_geometry import in_degrees

            wcs = in_degrees(display_wcs)
            ctype = wcs.wcs.ctype[0].upper()
            kind = "hpc" if ctype.startswith("HPLN") else "radec" if ctype.startswith("RA") else None
            if kind:
                frame = kind
                arcsec_per_pixel = float(abs(proj_plane_pixel_scales(wcs)[0])) * 3600
        except Exception as e:
            logger.warning(f"Annotations kept in pixels: {e}")

    def to_world(x, y):
        """A pixel position as sky coordinates (degrees), if there are any."""
        if frame == "pixel":
            return float(x), float(y)
        lon, lat = wcs.wcs_pix2world([[x, y]], 0)[0]
        return float(lon), float(lat)

    def size(value, unit):
        """A shape size in arcsec (in pixels without sky coordinates)."""
        if frame == "pixel":
            return float(value)
        return float(value) if unit == "arcsec" else float(value) * arcsec_per_pixel

    converted = {"frame": frame, "shapes": [], "texts": [], "arrows": []}
    if frame != "pixel":
        image = tab.source_path()  # (see region.settle_chosen; of a cube its plane alone, for a video may convert it)
        converted["image"] = plane_path(image, tab.plane, tab.planes().kind) if tab.plane_count > 1 else image
    for s in shapes:
        width = s["width"]
        converted["shapes"].append(
            dict(
                # (its unit: a size in arcsec is as many from wherever the Sun is seen)
                {k: v for k, v in s.items() if k not in ("center_x", "center_y", "width", "height")},
                center=to_world(s["center_x"], s["center_y"]),
                width=size(width, s.get("unit", "pixels")),
                height=size(s.get("height", width), s.get("unit", "pixels")),
            )
        )
    for t in texts:
        converted["texts"].append(
            dict({k: v for k, v in t.items() if k not in ("x", "y")}, position=to_world(t["x"], t["y"]))
        )
    for a in arrows:
        converted["arrows"].append(
            dict(
                {k: v for k, v in a.items() if k not in ("x1", "y1", "x2", "y2")},
                start=to_world(a["x1"], a["y1"]),
                end=to_world(a["x2"], a["y2"]),
            )
        )
    return converted


def annotation_counts(annotations):
    """E.g. "2 shapes, 1 text, 1 arrow"."""
    parts = []
    for key, one in (("shapes", "shape"), ("texts", "text"), ("arrows", "arrow")):
        n = len((annotations or {}).get(key, []))
        if n:
            parts.append(counted(n, one))
    return ", ".join(parts) or "none"


def draw_annotations(ax, annotations, header, region_origin=(0, 0), report=None, way=None):
    """Draw ``annotations`` (see annotations_from_viewer) on frame axes ``ax``,
    whose image has ``header`` (``region_origin``: the lower left corner of the
    region shown). ``way``: (the header of the image that they were made on, how
    they go from its pixels to the frame's: region.way_of_annotations); without
    it they are at their coordinates. What is behind the Sun there is not drawn."""
    from ..shape_annotations import draw_arrow, draw_shape, draw_text

    frame, (made_on, go) = annotations.get("frame", "pixel"), way or (header, None)
    to_pixel, scales = tuple, (1.0, 1.0)  # (pixels per arcsec in the image they were made on, and in the frame's)
    if frame != "pixel":
        from astropy.wcs.utils import proj_plane_pixel_scales

        from ..coordinates.sky_grid import sky_wcs
        from .coordinates import coordinate_type

        own = coordinate_type(header or {})
        if own != frame:
            if report:
                names = {"hpc": "helioprojective", "radec": "RA/Dec"}
                report(
                    f"Annotations not drawn: made on a {names[frame]} image, the "
                    f"frame is {names.get(own, 'without sky coordinates')}"
                )
            return
        wcs = [sky_wcs(made_on)] * 2
        with suppress(ValueError):  # (at the same pixels, where the frame's coordinates cannot be read)
            wcs[1] = sky_wcs(header)
        scales = [1.0 / (float(abs(proj_plane_pixel_scales(one.celestial)[0])) * 3600) for one in wcs]

        def to_pixel(point):
            return tuple(wcs[0].wcs_world2pix([list(point)], 0)[0])

    def there(xs, ys):
        """Where these pixels of the image they were made on are on the axes."""
        xs, ys = go(xs, ys) if go else (xs, ys)
        return np.subtract(xs, region_origin[0]), np.subtract(ys, region_origin[1])

    def points(*places):
        xs, ys = there(*np.transpose([to_pixel(place) for place in places]))
        if not (np.isfinite(xs).all() and np.isfinite(ys).all()):
            raise _Behind()
        return [value for point in zip(xs.tolist(), ys.tolist()) for value in point]

    def shape(s):
        (x, y), width, height = to_pixel(s["center"]), s["width"], s.get("height", s["width"])
        stays = s.get("unit") == "arcsec"
        before, after = (1.0, scales[1]) if stays else (scales[0], 1.0)
        s = dict(s, center_x=x, center_y=y, width=width * before, height=height * before)
        (box,) = moved_boxes(there, [place_of_shape(s)])
        if box is None:
            raise _Behind()
        put_shape(s, box)
        draw_shape(None, ax, dict(s, width=s["width"] * after, height=s["height"] * after, unit="pixels"))

    def text(t):
        draw_text(ax, dict(t, **dict(zip(("x", "y"), points(t["position"])))))

    def arrow(a):
        draw_arrow(ax, dict(a, **dict(zip(("x1", "y1", "x2", "y2"), points(a["start"], a["end"])))))

    # Annotations partly outside the image must not widen the view
    limits, behind = (ax.get_xlim(), ax.get_ylim()), {}
    for kind, draw in (("shapes", shape), ("texts", text), ("arrows", arrow)):
        for one in annotations.get(kind, []):
            try:
                draw(one)
            except _Behind:
                behind.setdefault(kind, []).append(one)
            except Exception as e:
                logger.warning(f"Annotation not drawn: {e}")
    if behind and report:
        report(f"Not drawn, behind the Sun: {annotation_counts(behind)}")
    ax.set_xlim(*limits[0])
    ax.set_ylim(*limits[1])


class _Behind(Exception):
    """What is to be drawn has no place on the image."""


def has_annotations(annotations):
    return bool(annotations) and any(annotations.get(k) for k in ("shapes", "texts", "arrows"))

