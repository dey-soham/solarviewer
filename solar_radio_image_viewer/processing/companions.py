"""
What belongs with an image: those of its time at the other frequencies, and
those before and after it, for a composite of them (composite.py).

They are looked for in the folder of the image or, if that is named for its
frequency, in the folders beside it that are too (final_images/FREQ_36.81MHz/):
on this computer (:data:`HERE`) or on a server (:class:`OnServer`, :class:`Away`).
:func:`look` reads the headers, those of a server only where the names do not say
enough, and gives an :class:`Around`, which says what can be made of the image and
with which files; :meth:`Around.at` is the same for the next image of the series,
as a rule without reading anything. They wait for the disk: call them on a
thread. No Qt here.
"""

import math
import os
import posixpath
import re
from bisect import bisect_left
from copy import copy
from datetime import timedelta
from functools import lru_cache
from typing import NamedTuple, Optional

from .fits_io import is_folder, named_as_fits
from .image_meta import file_signature, image_header, observation_time, plane_frequency, says_the_fraction
from .instruments import detect_instrument
from .series_frames import NOT_READ, Frame, Series, header_frame, read_frames

FREQUENCY = re.compile(r"(\d+(?:\.\d+)?)\s*MHz", re.IGNORECASE)
_NUMBER = re.compile(r"\d+(?:\.\d+)?")
# How far in time (seconds) an image of another series than that of the image on
# screen may be from it, or half the time between two of them if that is longer
NEAR = 600
# How far (seconds) the time in the name of an image may be from that in its header
# for the names of its series to do: they may have the middle of the exposure
NAMED = 60
# ... and by how much more for one frequency than for another: by the last digit of the names
ALIKE = timedelta(seconds=0.1)


# ------------------------------------------------------- folders and their files


def name_frequency(path):
    """Frequency (MHz) in a file name, e.g. "..._FREQ_36.81MHz.fits", or None."""
    match = FREQUENCY.search(os.path.basename(path))
    return float(match.group(1)) if match else None


def list_folder(folder):
    """[(name, path, is_dir)] of what is in the ``folder`` of this computer,
    nothing if it cannot be read."""
    try:
        with os.scandir(folder) as entries:
            return [(entry.name, entry.path, is_folder(entry)) for entry in entries]
    except OSError:
        return []


def frequency_folders(parent, listdir=list_folder):
    """[(MHz, folder)] of the folders in ``parent`` named for a frequency."""
    return [
        (name_frequency(name), path)
        for name, path, is_dir in listdir(parent)
        if is_dir and name_frequency(name) is not None
    ]


def images_in(folder, listdir=list_folder):
    """The images (FITS files, CASA images) in ``folder``, sorted."""
    return sorted(
        path
        for name, path, is_dir in listdir(folder)
        if (name.endswith(".image") if is_dir else named_as_fits(name))
    )


class Here:
    """The files of this computer."""

    path = os.path
    most = 2000  # headers are read of a large folder at first: of the files about the image
    thorough = True  # all of them then, if it is alone among those
    listdir = staticmethod(list_folder)

    def images(self, folders):
        """{folder: the images in it, sorted}."""
        return {folder: images_in(folder) for folder in folders}

    def changes(self, folders):
        """What is another once files came to the ``folders`` or went."""
        return tuple(map(_changed, folders))

    def frames(self, paths, cancelled=None):
        return read_frames(paths, cancelled=cancelled)

    def copies(self, paths, progress=None, cancelled=None):
        """The files to read for ``paths``."""
        return list(paths)


class OnServer:
    """The files of a server, by its RemoteFiles (remote/remote_files.py)."""

    path = posixpath
    most = 200  # (a header takes a few trips to the server, once)
    thorough = False

    def __init__(self, files):
        self.files = files
        self.listdir = files.listdir
        self._off = {}  # (folder, the names less their numbers, the frequency in them) -> as _off() has it

    def images(self, folders):
        listed = dict(zip(folders, self.files.listdirs(folders)))
        return {folder: images_in(folder, listed.get) for folder in folders}

    def changes(self, folders):
        return None  # (to ask takes as long as to list them)

    def frames(self, paths, cancelled=None):
        # (the header of a CASA image takes many trips: its name will do. Those of
        # the others took seconds at every step of a composite of many frequencies)
        frames = {path: _by_name(path) for path in paths if not named_as_fits(path)}
        frames.update(self._by_names([path for path in paths if path not in frames], cancelled))
        rest = [path for path in paths if frames.get(path) is None]
        for path, header in self.files.headers(rest, cancelled=cancelled).items():
            frames[path] = Frame(path, error=NOT_READ) if header is None else header_frame(path, header)
        return [frames[path] for path in paths]

    def _by_names(self, paths, cancelled):
        """{path: its Frame} of those FITS files of ``paths`` whose names do in the
        place of their headers. They say the frequency, and the time with the
        fraction of the second: which images belong together can depend on that. No
        two say the same. And the header of one of each frequency in a folder says
        how far off the names are: all alike, or some say something else."""
        named = {path: _by_name(path) for path in paths if says_the_fraction(path)}
        named = {path: frame for path, frame in named.items() if frame is not None}
        if len({(one.time, one.frequency) for one in named.values()}) < len(named):
            return {}
        kinds, asked = {}, {}
        for path, frame in named.items():
            kinds[path] = kind = posixpath.dirname(path), _kind(path), frame.frequency
            if kind not in self._off:
                asked.setdefault(kind, path)
        headers = self.files.headers(list(asked.values()), cancelled=cancelled) if asked else {}
        for kind, path in asked.items():
            if headers[path] is not None:
                self._off[kind] = _off(named[path], header_frame(path, headers[path]))
        off = {path: self._off[kind] for path, kind in kinds.items() if self._off.get(kind) is not None}
        late = [late for late, _frequency in off.values()]
        if late and max(late) - min(late) > ALIKE:
            return {}
        return {
            path: named[path]._replace(time=named[path].time - late, frequency=frequency)
            for path, (late, frequency) in off.items()
        }

    def copies(self, paths, progress=None, cancelled=None):
        """The same, fetched. Raises ValueError, in words for the user, if they
        do not come."""
        from ..remote.ssh_manager import ConnectionLost, SSHConnectionError  # (is there: files is of it)

        try:
            local = self.files.fetch(paths, progress=progress, cancelled=cancelled)
        except ConnectionLost as e:
            raise ValueError(str(e)) from e
        except (SSHConnectionError, OSError) as e:
            connection = self.files.connection
            if not connection.is_connected():
                raise ValueError(f"Not connected to {connection.connection_info}, where these images are") from e
            why = getattr(e, "strerror", None) or e
            raise ValueError(f"The images could not be fetched from {connection.connection_info}: {why}") from e
        return [local[path] for path in paths]


class Away:
    """The files of a server that there is no connection to: ``why`` nothing is
    known of them, which is raised by whatever asks."""

    path = posixpath
    most, thorough = OnServer.most, OnServer.thorough

    def __init__(self, why):
        self.why = why

    def _asked(self, *_args, **_how):
        raise ValueError(self.why)

    listdir = images = changes = frames = copies = _asked


HERE = Here()


def _by_name(path):
    """The Frame of the image ``path`` from its name and that of its folder,
    None if they do not say its time and its frequency."""
    when = observation_time(None, path)
    mhz = name_frequency(path) or name_frequency(os.path.dirname(path))
    return None if None in (when, mhz) else Frame(path, when, mhz * 1e6)


def _off(named, frame):
    """(How much later than in its header, the ``frame``, the time of an image is in
    its name, by which its Frame is ``named``: a timedelta, for that can be the
    middle of the exposure; its frequency, which the name may have rounded). None if
    the name is of another time or frequency; nor can that of a cube say which
    frequencies it has."""
    if frame.error or frame.time is None or frame.channels:
        return None
    if frame.frequency is not None and abs(named.frequency / frame.frequency - 1) > 0.01:
        return None
    late = named.time - frame.time
    return (late, frame.frequency or named.frequency) if abs(late.total_seconds()) <= NAMED else None


def _changed(folder):
    try:
        return os.stat(folder).st_mtime_ns
    except OSError:
        return None


# ------------------------------------------ the image of a time in another folder


def folders_beside(path, files=HERE):
    """[(MHz, folder)] of the folders of the frequencies there are beside that
    of the image ``path``, its own among them, the lowest first; [] if that is
    not named for its frequency, or alone. Only names are read, and of a server
    only those of the folders."""
    own = files.path.dirname(files.path.abspath(path))
    if name_frequency(own) is None:
        return []
    found = {name_frequency(own): own}
    for mhz, folder in frequency_folders(files.path.dirname(own), files.listdir):
        if mhz not in found and (not files.thorough or images_in(folder, files.listdir)):
            found[mhz] = folder
    return sorted(found.items()) if len(found) > 1 else []


def of_that_time(path, folder, files=HERE, cancelled=None):
    """The image in ``folder``, another one of :func:`folders_beside`, that was
    taken when the image ``path`` was, or the nearest to it in time; where the
    times are not known, the one that has its place by the names. None if there
    is none, or once ``cancelled()``."""
    path = files.path.abspath(path)
    own = files.path.dirname(path)
    groups = _groups(path, [(name_frequency(own), own), (name_frequency(folder), folder)], files)
    its = next(group for group in groups if path in group.paths)
    there = max((group for group in groups if group is not its), key=lambda group: len(group.paths), default=None)
    if there is None:
        return None
    place, count = its.paths.index(path), len(there.paths)
    nearest = _about(there, its, place, 1)[0]
    # (as a rule it is among the first few: all are read where none of those is of that time)
    for some in (8, 64, count):
        frames = files.frames([path, *_about(there, its, place, min(some, count))], cancelled)
        if cancelled is not None and cancelled():
            return None
        when, times = frames[0].time, {frame.path: frame.time for frame in frames[1:] if frame.time and not frame.error}
        if when is None or not times:
            continue
        nearest = min(times, key=lambda one: abs(times[one] - when))
        apart = usual_step(times.values())
        if apart is not None and abs((times[nearest] - when).total_seconds()) <= apart / 2:
            break
    return nearest


def usual_step(times):
    """The median of the seconds between ``times``, None for one time alone."""
    times = sorted(times)
    steps = sorted((b - a).total_seconds() for a, b in zip(times, times[1:]) if b > a)
    return steps[len(steps) // 2] if steps else None


# ------------------------------------------------------------- around an image


class Found(NamedTuple):
    """An image for a layer."""

    path: str
    frequency: Optional[float]  # Hz
    seconds: float  # its time less that of the image it was looked for around
    plane: int = 0  # of a cube


class _Group(NamedTuple):
    """The images of one frequency by the names of their folder or of the files,
    or all of a folder whose names do not say it."""

    frequency: Optional[float]  # MHz
    paths: list  # by their names, less the frequency in them: as a rule in time order
    names: list  # these names


class _Listing(NamedTuple):
    """The folders that are looked into, and what was in them."""

    folder: Optional[str]  # where the others were to be looked for, None: beside the image
    folders: list  # (MHz, folder)
    watched: tuple  # the one that has a folder for each frequency, in a list, and the list of these
    changes: list  # what files.changes() gave for each of the two, before they were listed
    groups: list  # of _Group


def look(path, files=HERE, folder=None, cancelled=None):
    """What there is :class:`Around` the image ``path`` of ``files``; None once
    ``cancelled()``. ``folder``: where the others are, if not beside the image."""
    path = files.path.abspath(path)
    beside, above = files.path.dirname(path), []
    if folder or name_frequency(beside) is not None:
        above = [folder or files.path.dirname(beside)]
    changes = [files.changes(above)]
    folders = [found for place in above for found in frequency_folders(place, files.listdir)]
    folders = folders or [(None, folder or beside)]
    if beside not in [place for _, place in folders]:  # (the images before and after it are still there)
        folders.append((name_frequency(beside), beside))
    places = [place for _, place in folders]
    changes.append(files.changes(places))
    listing = _Listing(folder, folders, (above, places), changes, _groups(path, folders, files))
    return _read(path, files, listing, cancelled)


def _groups(path, folders, files):
    """The images of the ``folders`` that may belong with ``path``: those named
    like it but for the numbers, where there are such (not the residuals, the
    other Stokes parameters, the converted copies), and at its own frequency
    those beside it alone."""
    own, groups, there = _kind(path), [], files.images([folder for _, folder in folders])
    for frequency, folder in folders:
        found = {}
        for image in there[folder]:
            found.setdefault(name_frequency(image) or frequency, []).append(image)
        for mhz, images in found.items():
            alike = [image for image in images if _kind(image) == own]
            if len(alike) > (mhz is None):
                images = alike
            named = sorted((FREQUENCY.sub("", os.path.basename(image)), image) for image in images)
            groups.append(_Group(mhz, [image for _, image in named], [name for name, _ in named]))
    if not any(path in group.paths for group in groups):  # (its name is not one of an image)
        groups.append(_Group(name_frequency(path), [path], [FREQUENCY.sub("", os.path.basename(path))]))
    its = next(group for group in groups if path in group.paths)
    return [group for group in groups if group is its or group.frequency is None or group.frequency != its.frequency]


def _kind(path):
    return _NUMBER.sub("#", os.path.basename(path))


def _read(path, files, listing, cancelled):
    """The :class:`Around` of ``path`` from the headers of what is in the
    ``listing``: of large folders those of the files about it, and then of all if
    it is alone."""
    groups = listing.groups
    whole = sum(len(group.paths) for group in groups) <= files.most
    own = next(group for group in groups if path in group.paths)
    place, count = own.paths.index(path), max(8, files.most // len(groups))
    for everything in (True,) if whole else (False, True):
        if everything:
            read = [group.paths for group in groups]
        else:
            read = [_about(group, own, place, count) for group in groups]
        asked = [(image, group.frequency) for group, images in zip(groups, read) for image in images]
        frames = files.frames([image for image, _ in asked], cancelled)
        if cancelled is not None and cancelled():
            return None
        named = [_named(frame, frequency) for frame, (_, frequency) in zip(frames, asked)]
        series = Series([known or frame for known, frame in zip(named, frames) if known or frame.path == path])
        around = Around(path, files, listing, series, None if everything else (place, count))
        if len(series.spectrum(around.index)) > 1 or not files.thorough:
            break
    return around


def _about(group, own, place, count):
    """``count`` of the images of ``group``: those about the ``place`` that the
    image looked around for has in its ``own``."""
    if group is not own:
        if _kind(group.names[0]) == _kind(own.names[place]):
            place = bisect_left(group.names, own.names[place])
        else:
            place = place * len(group.paths) // len(own.paths)
    start = max(0, min(place - count // 2, len(group.paths) - count))
    return group.paths[start : start + count]


def _named(frame, frequency):
    """A ``frame`` with what its header lacks, from the names: its folder's
    ``frequency`` (MHz), and the time of a file that cannot be read, which then
    has its place in the series and is said to be broken. None for what is no
    image."""
    if frame.frequency is None and frequency is not None:
        frame = frame._replace(frequency=frequency * 1e6)
    if frame.error:
        when = observation_time(None, frame.path)
        return None if when is None or frame.frequency is None else frame._replace(time=when)
    return frame


class Around:
    """The series an image is of, and what can be made of it there. It does not
    change: :meth:`at` gives another for another image."""

    def __init__(self, path, files, listing, series, part):
        self.path, self.files, self.series = path, files, series
        self.index = series.index_of(path)
        self._listing = listing
        self._part = part  # which files were read of a large folder: (about which, how many); None: all
        self._channels, self._plane, self._wavelengths = [], 0, None

    def at(self, path, cancelled=None):
        """The same around ``path``, the image that was stepped to. The folders
        are listed anew where files came or went, and more headers are read near
        the end of those that were; None once ``cancelled()``."""
        path, listing = self.files.path.abspath(path), self._listing
        if not self.up_to_date() or not any(path in group.paths for group in listing.groups):
            return look(path, self.files, listing.folder, cancelled)
        if self._ends_near(path) or self.series.index_of(path) is None:  # (the last: a file that is no image)
            return _read(path, self.files, listing, cancelled)
        return Around(path, self.files, listing, self.series, self._part)

    def beside(self, path):
        """The same, from what was read and without a look at the disk: None
        where that does not do."""
        path = self.files.path.abspath(path)
        if self.series.index_of(path) is None or self._ends_near(path):
            return None
        return Around(path, self.files, self._listing, self.series, self._part)

    def _ends_near(self, path):
        """Whether the headers that were read of a large folder end not far
        from the image ``path``."""
        if self._part is None:
            return False
        place, count = self._part
        its = next(group.paths.index(path) for group in self._listing.groups if path in group.paths)
        return abs(its - place) > count // 2 - 4

    def holds(self, path):
        """Whether the image ``path`` is of these: in one of their folders, and
        named like them."""
        path = self.files.path.abspath(path)
        if self.series.index_of(path) is not None:
            return True
        folder = self.files.path.dirname(path)
        return any(folder == place for _, place in self._listing.folders) and _kind(path) == _kind(self.path)

    @property
    def folder(self):
        """Where the others were looked for, None if beside the image."""
        return self._listing.folder

    @property
    def watched(self):
        """The folders where an image may come that belongs to these, or a
        folder of images at another frequency."""
        return list(dict.fromkeys(place for places in self._listing.watched for place in places))

    def up_to_date(self):
        """Whether its folders are as they were when they were listed (not asked
        of a server)."""
        return self._listing.changes == [self.files.changes(places) for places in self._listing.watched]

    @property
    def own(self):
        """The Frame of the image itself."""
        return self.series.frames[self.index]

    # --- all frequencies at its time

    def of_plane(self, planes, plane):
        """The same for the ``plane`` that is shown of the image, a cube of these
        ``planes`` (planes.Planes): the other channels of a cube that has
        several are the images of other frequencies."""
        same = copy(self)
        same._channels, same._plane = channels_of(self.path, planes, plane), plane
        return same

    def spectrum(self):
        """The images of its time as :class:`Found`, the lowest frequency first
        and itself among them: half the cadence away at most. Itself alone where
        nothing else is found."""
        return self._channels or [self._found(index) for index in self.series.spectrum(self.index)]

    @property
    def itself(self):
        """The one of :meth:`spectrum` that is the image itself."""
        return next((one for one in self._channels if one.plane == self._plane), None) or self._found(self.index)

    def why_alone(self):
        """Why :meth:`spectrum` has the image alone, "" if it does not."""
        if len(self.spectrum()) > 1:
            return ""
        if self.own.frequency is None:
            return "No frequency in its name or header"
        if len(self.series.frequencies) < 2:
            from .composite_rules import frequency_text  # (much is imported with it, and this module at the start)

            own = frequency_text(self.own.frequency)
            return f"The folder has one frequency, {own}, and no FREQ_…MHz folders beside it"
        if self.own.time is None:
            return "No time in its header to find the other frequencies by"
        return f"No image of another frequency within {self._near():.3g} s of this one"

    def by_time(self):
        """All its images by the time they belong to: for each time, in order,
        (the index in ``series`` of the image it is the time of, the indices
        of all that belong to it). They are the spectra of the images at the
        frequency of the image itself, and of those at others that belong to
        none of these: at times when it has no image."""
        series, own = self.series, self.series.frequency_of(self.index)
        order = series.times()
        first = [index for index in order if own is not None and series.frequency_of(index) == own]
        rest = [index for index in order if series.frequency_of(index) not in (None, own)]
        together, placed = {}, set()
        for index in (*first, *rest):
            if index not in placed:
                together[index] = [other for other in series.spectrum(index) if other not in placed]
                placed.update(together[index])
        return [(index, together[index]) for index in order if index in together]

    def _near(self):
        """How far in time an image of another may be (Series.spectrum's rule)."""
        series = self.series
        cadences = [series.cadence(frequency) for frequency in series.frequencies]
        own = series.cadence(series.frequency_of(self.index))
        return (own or min((cadence for cadence in cadences if cadence), default=1.0)) / 2

    # --- the other channels of its instrument

    def wavelengths(self, cancelled=None):
        """{the wavelength (Å): its image, a :class:`Found`} of the other
        channels of the instrument that took it (AIA at 171 Å), each the nearest
        in time and NEAR to it: of its folder, and of those beside it that are
        named alike (aia_171, aia_193)."""
        if self._wavelengths is None:
            own = self.own.frequency is None and self.own.time and self.files is HERE and _instrument(self.path)
            self._wavelengths = self._read_wavelengths(*own[0], cancelled) if own and own[0] else {}
        return self._wavelengths

    def _read_wavelengths(self, instrument, wavelength, cancelled):
        beside, found = os.path.dirname(self.path), {}
        parent, name = os.path.split(beside)
        folders = [beside]
        if str(wavelength) in name:
            alike = re.compile(re.escape(name).replace(str(wavelength), r"\d+"))
            folders += [path for other, path, is_dir in list_folder(parent) if is_dir and alike.fullmatch(other) and path != beside]
        place = images_in(beside)
        part = place.index(self.path) / len(place) if self.path in place else 0
        for folder in folders:
            images = images_in(folder)
            group = _Group(None, images, images)
            near = _about(group, group, round(part * len(images)), HERE.most // 2)
            nearest = {}  # (what tells the instruments apart, in few headers of the many)
            for frame in HERE.frames(near, cancelled):
                if frame.time is not None and not frame.error and frame.frequency is None:
                    seconds = (frame.time - self.own.time).total_seconds()
                    if abs(seconds) <= NEAR and abs(seconds) < abs(nearest.get(frame.origin, (math.inf,))[0]):
                        nearest[frame.origin] = seconds, frame.path
            for seconds, path in nearest.values():
                kind = _instrument(path)
                if kind and kind[0] and kind[0][0] == instrument and kind[0][1] != wavelength:
                    there = found.get(kind[0][1])
                    if there is None or abs(seconds) < abs(there.seconds):
                        found[kind[0][1]] = Found(path, None, seconds)
        return found

    # --- before and after it

    def times(self, step):
        """Three images at its frequency that are ``step`` apart, as
        :class:`Found` in time order: the one before it, itself and the one
        after it, or near the end of the series itself and two to one side; None
        where there are no such."""
        there = self._timed()
        if self.index not in there:
            return None
        at = there.index(self.index)
        for first in (at - step, at, at - 2 * step):
            if first >= 0 and first + 2 * step < len(there):
                return [self._found(there[first + n * step]) for n in range(3)]
        return None

    def why_no_times(self):
        """Why there are no :meth:`times` of it, "" if there are."""
        if self.own.time is None:
            return "No time in its header"
        others = len(self._timed()) - 1
        many = "only one" if others else "no"
        if others > 1:
            return ""
        if self.own.frequency is None:
            return f"The folder has {many} image like it at another time"
        return f"The folder has {many} other time at its frequency"

    def _timed(self):
        return [index for index in self._alike(self.own.frequency) if self.series.frames[index].time]

    def _alike(self, frequency):
        """The images at ``frequency`` in time order; for None those of the
        instrument that took the image itself."""
        series = self.series
        if frequency is not None:
            return series.times(frequency) or self._cubes_with(frequency)
        own = self.own.origin
        return [i for i in series.times() if series.frequency_of(i) is None and series.frames[i].origin == own]

    def _cubes_with(self, frequency):
        """The cubes that have a channel at ``frequency``, in time order: the
        series has them at that of their first."""
        for index, frame in enumerate(self.series.frames):
            if frame.channels and frame.channels[0] <= frequency <= frame.channels[1]:
                return self.series.times(self.series.frequency_of(index))
        return []

    def _found(self, index):
        frame, own = self.series.frames[index], self.own.time
        seconds = 0.0 if None in (frame.time, own) else (frame.time - own).total_seconds()
        return Found(frame.path, self.series.frequency_of(index), seconds)

    # --- for a composite that is stepped through the series

    def files_for(self, layers):
        """The image of each of the ``layers`` (composite.Layer) at the time of
        this one: of its frequency, ``offset`` seconds away; None where there is
        none within half the cadence. Channels of a cube are all in this one."""
        if of_channels(layers):
            return [self.path] * len(layers)
        found = [self._nearest(layer.frequency, layer.offset) for layer in layers]
        return [None if index is None else self.series.frames[index].path for index in found]

    def _nearest(self, frequency, offset):
        series, there = self.series, self._alike(frequency)
        if not offset:
            return next((index for index in series.spectrum(self.index) if index in there), None)
        if self.own.time is None:
            return None
        seconds, index = self._next_to(self.own.time + timedelta(seconds=offset), there)
        return index if seconds < (self._cadence(there) or 1.0) / 2 else None

    def _next_to(self, when, there):
        """(how many seconds from ``when``, which) of the images ``there`` is
        the nearest to it: (inf, None) without any."""
        frames = self.series.frames
        away = [(abs((frames[i].time - when).total_seconds()), i) for i in there if frames[i].time]
        return min(away, default=(math.inf, None))

    def _cadence(self, there):
        """The usual time between two of the images ``there``, in seconds."""
        return usual_step(self.series.frames[i].time for i in there if self.series.frames[i].time)

    def near(self, when, frequency):
        """The image at ``frequency`` for the composite of an image of another
        series, taken at ``when``: the nearest, NEAR to it at most, or half the
        time between two; None without one."""
        there = self._alike(frequency)
        seconds, index = self._next_to(when, there)
        return self.series.frames[index].path if seconds <= max(NEAR, (self._cadence(there) or 0) / 2) else None


def files_of(composite, around, progress=None, cancelled=None):
    """The files that ``composite`` shows at the time of the image ``around``
    which it is, as Composite.with_files takes them, those of a server fetched:
    of each layer the image within half the cadence, or of another series the
    one that is near to it, and of each picture the nearest of its kind, however
    far."""
    count, when, others = len(composite.layers), around.own.time, []
    files, fetched = [*around.files_for(composite.layers), *[None] * len(composite.pictures)], []
    for number, image in enumerate((*composite.layers, *composite.pictures)):
        if image.stays:
            files[number] = image.path
        elif number >= count or composite.kind == "channels":  # (which are pictures of instruments too)
            files[number] = nearest_like(image.path, when, cancelled, around.path if around.files is HERE else "")
        elif image.like and not (around.files is HERE and around.holds(image.like)):
            its = when and when + timedelta(seconds=image.offset)
            files[number] = _near(image, its, others, cancelled) if its else image.path
        elif files[number]:
            fetched.append(number)
    there = around.files.copies([files[number] for number in fetched], progress, cancelled)
    for number, copy_ in zip(fetched, there):
        files[number] = copy_
    return files


def own_image(composite, path):
    """Which image of the ``composite`` is that of ``path``: its number, the
    layers before the pictures, None for none of them."""
    images = composite.layers + composite.pictures
    return next((number for number, image in enumerate(images) if image.path == path), None)


def with_own(composite, own, path):
    """The ``composite`` of the image ``path`` that was gone to from its image
    number ``own`` (own_image). Where that was a picture the image is one too, of
    whatever wavelength it is: in the place of that of its kind (of the disk, or
    of the corona), or of the one before, and in a range of its own. Raises
    ValueError, in words, for an image that is of another kind than those, or
    that nothing belongs with. It may read headers: call it on a thread."""
    images, count = composite.layers + composite.pictures, len(composite.layers)
    if own is None or path in (image.path for image in images):
        return composite
    from .composite import pictures_of

    kind, layers = _kind_of_image(path), [layer.path for layer in composite.layers if layer.path]
    if kind == "radio" if own >= count else not layers or kind != _kind_of_image(layers[0]):
        raise ValueError("The image is not one of those it is made of")
    if own < count:
        return composite
    picture, pictures, held = pictures_of([path])[0], list(composite.pictures), composite.held
    alike = [n for n, one in enumerate(pictures) if (one.ring[0] is None) == (picture.ring[0] is None)]
    place = own - count if own - count in alike or not alike else alike[0]
    pictures[place] = picture._replace(shown=pictures[place].shown)
    if held:
        held = *held[: count + place], None, *held[count + place + 1 :]
    return composite._replace(pictures=tuple(pictures), held=held)


def _kind_of_image(path):
    """What the image ``path`` is to a composite: composite_sorting.kind_of."""
    from .composite_sorting import kind_of

    try:
        header = image_header(path)
    except Exception:  # (a CASA image)
        header = {}
    return kind_of(header, path, plane_frequency(header))


def _near(layer, when, others, cancelled):
    """The image of a ``layer`` of another series than that of the image taken
    at ``when``. ``others``: the Arounds of such series that are known, to which
    one is added."""
    around = next((one for one in others if one.holds(layer.like)), None)
    if around is None:
        around = look(layer.like, cancelled=cancelled)
        if around is None:
            return None  # (nobody waits for it)
        others.append(around)
    return around.near(when, layer.frequency)


def beside(composite, around, files, before):
    """The ``composite`` as that of the image ``around`` which it is from now on,
    another one of its own than ``before``: it has the same images, and those of
    another series than that are followed by what they are like. ``files``: those
    of its layers, where the image is."""
    if composite.kind == "channels":
        return composite
    now = next((layer.offset for layer, path in zip(composite.layers, files) if path == around.path), 0)
    layers = []
    for layer, path in zip(composite.layers, files):
        known = path or layer.like or before
        like = "" if around.holds(known) else known
        layers.append(layer._replace(like=like, stays=layer.stays and bool(like), offset=layer.offset - now))
    return composite._replace(layers=tuple(layers))


# --------------------------------------------------------------- planes of a cube


def channels_of(path, planes, plane):
    """The channels of the cube ``path`` at the time of its ``plane``, as
    :class:`Found`, the lowest frequency first; [] without several."""
    which = next((n for n, axis in enumerate(planes.axes) if axis.frequencies is not None), None)
    if which is None:
        return []
    place, found = planes.place(plane), []
    for at, frequency in enumerate(planes.axes[which].frequencies):
        place[which] = at
        found.append(Found(path, float(frequency), 0.0, planes.number(place)))
    return sorted(found, key=lambda one: one.frequency)


def of_channels(layers):
    """Whether these ``layers`` are channels of a cube, not each an image."""
    return len({layer.plane for layer in layers if not layer.like}) > 1


def on_plane(composite, planes, plane):
    """The ``composite`` at the ``plane`` that is shown of a cube of these
    ``planes``: its layers are the same plane of every image, or the channels at
    the time of that plane. Those of another series stay as they are."""
    channels = channels_of("", planes, plane) if of_channels(composite.layers) else []
    layers = []
    for layer in composite.layers:
        if layer.like:
            layers.append(layer)
            continue
        near = min(channels, key=lambda one: abs(one.frequency - layer.frequency)) if channels else None
        layers.append(layer._replace(plane=near.plane if near else plane))
    return composite._replace(layers=tuple(layers))


# ------------------------------------------------------------------- choosing


def spread(found, own, most):
    """At most ``most`` of the ``found`` (:class:`Found`, by frequency), spread
    evenly over the logarithm of their frequency, the image ``own`` always among
    them."""
    if len(found) <= most:
        return list(found)
    places = [math.log(one.frequency) for one in found]
    low, high = places[0], places[-1]
    picked = []
    for n in range(most):
        wanted = low + (high - low) * n / max(1, most - 1)
        free = (i for i in range(len(found)) if i not in picked)
        picked.append(min(free, key=lambda i: abs(places[i] - wanted)))
    own = found.index(own)
    if own not in picked:
        picked.remove(min(picked, key=lambda i: abs(places[i] - places[own])))
        picked.append(own)
    return [found[i] for i in sorted(picked)]


def nearest_like(path, when, cancelled=None, own=""):
    """The image nearest in time to ``when`` (UTC, naive) of those in the folder
    of ``path``, a picture of an instrument (AIA 171 Å), that are of the same
    instrument and wavelength, however far; ``path`` itself if none is nearer,
    and "" while there is none. ``own``, the image on screen, if that is one."""
    if not path:
        return ""
    path, kind = os.path.abspath(path), _instrument(path)
    if own and kind and _instrument(own) == kind:
        return own
    images = images_in(os.path.dirname(path))
    if path not in images or when is None:
        return path
    group = _Group(None, images, images)
    near = _about(group, group, images.index(path), HERE.most)
    found = _nearest_of(near, path, when, kind, cancelled)
    if len(near) < len(images) and found in (near[0], near[-1]):
        # (a part of a large folder was read, and it is at the end of that: then where the names have that time)
        named = [(abs(time - when), n) for n, image in enumerate(images) if (time := observation_time(None, image))]
        if named:
            near = _about(group, group, min(named)[1], HERE.most)
            found = _nearest_of([found, *near], path, when, kind, cancelled)
    return found


def _nearest_of(images, path, when, kind, cancelled):
    """The one of the ``images`` nearest to ``when`` that is of this ``kind``
    (_instrument), ``path`` if none is."""
    timed = [frame for frame in HERE.frames(images, cancelled) if frame.time is not None and not frame.error]
    for frame in sorted(timed, key=lambda frame: (abs(frame.time - when), frame.path != path)):
        if frame.path == path or _instrument(frame.path) == kind:
            return frame.path
    return path


def of_the_kind(path, images):
    """Those of the ``images`` that are of the same instrument and wavelength as ``path``:
    what ``nearest_like`` finds the nearest of."""
    kind = _instrument(path)
    return [image for image in images if _instrument(image) == kind]


def farthest(composite, around, cancelled=None):
    """How many seconds a layer, and a picture, of the ``composite`` get from the
    images of the series ``around`` it that they are shown with, at most. Of the
    pictures, each the nearest of its kind, the first and the last of those are
    asked: one that stays the same is not farther from any between them."""
    series = around.series
    when = [frame.time for frame in series.frames]
    own = [index for index in series.times(series.frequency_of(around.index)) if when[index] is not None]
    at = {layer.frequency for layer in composite.layers if layer.frequency and not (layer.like or layer.offset)}
    at = {min(series.frequencies, key=lambda known: abs(known - frequency)) for frequency in at if series.frequencies}
    layers = max(
        (abs((when[other] - when[index]).total_seconds())
         for index in own for other in series.spectrum(index) if series.frequency_of(other) in at), default=0.0,
    )
    pictures = 0.0
    for index in {*own[:1], *own[-1:]}:
        nearest = [
            picture.path if picture.stays else nearest_like(picture.path, when[index], cancelled)
            for picture in composite.pictures if picture.path
        ]
        for frame in HERE.frames(nearest, cancelled):
            if frame.time is not None:
                pictures = max(pictures, abs((frame.time - when[index]).total_seconds()))
    return layers, pictures


def _instrument(path):
    """What an image is of: which instrument took it at which wavelength, and
    the frequency of a radio image; None if that cannot be read."""
    try:
        return _read_instrument(path, file_signature(path))
    except Exception:
        return None


@lru_cache(maxsize=4096)
def _read_instrument(path, _signature):
    header = image_header(path)
    return detect_instrument(header, path), plane_frequency(header)
