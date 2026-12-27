"""
The main window's annotations (shapes, text and arrows) on video frames.

When copied from the main window they are tied to the sky: positions become
coordinates (helioprojective or RA/Dec, through the main window image's
WCS) and sizes arcseconds, so each frame draws them where they belong in
its own image, whatever its grid, region or pointing. An image without sky
coordinates keeps pixel positions, and so do cut-outs that follow the Sun's
rotation, as in the main window: those of the image they were made on.

No Qt here (frames are drawn in worker processes).
"""

import logging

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
    if frame == "hpc":
        converted["image"] = tab.source_path()  # (see region.settle_chosen)
    for s in shapes:
        width = s["width"]
        converted["shapes"].append(
            dict(
                {k: v for k, v in s.items() if k not in ("center_x", "center_y", "width", "height", "unit")},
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
            parts.append(f"{n} {one}{'s' if n > 1 else ''}")
    return ", ".join(parts) or "none"


def draw_annotations(ax, annotations, header, region_origin=(0, 0), report=None):
    """Draw ``annotations`` (see annotations_from_viewer) on frame axes
    ``ax``, where the image with ``header`` has them: the frame's own, or that
    whose pixels they keep to (``region_origin``: the lower left corner of the
    region shown)."""
    from ..shape_annotations import draw_arrow, draw_shape, draw_text

    frame = annotations.get("frame", "pixel")
    x0, y0 = region_origin
    if frame == "pixel":
        def to_pixel(point):
            return point[0] - x0, point[1] - y0

        pixels_per_unit = 1.0
    else:
        from astropy.wcs import WCS
        from astropy.wcs.utils import proj_plane_pixel_scales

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
        wcs = WCS(header, naxis=2)
        pixels_per_unit = 1.0 / (float(abs(proj_plane_pixel_scales(wcs.celestial)[0])) * 3600)

        def to_pixel(point):
            x, y = wcs.wcs_world2pix([list(point)], 0)[0]
            return x - x0, y - y0

    def shape(s):
        (x, y), width = to_pixel(s["center"]), s["width"]
        sizes = dict(width=width * pixels_per_unit, height=s.get("height", width) * pixels_per_unit, unit="pixels")
        draw_shape(None, ax, dict(s, center_x=x, center_y=y, **sizes))

    def text(t):
        x, y = to_pixel(t["position"])
        draw_text(ax, dict(t, x=x, y=y))

    def arrow(a):
        (x1, y1), (x2, y2) = to_pixel(a["start"]), to_pixel(a["end"])
        draw_arrow(ax, dict(a, x1=x1, y1=y1, x2=x2, y2=y2))

    # Annotations partly outside the image must not widen the view
    limits = ax.get_xlim(), ax.get_ylim()
    for kind, draw in (("shapes", shape), ("texts", text), ("arrows", arrow)):
        for one in annotations.get(kind, []):
            try:
                draw(one)
            except Exception as e:
                logger.warning(f"Annotation not drawn: {e}")
    ax.set_xlim(*limits[0])
    ax.set_ylim(*limits[1])


def has_annotations(annotations):
    return bool(annotations) and any(annotations.get(k) for k in ("shapes", "texts", "arrows"))

