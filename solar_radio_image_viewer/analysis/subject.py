"""
What Light curves and spectra measures: the images of the pane the user works
in, read as that pane reads them, the regions drawn there, and the line of its
time-distance map.
"""

from typing import NamedTuple, Optional
from weakref import WeakKeyDictionary

from ..core.marks import before_it_left
from ..processing.image_data import default_rms_box
from ..processing.image_meta import file_signature
from ..processing.planes import Plane
from ..processing.series import RegionSpec, Settings
from ..processing.stokes import uses_rms
from ..tools.distance_line import DistanceLine

CHANNELS = 1024  # of a cube, that a spectrum is made of at most


class Drawn(NamedTuple):
    """A region as it was drawn: its outline, in the pixels of an image. Or
    the line of a time-distance map: its points."""

    spec: object  # a RegionSpec, or ((x, y), ...)
    image: str  # the image it was drawn on
    # The copy of that image in other coordinates (Solar X/Y) whose pixels they
    # are, and its signature: another image's takes its place. None: the image's
    copy: Optional[tuple] = None
    plane: Optional[int] = None  # the plane it was drawn on, of a cube of times


class Region(NamedTuple):
    """A region of the pane, as the window has it."""

    key: object  # of the pane's own (tools/roi_stats.Region)
    name: str  # "Region 2"
    colour: int  # which of the palette's curve colours
    drawn: Drawn


class Traced(NamedTuple):
    """The line of a time-distance map, as the window has it."""

    drawn: Drawn
    width: int  # pixels across it that are taken together


class Subject(NamedTuple):
    """What there is to measure in a pane."""

    files: tuple = ()  # the images, or ...
    planes: int = 0  # ... the one cube of times whose planes they are, that many
    settings: Optional[Settings] = None
    regions: tuple = ()  # of Region
    selected: object = None  # the key of the one selected on the image
    line: Optional[Traced] = None
    unit: Optional[str] = None  # the unit the pane shows them in, if not their own
    plane: Optional[Plane] = None  # the one shown (processing/planes.py), of the images that are cubes
    # (which plane it is, its value in ``channels_in``) of each channel of a cube,
    # the lowest first; of very many only of every so many
    channels: tuple = ()
    channels_in: str = "Hz"  # or what wavelengths of light, and velocities, are in: "Å", "km/s"
    channel: int = 0  # which of them is shown, or is nearest to that
    channel_count: int = 0  # how many the cube has
    first_channel: str = ""  # the frequency of the first in the file: "100.00 MHz"
    differs: bool = False  # whether the pane shows a difference, which is not what is measured
    written: int = 0  # how often the files were written anew
    why: str = ""  # why it cannot be measured: "none", "server"

    @property
    def one_channel_in(self):
        """Of how many channels of the cube one is among the ``channels``."""
        return -(-self.channel_count // len(self.channels)) if self.channels else 1


class _Seen(NamedTuple):
    """A region when it was last looked at."""

    outline: RegionSpec
    carried: int  # how often the pane had moved its marks to other pixels
    drawn: Drawn
    colour: int
    changes: int  # how often the user had changed it


class Subjects:
    """Tells what there is to measure in a pane. Remembers of each region the
    image it was drawn on: the pane keeps it at the same pixels from image to
    image, or, going from one kind of view to another, at the same place on
    the sky; neither is another region."""

    def __init__(self):
        self._seen = WeakKeyDictionary()  # pane -> {key of a region: _Seen}
        self._cuts = WeakKeyDictionary()  # pane -> the Profile tool's cut it had
        self.takes_cuts = False  # a new cut of the Profile tool is the line of the map

    def of(self, pane):
        if pane is None or pane.current_image_data is None or not pane.source_path():
            return Subject(why="none")
        if pane._is_remote_mode:
            return Subject(why="server")
        files, growing = pane._file_list, pane.timeline.growing
        if growing:
            files = [path for path in files if path not in growing]
        files, planes = tuple(files) or (pane.source_path(),), 0
        if pane.planes().in_time:  # (gone through one after another, as on the timeline)
            files, planes = (pane.source_path(),), pane.plane_count
        unit = pane.converted_to()[1]
        selected = pane.selected_region.key if pane.selected_region is not None else None
        return Subject(
            files, planes, _settings_of(pane), self._regions_of(pane), selected, self._line_of(pane), unit,
            None if planes else pane.plane_shown(), differs=pane.difference is not None,
            written=pane.timeline.written, **_channels_of(pane),
        )

    def forget(self, pane, key):
        """The image the region ``key`` was drawn on is no longer known: it
        is drawn on the one the pane has when it is looked at next."""
        self._seen.get(pane, {}).pop(key, None)

    def _regions_of(self, pane):
        before, seen = self._seen.get(pane, {}), {}
        taken = {before[region.key].colour for region in pane.regions if region.key in before}
        regions = []
        for region in pane.regions:
            outline = RegionSpec(region.shape, tuple(region.corners), region.angle)
            known, left = before.get(region.key), region.away and before_it_left(region)
            if region.away and known is None and not left:
                continue  # (it is on none of the images it could be measured by)
            same = known is not None and known.changes == region.changes
            if same and (known.outline == outline or known.carried != pane.marks_moved) and not _of_others(known.drawn, pane):
                drawn, colour = known.drawn, known.colour
            else:
                colour = known.colour if known else next(i for i in range(len(taken) + 1) if i not in taken)
                if left:
                    was, image, _view = left
                    drawn = Drawn(RegionSpec(was.shape, tuple(was.corners), was.angle, carried=was.carried), image)
                else:
                    drawn = _drawn(outline._replace(carried=region.carried), pane)
            taken.add(colour)
            seen[region.key] = _Seen(outline, pane.marks_moved, drawn, colour, region.changes)
            regions.append(Region(region.key, region.name, colour, drawn))
        self._seen[pane] = seen
        return tuple(regions)

    def _line_of(self, pane):
        """The pane's line (a Traced), or None."""
        cut, line = pane._profile_cut, pane.distance_line
        if self.takes_cuts and cut is not None and cut["plotted"] and cut is not self._cuts.get(pane):
            if line is None or pane in self._cuts:  # (else it is older than the line, for all that is known)
                pane.remember_change("Line", line)
                line = DistanceLine([(cut["x1"], cut["y1"]), (cut["x2"], cut["y2"])], line.width if line is not None else 1)
                pane.distance_line = line
        if self.takes_cuts:
            self._cuts[pane] = cut
        if line is None:
            return None
        # Where it was drawn it still is after a step, or in another view: only
        # another resolution, which gives the image other pixels, has it begin anew
        if line.away and line.drawn is None:
            return None
        seen, size = line.points, pane.reading().target_size
        if (
            line.drawn is None or line.seen[1] != size or line.seen[0] != seen and line.seen[2] == pane.marks_moved
            or _of_others(line.drawn, pane) and not line.away
        ):
            line.drawn = _drawn(seen, pane)
        line.seen = seen, size, pane.marks_moved
        return Traced(line.drawn, line.width)

    @staticmethod
    def put_line(pane, points):
        """The pane's line is at ``points`` of the image shown now: that is
        where it is measured there, and no change to it."""
        line = pane.distance_line
        line.points = points
        line.seen = line.points, *line.seen[1:]


def _of_others(drawn, pane):
    """Whether it was ``drawn`` on none of the images of ``pane``, which go along
    with the Sun's rotation: at one place in their pixels it is one place on the
    Sun, that where it is on the image on screen."""
    return pane.timeline.turns_along and drawn.image != pane.source_path() and drawn.image not in pane._file_list


def _drawn(spec, pane):
    """``spec`` as it is drawn on the image ``pane`` shows (a Drawn)."""
    copy = (pane.imagename, file_signature(pane.imagename)) if pane.converted_to()[0] is not None else None
    return Drawn(spec, pane.source_path(), copy, pane.plane if pane.planes().in_time else None)


def _channels_of(pane):
    """What the Subject says of the channels of the pane's cube, at the place
    along its other axes that is shown: nothing of a cube of times, for there
    each is an image."""
    planes, apart = pane.planes(), 1
    if planes.in_time:
        return {}
    for axis, at in zip(planes.axes, planes.place(pane.plane)):
        if axis.kind == "Channel" and axis.quantity:
            values, first = axis.values.tolist(), pane.plane - at * apart
            found = sorted((value, first + step * apart) for step, value in enumerate(values))
            found = found[:: -(-len(found) // CHANNELS)]
            return {
                "channels": tuple((plane, value) for value, plane in found),
                "channels_in": axis.unit,
                "channel": min(range(len(found)), key=lambda one: abs(found[one][0] - values[at])),
                "channel_count": len(values),
                "first_channel": planes.frequency_text(0),
            }
        apart *= axis.size
    return {}


def _settings_of(pane):
    """How the pane reads its images; what makes no difference to them left
    as it usually is, so that changing it has nothing measured again."""
    reading, usual = pane.reading(), Settings()
    limited = uses_rms(reading.stokes)
    # (each image then has its own, whatever its size)
    box = tuple(reading.rms_box)
    if box == tuple(default_rms_box(pane.current_image_data.shape)):
        box = usual.rms_box
    return Settings(
        reading.stokes, reading.threshold if limited else usual.threshold, box,
        reading.sun_radius if limited else usual.sun_radius, reading.target_size,
        0 if pane.planes().in_time else pane.plane, pane.plane_count,
    )
