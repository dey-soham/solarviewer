"""
What the Time series window measures: the images of the pane the user works
in, read as that pane reads them, and the regions drawn there.
"""

from typing import NamedTuple, Optional
from weakref import WeakKeyDictionary

from ..processing.image_data import default_rms_box
from ..processing.image_meta import file_signature
from ..processing.planes import Plane
from ..processing.series import RegionSpec, Settings
from ..processing.stokes import uses_rms


CHANNELS = 256  # of a cube, that a spectrum is made of at most


class Drawn(NamedTuple):
    """A region as it was drawn: its outline, in the pixels of an image."""

    spec: RegionSpec
    image: str  # the image it was drawn on
    # The copy of that image in other coordinates (Solar X/Y) whose pixels they
    # are, and its signature: another image's takes its place. None: the image's
    copy: Optional[tuple] = None


class Region(NamedTuple):
    """A region of the pane, as the window has it."""

    key: object  # of the pane's own (tools/roi_stats.Region)
    name: str  # "Region 2"
    colour: int  # which of the palette's curve colours
    drawn: Drawn


class Subject(NamedTuple):
    """What there is to measure in a pane."""

    files: tuple = ()
    settings: Optional[Settings] = None
    regions: tuple = ()  # of Region
    selected: object = None  # the key of the one selected on the image
    unit: Optional[str] = None  # the unit the pane shows them in, if not their own
    plane: Optional[Plane] = None  # the one shown (processing/planes.py)
    channels: tuple = ()  # (which plane it is, Hz) of each channel of a cube, by frequency
    differs: bool = False  # whether the pane shows a difference, which is not what is measured
    written: int = 0  # how often the files were written anew
    why: str = ""  # why it cannot be measured: "none", "server"

    @property
    def channel(self):
        """Which of the ``channels`` is shown, or is nearest to that."""
        return min(range(len(self.channels)), key=lambda at: abs(self.channels[at][1] - self.plane.frequency))


class _Seen(NamedTuple):
    """A region when it was last looked at."""

    outline: RegionSpec
    carried: int  # how often the pane had moved its marks to other pixels
    drawn: Drawn
    colour: int


class Subjects:
    """Tells what there is to measure in a pane. Remembers of each region the
    image it was drawn on: the pane keeps it at the same pixels from image to
    image, or, going from one kind of view to another, at the same place on
    the sky; neither is another region."""

    def __init__(self):
        self._seen = WeakKeyDictionary()  # pane -> {key of a region: _Seen}

    def of(self, pane):
        if pane is None or pane.current_image_data is None or not pane.source_path():
            return Subject(why="none")
        if pane._is_remote_mode:
            return Subject(why="server")
        files, growing = pane._file_list, pane.timeline.growing
        if growing:
            files = [path for path in files if path not in growing]
        files = tuple(files) or (pane.source_path(),)
        unit = pane.converted_to()[1]
        selected = pane.selected_region.key if pane.selected_region is not None else None
        return Subject(
            files, _settings_of(pane), self._regions_of(pane), selected, unit, pane.plane_shown(), _channels_of(pane),
            pane.difference is not None, pane.timeline.written,
        )

    def forget(self, pane, key):
        """The image the region ``key`` was drawn on is no longer known: it
        is drawn on the one the pane has when it is looked at next."""
        self._seen.get(pane, {}).pop(key, None)

    def _regions_of(self, pane):
        before, seen = self._seen.get(pane, {}), {}
        taken = {before[region.key].colour for region in pane.regions if region.key in before}
        regions = []
        for number, region in enumerate(pane.regions, 1):
            outline = RegionSpec(region.shape, tuple(region.corners), region.angle)
            known = before.get(region.key)
            if known is not None and (known.outline == outline or known.carried != pane.marks_moved):
                drawn, colour = known.drawn, known.colour
            else:
                colour = known.colour if known else next(i for i in range(len(taken) + 1) if i not in taken)
                drawn = Drawn(outline, pane.source_path(), _copy_of(pane))
            taken.add(colour)
            seen[region.key] = _Seen(outline, pane.marks_moved, drawn, colour)
            regions.append(Region(region.key, f"Region {number}", colour, drawn))
        self._seen[pane] = seen
        return tuple(regions)


def _copy_of(pane):
    """The pane's image in other coordinates than its file's, as Drawn has it."""
    return (pane.imagename, file_signature(pane.imagename)) if pane.converted_to()[0] is not None else None


def _channels_of(pane):
    """(which plane it is, Hz) of each channel of the pane's cube, at the place
    along its other axes that is shown: by frequency, and of very many only
    every so many."""
    planes, apart = pane.planes(), 1
    for axis, at in zip(planes.axes, planes.place(pane.plane)):
        if axis.frequencies is not None:
            first = pane.plane - at * apart
            found = sorted((frequency, first + step * apart) for step, frequency in enumerate(axis.frequencies.tolist()))
            return tuple((plane, frequency) for frequency, plane in found[:: -(-len(found) // CHANNELS)])
        apart *= axis.size
    return ()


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
        reading.sun_radius if limited else usual.sun_radius, reading.target_size, pane.plane, pane.plane_count,
    )
