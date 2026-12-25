"""
Mapping contour lines from one image's pixels onto another's.

Contours are traced on the contour image's own pixel grid and their
vertices are moved to where they are on the Sun in the other image
(processing/layer_geometry.py), rather than resampling the contour image
onto the other grid. Used by the main viewer and by video frames, so this
module must not import Qt.
"""

import contextlib

import numpy as np
from matplotlib.transforms import Transform

from .layer_geometry import onto

# Two images whose points are this close to each other's have the same pixels:
# those a few seconds apart in the coordinates of the sky
SAME_PIXELS = 0.02


def contour_artists(cs):
    """The artists holding a ContourSet's paths (itself on Matplotlib >= 3.8)."""
    from matplotlib.collections import Collection

    return [cs] if isinstance(cs, Collection) else list(cs.collections)


def mapping_onto(layer, base):
    """The function that takes the pixels [n, 2] of the image ``layer`` to
    those of the picture ``base`` (each a layer_geometry.Place), or None if
    the two have the same pixels. Raises ValueError, saying why in words, if
    the one cannot be put on the other."""

    def mapping(xy):
        xy = np.asarray(xy, dtype=float).reshape(-1, 2)
        return np.column_stack(onto(layer, base, xy[:, 0], xy[:, 1])) if len(xy) else xy

    probe = _probe(layer.shape)
    found = mapping(probe)
    if layer.shape == base.shape and np.abs(found - probe).max() < SAME_PIXELS:
        return None
    return mapping


def _probe(shape):
    """The corners and the middle of an image of ``shape`` (nx, ny)."""
    nx, ny = shape
    return np.array([[0, 0], [nx - 1, 0], [0, ny - 1], [nx - 1, ny - 1], [nx / 2, ny / 2]], dtype=float)


def mapping_by_frames(src_wcs, dst_wcs, src_shape):
    """As mapping_onto, between two astropy WCS of which one is of other axes
    than RA/Dec and Solar X/Y (a map in heliographic coordinates, say), by the
    frames astropy and sunpy have for them. ``src_shape`` is (nx, ny)."""
    from astropy.wcs.utils import pixel_to_pixel, wcs_to_celestial_frame
    from sunpy.coordinates import Helioprojective

    try:
        frame = wcs_to_celestial_frame(src_wcs)
    except ValueError:
        frame = None  # not a sky frame astropy knows
    observer = frame.observer if isinstance(frame, Helioprojective) else None

    def mapping(xy):
        xy = np.asarray(xy, dtype=float).reshape(-1, 2)
        with _spherical_screen(observer):
            return np.column_stack(pixel_to_pixel(src_wcs, dst_wcs, xy[:, 0], xy[:, 1])) if len(xy) else xy

    if not np.isfinite(mapping(_probe(src_shape))).any():
        raise ValueError("no point of the one falls on the other")
    return mapping


@contextlib.contextmanager
def _spherical_screen(observer):
    """Context in which helioprojective points beside the Sun lie on a sphere
    through its centre as seen from ``observer`` (nothing if None)."""
    if observer is None:
        yield
        return
    from sunpy.coordinates import transform_with_sun_center

    try:
        from sunpy.coordinates import SphericalScreen

        screen = SphericalScreen(observer, only_off_disk=True)
    except ImportError:
        # sunpy < 6; removed from Helioprojective in sunpy 7
        from sunpy.coordinates import Helioprojective

        screen = Helioprojective.assume_spherical_screen(observer, only_off_disk=True)
    with screen, transform_with_sun_center():
        yield


class PixelToPixel(Transform):
    """Matplotlib transform wrapping a pixel-to-pixel mapping function.

    WCSAxes.contour applies it once to all contour vertices."""

    input_dims = output_dims = 2

    def __init__(self, mapping):
        super().__init__()
        self._mapping = mapping

    def transform_non_affine(self, values):
        return self._mapping(values)


@contextlib.contextmanager
def view_kept(ax):
    """Keep ``ax``'s view, data limits and autoscaling as they are.

    Matplotlib autoscales to each contour set, and contours from another
    image are traced in that image's pixels before being mapped, so drawing
    them would otherwise move the view.
    """
    xlim, ylim = ax.get_xlim(), ax.get_ylim()
    data_lim = ax.dataLim.frozen()
    autoscale = ax.get_autoscalex_on(), ax.get_autoscaley_on()
    try:
        yield
    finally:
        ax.dataLim.set(data_lim)
        ax.set_xlim(xlim)
        ax.set_ylim(ylim)
        ax.set_autoscalex_on(autoscale[0])
        ax.set_autoscaley_on(autoscale[1])


def draw_mapped_contours(ax, data, mapping=None, step=1, offset=(0, 0), **contour_kwargs):
    """Contour ``data`` (rows = y) on ``ax`` without changing the view.

    Contours are traced every ``step`` pixels of ``data``; their vertices
    are passed through ``mapping`` (``data`` pixels to ``ax`` data
    coordinates, None for the same grid) and then shifted by ``-offset``
    (e.g. the corner of a cropped region). Returns the ContourSet.
    """
    rows = np.arange(0, data.shape[0], step)
    cols = np.arange(0, data.shape[1], step)
    with view_kept(ax):
        cs = ax.contour(cols, rows, data[::step, ::step], **contour_kwargs)
    shift = np.asarray(offset, dtype=float)
    for artist in contour_artists(cs):
        for path in artist.get_paths():
            if len(path.vertices):
                vertices = path.vertices
                if mapping is not None:
                    vertices = mapping(vertices)
                path.vertices = vertices - shift
    return cs
