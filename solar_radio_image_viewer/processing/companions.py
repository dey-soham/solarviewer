"""
What belongs with an image: those of its time at the other frequencies, and
those before and after it, for a composite of them (composite.py).

They are looked for in the folder of the image or, if that is named for its
frequency, in the folders beside it that are too (final_images/FREQ_36.81MHz/):
on this computer (:data:`HERE`) or on a server (:class:`OnServer`, :class:`Away`).
:func:`look` reads the headers and gives an :class:`Around`, which says what can
be made of the image and with which files; :meth:`Around.at` is the same for the
next image of the series, as a rule without reading anything. They wait for the
disk: call them on a thread. No Qt here.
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

from .fits_io import named_as_fits
from .image_meta import file_signature, image_header, observation_time
from .instruments import detect_instrument
from .series_frames import NOT_READ, Frame, Series, header_frame, read_frames

_FREQUENCY = re.compile(r"(\d+(?:\.\d+)?)\s*MHz", re.IGNORECASE)
_NUMBER = re.compile(r"\d+(?:\.\d+)?")


# ------------------------------------------------------- folders and their files


def name_frequency(path):
    """Frequency (MHz) in a file name, e.g. "..._FREQ_36.81MHz.fits", or None."""
    match = _FREQUENCY.search(os.path.basename(path))
    return float(match.group(1)) if match else None


def list_folder(folder):
    """[(name, path, is_dir)] of what is in the ``folder`` of this computer,
    nothing if it cannot be read."""
    try:
        with os.scandir(folder) as entries:
            return [(entry.name, entry.path, entry.is_dir()) for entry in entries]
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
    most = 200  # (each header takes a trip to the server, once)
    thorough = False

    def __init__(self, files):
        self.files = files
        self.listdir = files.listdir

    def changes(self, folders):
        return None  # (to ask takes as long as to list them)

    def frames(self, paths, cancelled=None):
        # (the header of a CASA image takes many trips: its name will do)
        frames = {path: _by_name(path) for path in paths if not named_as_fits(path)}
        rest = [path for path in paths if frames.get(path) is None]
        for path, header in self.files.headers(rest, cancelled=cancelled).items():
            frames[path] = Frame(path, error=NOT_READ) if header is None else header_frame(path, header)
        return [frames[path] for path in paths]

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

    listdir = changes = frames = copies = _asked


HERE = Here()


def _by_name(path):
    """The Frame of the image ``path`` from its name and that of its folder,
    None if they do not say its time and its frequency."""
    when = observation_time(None, path)
    mhz = name_frequency(path) or name_frequency(os.path.dirname(path))
    return None if None in (when, mhz) else Frame(path, when, mhz * 1e6)


def _changed(folder):
    try:
        return os.stat(folder).st_mtime_ns
    except OSError:
        return None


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
    changes: object  # as files.changes() gave it
    groups: list  # of _Group


def look(path, files=HERE, folder=None, cancelled=None):
    """What there is :class:`Around` the image ``path`` of ``files``; None once
    ``cancelled()``. ``folder``: where the others are, if not beside the image."""
    path = files.path.abspath(path)
    beside, folders = files.path.dirname(path), []
    if folder or name_frequency(beside) is not None:
        folders = frequency_folders(folder or files.path.dirname(beside), files.listdir)
    folders = folders or [(None, folder or beside)]
    if beside not in [place for _, place in folders]:  # (the images before and after it are still there)
        folders.append((name_frequency(beside), beside))
    return _read(path, files, _list(path, files, folder, folders), cancelled)


def _list(path, files, folder, folders):
    """The :class:`_Listing` of the ``folders`` as they are now."""
    changes = files.changes([place for _, place in folders])
    return _Listing(folder, folders, changes, _groups(path, folders, files))


def _groups(path, folders, files):
    """The images of the ``folders`` that may belong with ``path``: those named
    like it but for the numbers, where there are such (not the residuals, the
    other Stokes parameters, the converted copies), and at its own frequency
    those beside it alone."""
    own, groups = _kind(path), []
    for frequency, folder in folders:
        found = {}
        for image in images_in(folder, files.listdir):
            found.setdefault(name_frequency(image) or frequency, []).append(image)
        for mhz, images in found.items():
            alike = [image for image in images if _kind(image) == own]
            if len(alike) > (mhz is None):
                images = alike
            named = sorted((_FREQUENCY.sub("", os.path.basename(image)), image) for image in images)
            groups.append(_Group(mhz, [image for _, image in named], [name for name, _ in named]))
    if not any(path in group.paths for group in groups):  # (its name is not one of an image)
        groups.append(_Group(name_frequency(path), [path], [_FREQUENCY.sub("", os.path.basename(path))]))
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
        self._channels, self._plane = [], 0

    def at(self, path, cancelled=None):
        """The same around ``path``, the image that was stepped to. The folders
        are listed anew where files came or went, and more headers are read near
        the end of those that were; None once ``cancelled()``."""
        path, listing = self.files.path.abspath(path), self._listing
        same = listing.changes == self.files.changes([place for _, place in listing.folders])
        found = [group.paths.index(path) for group in listing.groups if path in group.paths] if same else []
        if not found:
            return _read(path, self.files, _list(path, self.files, listing.folder, listing.folders), cancelled)
        if self._part is not None and abs(found[0] - self._part[0]) > self._part[1] // 2 - 4:
            return _read(path, self.files, listing, cancelled)
        return Around(path, self.files, listing, self.series, self._part)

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

    # --- before and after it

    def times(self, step):
        """The images ``step`` before it, itself and ``step`` after it at its
        frequency, as :class:`Found`; None without either."""
        before, after = (self.series.step_time(self.index, n) for n in (-step, step))
        if before is None or after is None:
            return None
        return [self._found(index) for index in (before, self.index, after)]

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
        series, frames = self.series, self.series.frames
        if frequency is None:  # (as the image itself, then, whose frequency nothing says)
            there = [i for i in series.times() if series.frequency_of(i) is None]
        else:
            there = series.times(frequency)
        if not offset:
            return next((index for index in series.spectrum(self.index) if index in there), None)
        if self.own.time is None:
            return None
        when = self.own.time + timedelta(seconds=offset)
        away = [(abs((frames[i].time - when).total_seconds()), i) for i in there if frames[i].time]
        seconds, index = min(away, default=(math.inf, None))
        cadence = None if frequency is None else series.cadence(frequency)
        return index if seconds < (cadence or 1.0) / 2 else None


def files_of(composite, around, progress=None, cancelled=None):
    """The files that ``composite`` shows at the time of the image ``around``
    which it is, as Composite.with_files takes them, those of a server fetched:
    of each layer the image within half the cadence, of each picture the nearest
    of its kind, however far."""
    when = around.own.time
    nearest = lambda images: [nearest_like(image.path, when, cancelled) for image in images]
    if composite.kind == "channels":  # (which are pictures of instruments too)
        layers = nearest(composite.layers)
    else:
        layers = around.files_for(composite.layers)
        there = [path for path in layers if path]
        copies = dict(zip(there, around.files.copies(there, progress, cancelled)))
        layers = [copies.get(path) for path in layers]
    return layers + nearest(composite.pictures)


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
    return len({layer.plane for layer in layers}) > 1


def on_plane(composite, planes, plane):
    """The ``composite`` at the ``plane`` that is shown of a cube of these
    ``planes``: its layers are the same plane of every image, or the channels at
    the time of that plane."""
    channels = channels_of("", planes, plane) if of_channels(composite.layers) else []
    layers = []
    for layer in composite.layers:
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


def nearest_like(path, when, cancelled=None):
    """The image nearest in time to ``when`` (UTC, naive) of those in the folder
    of ``path``, a picture of an instrument (AIA 171 Å), that are of the same
    instrument and wavelength, however far; ``path`` itself if none is nearer."""
    path = os.path.abspath(path)
    images = images_in(os.path.dirname(path))
    if path not in images or when is None:
        return path
    group = _Group(None, images, images)
    frames = HERE.frames(_about(group, group, images.index(path), HERE.most), cancelled)
    timed = [frame for frame in frames if frame.time is not None and not frame.error]
    kind = _instrument(path, file_signature(path))
    for frame in sorted(timed, key=lambda frame: abs(frame.time - when)):
        if frame.path == path or _instrument(frame.path, file_signature(frame.path)) == kind:
            return frame.path
    return path


@lru_cache(maxsize=4096)
def _instrument(path, _signature):
    """What instrument an image is of, and at which wavelength."""
    try:
        return detect_instrument(image_header(path), path)
    except Exception:
        return None
