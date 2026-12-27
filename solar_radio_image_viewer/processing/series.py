"""
A series of images: a folder with an image every few seconds, often at several
frequencies, and what is measured of all of them.

:func:`read_frames` reads what the headers say, a :class:`Series` says which
images follow one another in time and in frequency. :func:`measure_series`,
:func:`cut_series` and :func:`track_series` measure the images as the viewer
shows them, and :func:`difference` compares one with another::

    series = Series(read_frames(paths))
    one = [paths[i] for i in series.times(series.frequencies[0])]
    result = measure_series(one, Settings("I"), [None, region], ["max", "flux"])
    flux = curve(result, "flux", region=1)

Planes are indexed [x, y], and pixel ``i`` is centred on ``i``. Pixels are
always those of the images as they are read, after the downsampling
``Settings.target_size`` asks for: what the viewer has on screen.

The images are read in worker processes (``series_pool``) and only small
results come back. The functions wait for them: call them on a thread of their
own, not on the window's. What they are given to call (``on_result``,
``progress``, ``cancelled``) they call on that same thread.
"""

import os
import threading
from collections import OrderedDict
from operator import attrgetter
from typing import Callable, NamedTuple, Optional

import numpy as np

from .image_data import default_rms_box
from .image_meta import file_signature
from .line_cut import Line
from .regions import statistics
from .rms import noise_box
from .series_frames import (  # (Series, read_frame and read_frames are of this interface)
    LOST,
    MEASURE,
    NOT_READ,
    Frame,
    Series,  # noqa: F401
    pixel_sizes,  # noqa: F401
    read_frame,  # noqa: F401
    read_frames,  # noqa: F401
    remember_frame,
    same_places,  # noqa: F401
    same_size,  # noqa: F401
)
from .series_pool import series_pool
from .stokes import SUN_RADIUS_ARCMIN, planes_needed

# ---------------------------------------------------------------------------
# What is measured
# ---------------------------------------------------------------------------


class Settings(NamedTuple):
    """What the viewer would show of each image (see image_data.read_image)."""

    stokes: str = "I"  # a product of processing/stokes.py: "V", "Vfrac", "RR"...
    threshold: float = 10.0  # of the ratios, times the noise
    rms_box: Optional[tuple] = None  # (x1, x2, y1, y2), ends excluded; None: each image's own first box
    sun_radius: float = SUN_RADIUS_ARCMIN  # arcmin round the Sun the ratios are given in, 0: everywhere
    target_size: int = 0  # downsample to about this many pixels along the longer side, 0: not
    # Of cubes: the plane with this number (see planes.py), of images with
    # ``of_planes`` of them; of one with another number the first. None: of
    # any, and an image without this plane is not measured
    plane: int = 0
    of_planes: Optional[int] = None


class RegionSpec(NamedTuple):
    """A region with the geometry of a tools.roi_stats.Region, to send to a
    process. It holds the pixels whose middles are inside the outline or on it
    (processing/regions.py), as the viewer's Statistics tab has it."""

    shape: str  # "rect" or "ellipse"
    corners: tuple  # (x1, y1, x2, y2) of its box in pixels, before it is turned
    angle: float = 0.0  # degrees anticlockwise about its middle
    name: str = ""
    # Of one that came from another image: the box it was drawn with there, and
    # where that is in this one (each its middle x and y, width, height and
    # angle). The ``corners`` have it on the pixels here, up to half a one from
    # there and with some more or fewer of them: it is taken on from these two
    carried: tuple = ()


class Quantity(NamedTuple):
    """What can be measured of a region."""

    label: str  # as an axis or a menu names it
    # Of a series_measure.Measured: the value, or None where it is not known
    # (no function in SOURCE_QUANTITIES, which are found together)
    function: Optional[Callable]
    unit: Callable  # of the unit of the values (Row.unit): the unit of the quantity


def _statistic(name):
    return lambda measured: measured.statistics[name]


def _same(unit):
    return unit


def _in(unit):
    return lambda _values: unit


# In the order a menu lists them. Of the pixels a region holds that are not
# blank; the statistics are those of processing/regions.py, as the viewer's
# Statistics tab has them.
QUANTITIES = {
    "max": Quantity("Peak", attrgetter("maximum"), _same),
    "min": Quantity("Minimum", _statistic("Min"), _same),
    "mean": Quantity("Mean", _statistic("Mean"), _same),
    "median": Quantity("Median", attrgetter("median"), _same),
    "sum": Quantity("Sum", _statistic("Sum"), _same),
    "std": Quantity("Std dev", _statistic("Std dev"), _same),
    "rms": Quantity("RMS", _statistic("RMS"), _same),
    # From Jy/beam, K or Jy/pixel, with the beam and pixel size of each image
    "flux": Quantity("Flux density", attrgetter("flux"), _in("Jy")),
    # The RMS in the RMS box, or in the band the viewer takes when it is blank
    "noise": Quantity("Noise", attrgetter("noise"), _same),
    "snr": Quantity("Peak over noise", attrgetter("snr"), _in("")),
    # The pixel with the maximum
    "x_peak": Quantity("X of the peak", lambda measured: measured.peak_at[0], _in("px")),
    "y_peak": Quantity("Y of the peak", lambda measured: measured.peak_at[1], _in("px")),
    # Of the maximum
    "tb": Quantity("Peak brightness temperature", attrgetter("brightness"), _in("K")),
}

# What track_series finds of a source, in the order of a table's columns. Every
# place is in pixels of the image, and in Solar X/Y when the image has
# coordinates and a time (or is in Solar X/Y itself); the errors are of one
# standard deviation.
SOURCE_QUANTITIES = {
    "peak": Quantity("Peak", None, _same),  # the brightest pixel (of V: the strongest)
    "peak_x": Quantity("X of the peak", None, _in("px")),
    "peak_y": Quantity("Y of the peak", None, _in("px")),
    "peak_solar_x": Quantity("Solar X of the peak", None, _in("arcsec")),
    "peak_solar_y": Quantity("Solar Y of the peak", None, _in("arcsec")),
    # Of the pixels round the peak of at least half of it, each weighted by what it has above that half
    "centroid_x": Quantity("X of the centroid", None, _in("px")),
    "centroid_x_error": Quantity("Error of the centroid's X", None, _in("px")),
    "centroid_y": Quantity("Y of the centroid", None, _in("px")),
    "centroid_y_error": Quantity("Error of the centroid's Y", None, _in("px")),
    "centroid_solar_x": Quantity("Solar X of the centroid", None, _in("arcsec")),
    "centroid_solar_x_error": Quantity("Error of the centroid's Solar X", None, _in("arcsec")),
    "centroid_solar_y": Quantity("Solar Y of the centroid", None, _in("arcsec")),
    "centroid_solar_y_error": Quantity("Error of the centroid's Solar Y", None, _in("arcsec")),
    # Seen from the Sun's centre: how far, and in which direction (from solar
    # north through east)
    "centroid_distance": Quantity("Distance of the centroid from the Sun's centre", None, _in("arcsec")),
    "centroid_distance_error": Quantity("Error of the centroid's distance", None, _in("arcsec")),
    "centroid_position_angle": Quantity("Position angle of the centroid", None, _in("deg")),
    "centroid_position_angle_error": Quantity("Error of the centroid's position angle", None, _in("deg")),
    # A Gaussian on a sloping ground (processing/source_fit.py): its peak is
    # above that, which is ``fit_ground`` under its centre
    "fit_peak": Quantity("Peak of the Gaussian", None, _same),
    "fit_peak_error": Quantity("Error of the Gaussian's peak", None, _same),
    "fit_ground": Quantity("Ground under the Gaussian", None, _same),
    "fit_x": Quantity("X of the Gaussian", None, _in("px")),
    "fit_x_error": Quantity("Error of the Gaussian's X", None, _in("px")),
    "fit_y": Quantity("Y of the Gaussian", None, _in("px")),
    "fit_y_error": Quantity("Error of the Gaussian's Y", None, _in("px")),
    "fit_solar_x": Quantity("Solar X of the Gaussian", None, _in("arcsec")),
    "fit_solar_x_error": Quantity("Error of the Gaussian's Solar X", None, _in("arcsec")),
    "fit_solar_y": Quantity("Solar Y of the Gaussian", None, _in("arcsec")),
    "fit_solar_y_error": Quantity("Error of the Gaussian's Solar Y", None, _in("arcsec")),
    "fit_distance": Quantity("Distance of the Gaussian from the Sun's centre", None, _in("arcsec")),
    "fit_distance_error": Quantity("Error of the Gaussian's distance", None, _in("arcsec")),
    "fit_position_angle": Quantity("Position angle of the Gaussian", None, _in("deg")),
    "fit_position_angle_error": Quantity("Error of the Gaussian's position angle", None, _in("deg")),
    # Its size as seen, the beam in it: on the sky, with the position angle of
    # the major axis from north through east (from solar north in Solar X/Y)...
    "major": Quantity("FWHM, major axis", None, _in("arcsec")),
    "major_error": Quantity("Error of the major axis", None, _in("arcsec")),
    "minor": Quantity("FWHM, minor axis", None, _in("arcsec")),
    "minor_error": Quantity("Error of the minor axis", None, _in("arcsec")),
    "angle": Quantity("Position angle", None, _in("deg")),
    "angle_error": Quantity("Error of the position angle", None, _in("deg")),
    # ... without the beam, where the image has one: an axis is 0 when the
    # source is no wider than the beam there...
    "own_major": Quantity("FWHM without the beam, major axis", None, _in("arcsec")),
    "own_major_error": Quantity("Error of the major axis without the beam", None, _in("arcsec")),
    "own_minor": Quantity("FWHM without the beam, minor axis", None, _in("arcsec")),
    "own_minor_error": Quantity("Error of the minor axis without the beam", None, _in("arcsec")),
    "own_angle": Quantity("Position angle without the beam", None, _in("deg")),
    "own_angle_error": Quantity("Error of the position angle without the beam", None, _in("deg")),
    # ... and on the image, with its angle as a RegionSpec has it: from x
    "major_px": Quantity("FWHM on the image, major axis", None, _in("px")),
    "minor_px": Quantity("FWHM on the image, minor axis", None, _in("px")),
    "angle_px": Quantity("Angle on the image", None, _in("deg")),
    # How large the Sun looked to whoever took the image, to have a length in solar radii
    "sun_radius": Quantity("Radius of the Sun", None, _in("arcsec")),
}


# How a Row's note ends of a region, or a line, that another spacecraft cannot see
BEHIND = "behind the Sun, as seen from there"
# A Row's note of a source whose half-peak pixels are not all in its region
BEYOND = "The source goes on beyond the region: its centroid is that of the part inside"
# Of a place on the Sun in an image in RA/Dec. (Its horizontal parallax is 8.8 arcsec)
UNPLACED = (
    "The image does not say where its telescope was: the Sun is taken as seen from the Earth's centre, up to 9 arcsec off"
)


class Row(NamedTuple):
    """What was measured of one image of a series."""

    frame: Frame  # its header, as it was when the image was read; of a cube, for the plane measured
    values: object  # what the function that made the row says
    unit: str = ""  # of the image's values: stokes.product_unit
    # Where it was measured, in pixels of this image: the RegionSpecs (None for
    # the whole image, and for one BEHIND the Sun), or the points of the line
    placed: tuple = ()
    sun: Optional[tuple] = None  # the pixel (x, y) of the Sun's centre, where it was needed and is known
    kelvin: Optional[float] = None  # the brightness temperature (K) of 1 of its ``unit``, where that is known
    note: str = ""  # what to know about the values: "Not moved with the Sun: ..."
    error: str = ""  # why the image was not measured; no value is known then
    noise: Optional[float] = None  # of a line: the RMS in the image's RMS box, where that is known


# Where the Sun was is worked out for this many images at a time, by one
# process: the most of it is loading what does it
SUNS_AT_ONCE = 250
_SUNS_KEPT = 50_000
_suns = OrderedDict()  # file_signature -> coordinates.sun_seen.SunSeen, None where there is none
_lock = threading.Lock()


def measure_series(
    paths, settings, regions, quantities, *, reference=None, reference_plane=None, follow_sun=False, turning=(),
    workers=None, on_result=None, cancelled=None,
):
    """Measure ``quantities`` (names in QUANTITIES) of ``regions`` in every
    image of ``paths``, read as :class:`Settings` say. ``regions`` is a list of
    :class:`RegionSpec`, None in it for the whole image, or None for that
    alone. Each file is read once, whatever is measured of it.

    With ``follow_sun`` a region keeps its place on the Sun: it was drawn on
    the image ``reference`` (a path, one of ``paths`` or not; None: the first
    of them), of a cube on the plane ``reference_plane`` (None: that of the
    ``settings``), and moves with the Sun's centre from there, by whole pixels,
    so that it holds as many of them in each image. Where the pixels are of
    another size or the other way round, its outline is scaled and turned with
    them. In an image without coordinates or a time it stays at the same
    pixels, and the row's ``note`` says so. The Sun's own rotation is followed
    to those of ``paths`` that are ``turning`` alone: as on images that go along
    with it (series_frames.turned_between).

    ``on_result(index, row)`` is called with each :class:`Row` as it comes, in
    any order, with the index in ``paths``; ``cancelled()`` is asked often, and
    the rows not there when it says True have NOT_READ for ``error``.

    Returns a dict:

    - ``rows``: a :class:`Row` for each of ``paths``, in their order. Its
      ``values`` has a dict {quantity: value} for each region, in floats, None
      for what cannot be known: all of an image with an ``error``, statistics
      of blank pixels, the flux density of a ratio...
    - ``frames``: the :class:`Frame` of each row;
    - ``regions`` and ``quantities``, as tuples: what was asked for;
    - ``cancelled``: whether rows are missing.

    An unknown quantity or Stokes product raises ValueError before anything is
    read; an image that cannot be read or lacks the Stokes plane gives a row
    with an ``error``, and the others go on. A file that changes while it is
    read is read again, once.
    """
    regions = (None,) if regions is None else tuple(r and RegionSpec(*r) for r in regions)
    quantities = tuple(quantities)
    unknown = [name for name in quantities if name not in QUANTITIES]
    if unknown:
        raise ValueError(f"Unknown quantities: {', '.join(map(str, unknown))}")
    run = _Run(paths, settings, (reference, reference_plane), follow_sun, workers, cancelled, turning=turning)
    rows = run.rows(
        "regions", (regions, quantities), lambda: tuple(dict.fromkeys(quantities) for _ in regions), on_result
    )
    return _result(rows, regions=regions, quantities=quantities)


def cut_series(
    paths, settings, line, width=1, *, reference=None, reference_plane=None, follow_sun=False,
    workers=None, on_scale=None, on_result=None, cancelled=None,
):
    """The values along ``line`` in every image of ``paths``: a time-distance
    map. ``line`` is two or more points (x, y) in pixels of the image
    ``reference`` (None: the first of ``paths``), and is read a pixel apart, as
    the Profile tool reads it (processing/line_cut.py), each value the mean
    over ``width`` pixels across it, of those that are not blank.

    ``follow_sun``, ``on_result`` and ``cancelled`` are as for
    :func:`measure_series`; the line moves by fractions of a pixel, though,
    since the values are taken between the pixels in any case.

    Returns a dict:

    - ``values``: a float32 array [image, distance], in the order of ``paths``,
      NaN off an image, where it is blank and for an image that was not read;
    - ``distance``: how far each value is along the line from its first point,
      in ``distance_unit``: "arcsec", or "px" when the image ``reference``
      has no coordinates; and ``sun_radius``, the Sun's in that image in
      arcsec, or None where it is not known. ``on_scale(distance, unit,
      radius)`` is told these three before the first image is measured;
    - ``rows``: a :class:`Row` for each of ``paths``, whose ``values`` is its
      row of the array, with the ``noise`` of the image; ``frames``, the
      :class:`Frame` of each;
    - ``line`` and ``width``, as asked for, and ``cancelled``.

    A line of no length raises ValueError.
    """
    paths = list(paths)
    line = tuple((float(x), float(y)) for x, y in line)
    if len(line) < 2:
        raise ValueError("A line needs two different points")
    along = Line(line)
    if not along.along[-1] > 0:
        raise ValueError("A line needs two different points")
    width = max(1, int(width))
    table = np.full((len(paths), len(along.x)), np.nan, dtype=np.float32)

    def took(index, row):
        if not row.error:
            table[index] = row.values
        if on_result is not None:
            on_result(index, row._replace(values=table[index]))

    run = _Run(paths, settings, (reference, reference_plane), follow_sun, workers, cancelled, place=True)
    scale = (along.along, "px") if run.scales is None else (along.distance(*run.scales), "arcsec")
    if on_scale is not None:
        on_scale(*scale, run.sun_radius)
    rows = run.rows("line", (line, width), lambda: None, took)
    result = _result([row._replace(values=table[at]) for at, row in enumerate(rows)], line=line, width=width)
    result["values"] = table
    result["distance"], result["distance_unit"] = scale
    result["sun_radius"] = run.sun_radius
    return result


def track_series(
    paths, settings, region, *, reference=None, reference_plane=None, follow_sun=False,
    workers=None, on_result=None, cancelled=None,
):
    """Follow the source in ``region`` (a :class:`RegionSpec`, None for the
    whole image) through the images of ``paths``: its peak, its centroid and a
    Gaussian fitted to it, as SOURCE_QUANTITIES lists them.

    Where the image does not say where its telescope was, the ``note`` is
    UNPLACED: its Solar X/Y are less well known than their errors have it.
    A source stands out from the noise (source_fit.stands_out): where none does
    only the peak is known, and the row's ``note`` says so.
    The centroid is that of the pixels round the peak of at least half of it,
    each weighted by what it has above that half. If those go on beyond the
    region the ``note`` is BEYOND.
    The Gaussian is fitted to the pixels round the peak, on a ground that may
    slope as the disk under a source does; where the brightest pixel is but the
    flank of the disk, to the source that stands out from it
    (processing/source_fit.py). Its errors are those the noise gives, which is
    alike over the beam. Where no Gaussian fits (no source that stands out, or
    one wider than the region) its values are None and the ``note`` says
    so. Of what can be negative (Stokes Q, U and V, V/I...) the source is the
    negative one where that is the stronger, and its peak is negative.

    The other arguments are those of :func:`measure_series`, and so is what
    comes back: ``quantities`` are those of SOURCE_QUANTITIES, and there is one
    region.
    """
    regions = (region and RegionSpec(*region),)
    quantities = tuple(SOURCE_QUANTITIES)
    run = _Run(paths, settings, (reference, reference_plane), follow_sun, workers, cancelled, suns=True)
    rows = run.rows("source", regions, lambda: (dict.fromkeys(quantities),), on_result)
    return _result(rows, regions=regions, quantities=quantities)


def curve(result, quantity, region=0):
    """The ``quantity`` of one region through the images of what
    :func:`measure_series` or :func:`track_series` returned, as an array of
    floats, NaN where it is not known. ``region`` is its place in the list
    that was measured."""
    return np.array([row.values[region][quantity] for row in result["rows"]], dtype=float)


def _result(rows, **asked):
    return {
        "rows": rows,
        "frames": [row.frame for row in rows],
        **asked,
        "cancelled": any(row.error == NOT_READ for row in rows),
    }


class _Run:
    """One run over the images ``paths``: what its workers need to know.
    ``reference``: (its path, which plane of it), either None as the functions
    have it. ``place``: it is looked at even if the Sun is not followed;
    ``suns``: the Sun is looked for in each image even then."""

    def __init__(
        self, paths, settings, reference, follow_sun, workers, cancelled, place=False, suns=False, turning=()
    ):
        self.paths, self.turning = [os.fspath(path) for path in paths], set(map(os.fspath, turning))
        self.settings = Settings(*settings)
        planes_needed(self.settings.stokes)  # (raises ValueError for no product)
        self.how = {"workers": workers, "cancelled": cancelled, "since": series_pool.shutdowns}
        self.suns = suns or follow_sun
        # Where the Sun is in the reference, to move from, or why nothing moves
        self.start = "the image it was drawn on could not be read" if follow_sun else None
        self.scales = None  # arcsec per pixel of the reference, along x and y
        self.sun_radius = None  # arcsec, in the reference
        if not self.paths:
            return
        reference, plane = reference
        reference = self.paths[0] if reference is None else os.fspath(reference)
        shown = self.settings if plane is None else self.settings._replace(plane=plane)
        if self.suns:
            self._find_suns([reference, *self.paths] if follow_sun else self.paths)
        if follow_sun or place:
            for _at, found in self._run("look_at", [(reference, self._sun(reference))], shown):
                if found is not None:
                    start, self.scales, self.sun_radius = found
                    if follow_sun:
                        self.start = start

    def _run(self, name, items, *shared, **how):
        return series_pool.run(MEASURE, name, items, *shared, **self.how, **how)

    def _find_suns(self, paths):
        """Work out where the Sun was in those of ``paths`` it is not known of."""
        unknown = [path for path in dict.fromkeys(paths) if self._sun(path) is None]
        parts = [unknown[at : at + SUNS_AT_ONCE] for at in range(0, len(unknown), SUNS_AT_ONCE)]
        for _at, found in self._run("find_suns", parts, most=1):
            with _lock:
                _suns.update((signature, sun) for signature, sun in found or () if signature is not None)
                while len(_suns) > _SUNS_KEPT:
                    _suns.popitem(last=False)

    def _sun(self, path):
        """What is known of the Sun in the image ``path``, for the worker:
        (signature, SunSeen or None), or None."""
        signature = file_signature(path)
        with _lock:
            return (signature, _suns[signature]) if signature in _suns else None

    def rows(self, job, arguments, nothing, on_result):
        """The rows of all images, given to ``on_result`` as they come;
        ``nothing()`` is the values of an image that was not measured."""
        rows = [Row(Frame(path, error=NOT_READ), nothing(), error=NOT_READ) for path in self.paths]
        items = [(path, self._sun(path) if self.suns else None, path in self.turning) for path in self.paths]
        for at, found in self._run("measure_images", items, self.settings, self.start, self.suns, job, arguments):
            if found is None:
                rows[at] = Row(Frame(self.paths[at], error=LOST), nothing(), error=LOST)
            else:
                row, signature = found
                if not self.settings.plane:  # (else it is that of the plane)
                    remember_frame(signature, row.frame)
                rows[at] = row._replace(values=nothing()) if row.error else row
            if on_result is not None:
                on_result(at, rows[at])
        return rows


# ---------------------------------------------------------------------------
# One image against another
# ---------------------------------------------------------------------------


def difference(plane, reference, kind, floor=None):
    """``plane`` compared with ``reference``, both [x, y] and of one shape
    (else ValueError), as an array of floats:

    - "running" (against the image before) and "base" (against a fixed one):
      ``plane`` - ``reference``, in the unit they are in;
    - "ratio": ``plane`` / ``reference``, blank (NaN) where the reference is
      not above ``floor``, or 0. None is three times the noise of the
      reference: the RMS in the box a new image gets, or in the band the
      viewer takes when that is blank; 0 when it cannot be measured.

    Blank wherever either is blank (NaN or infinite). Neither is changed.
    """
    plane, reference = np.asarray(plane), np.asarray(reference)
    if plane.shape != reference.shape:
        raise ValueError(f"The images differ in size: {plane.shape} and {reference.shape}")
    if kind not in ("running", "base", "ratio"):
        raise ValueError(f"Unknown kind of difference: {kind}")
    blank = ~(np.isfinite(plane) & np.isfinite(reference))
    # (whole numbers have no NaN, and unsigned ones no negative difference)
    exact = np.result_type(plane, reference, np.float32)
    plane, reference = plane.astype(exact), reference.astype(exact)
    if kind == "ratio":
        if floor is None:
            box, _note = noise_box(reference, default_rms_box(reference.shape))
            if box is not None:
                floor = 3 * statistics(reference[box[0] : box[1], box[2] : box[3]])[0]["RMS"]
        blank |= ~(reference > (floor or 0)) | (reference == 0)
        found = np.divide(plane, reference, out=np.empty_like(plane), where=~blank)
    else:
        with np.errstate(invalid="ignore"):  # (infinity less infinity)
            found = plane - reference
    found[blank] = np.nan
    return found
