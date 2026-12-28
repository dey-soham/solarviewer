"""
Which image of a folder was being taken at a time: what a tool asks the main
window for (tool_link.py). No Qt here; it waits for the disk or a server, so it
runs on a thread.

There can be thousands of images, and as a rule their names say enough
(:func:`by_names`). But the time in a name may leave out the fraction of the
second, or be the middle of the exposure or its end, where the header has the
beginning: so the headers of the image found and of those before and after it
are read, what they say is taken to hold for the images not read yet, too, and
it is looked for again, until its own header says that it is the one
(:meth:`Images.find`). Where the names do not do, all headers are read
(:func:`by_headers`).
"""

import math
import os
from datetime import datetime, timedelta
from typing import NamedTuple, Optional

import numpy as np

from ..processing.companions import NAMED, name_frequency, usual_step
from ..processing.image_meta import exposure_time, observation_time, plane_frequency
from ..processing.series_frames import shared_frequencies

# Images this close in time (s) count as taken together (e.g. one per frequency)
SAME_TIME = 1.0
FAR = 120  # s from the time asked for, or
FAR_STEPS = 5  # times as long as from one image to the next: one farther away is of another time
ROUNDED = 0.1  # s, as a header's time can be (WSClean writes tenths)
MOST_LOOKS = 20  # how often headers are read for one time
MOST_TRIED = 5  # headers, for one that has a time: that of a file that was cut short has none


class Found(NamedTuple):
    """The image of a time."""

    index: int  # among the images
    seconds: float  # between the beginning of its exposure and that time
    frequency: Optional[float]  # MHz
    span: Optional[tuple] = None  # where it is far from that time: the first and the last time of all images
    when: Optional[datetime] = None  # and that at which its own exposure began


def by_names(files, reference, headers):
    """The :class:`Images` ``files`` of a folder with the times and frequencies
    in their names (reading thousands of headers over SSH takes minutes); None
    if one has no time, or the headers of ``reference``, one of them, and of
    those near it have others. ``headers(files)`` is {file: header or None}."""
    times = [observation_time(None, path) for path in files]
    if not all(times):
        return None
    images = Images(files, times, [_frequency(path) for path in files])
    return images if images.agree(files.index(reference), headers) else None


def by_headers(files, headers, progress=None, superseded=lambda: False):
    """The :class:`Images` ``files`` of a folder with the times and frequencies
    in their headers, all of which are read, unless it is ``superseded()``: None."""
    read = headers(files, progress, superseded)
    if superseded():
        return None
    times = []
    for path in files:
        named, when = observation_time(None, path), observation_time(read.get(path))
        # (a name can have the time of something else)
        own = when is None or named and abs((named - when).total_seconds()) <= NAMED
        times.append(named if own else when)
    images = Images(files, times, [_frequency(path, read.get(path)) for path in files])
    images.note(range(len(files)), read)
    return images


def _frequency(path, header=None):
    """The frequency (MHz) of an image, or None: that in its name, else that in
    its ``header``, else its folder's."""
    return name_frequency(path) or _header_frequency(header) or name_frequency(os.path.dirname(path))


def _header_frequency(header):
    """Frequency (MHz) of an image from its header, or None: as in its title,
    that of the channel it shows."""
    frequency = plane_frequency(header)
    return None if frequency is None else frequency / 1e6


def _shared(times, freqs):
    """The ``freqs`` (MHz) of images of these ``times``, one number for one channel."""
    return [freq and freq / 1e6 for freq in shared_frequencies(times, [freq and freq * 1e6 for freq in freqs])]


def _around(place, order):
    """``place`` with the one before it and the one after it in the ``order``."""
    at = int(np.flatnonzero(order == place)[0])
    return order[max(at - 1, 0) : at + 2].tolist()


class Images:
    """The images ``files`` of a folder with their ``times`` (None: not known)
    and frequencies ``freqs`` (MHz), and what the headers read so far say.
    Several threads may look for images at once: each adds what it reads."""

    def __init__(self, files, times, freqs):
        self.files = files
        known = [when for when in times if when is not None]
        self._first, self._last = min(known, default=None), max(known, default=None)
        self._times = np.array([math.nan if when is None else self._seconds(when) for when in times])
        self._late = np.full(len(files), math.nan)  # s from the time in its header to its time here
        self._lasts = np.zeros(len(files))  # s, its exposure
        self._freqs = _shared(times, freqs)
        self._heard = set()  # the frequencies in the headers of images that have none here
        places = {}
        for place, freq in enumerate(self._freqs):
            if times[place] is not None:
                places.setdefault(freq, []).append(place)
        self._steps = {freq: usual_step(times[i] for i in of_it) or 0.0 for freq, of_it in places.items()}
        # frequency -> its images, in the order of time
        self._places = {freq: np.array(sorted(of_it, key=times.__getitem__)) for freq, of_it in places.items()}

    def _seconds(self, when):
        return (when - self._first).total_seconds()

    def note(self, places, headers):
        """Add what the ``headers`` ({file: header or None}) of the images at
        ``places`` say."""
        for i in places:
            header = headers.get(self.files[i])
            if header is None:
                continue
            if self._freqs[i] is None:
                self._heard.add(_header_frequency(header))
            when = observation_time(header)
            if when is not None and not math.isnan(self._times[i]):
                late = self._times[i] - self._seconds(when)
                # (where the time in the name is a later one, it is the middle of the exposure)
                self._lasts[i] = exposure_time(header) or max(2 * late, 0.0)
                self._late[i] = late  # (the last of them: from here on it counts as read, for other threads too)

    @property
    def lacks_frequencies(self):
        """Whether a header has a frequency that its image is here without, and
        there are others than that."""
        heard = list(self._heard)
        heard = set(_shared([None] * len(heard), heard))
        return any(heard) and len(heard) + len(self._places) > 2

    def agree(self, reference, headers):
        """Whether the times here are about those in the headers: by that of
        the image at ``reference`` or, if it has none, by one near it. Nor are
        they where several images have one time here and others in their headers:
        names can have that at which the whole observation began."""
        near = sorted(range(len(self.files)), key=lambda i: abs(i - reference))[:MOST_TRIED]
        first = [reference]
        if None in self._places:  # (the ones before and after it, too: are they of its frequency?)
            first = _around(reference, np.argsort(self._times, kind="stable"))
        alike = {}
        for i, named in enumerate(zip(self._times.tolist(), self._freqs)):
            alike.setdefault(named, []).append(i)
        most = max(alike.values(), key=len)
        some = [most[0], most[len(most) // 2], most[-1]] if len(most) > 1 else []  # (one may have been cut short)
        for asked in (list(dict.fromkeys(first + some)), near):
            self.note(asked, headers([self.files[i] for i in asked]))
            late = [self._late[i] for i in some if not math.isnan(self._late[i])]
            if late and max(late) - min(late) > SAME_TIME:
                return False
            late = [self._late[i] for i in near if not math.isnan(self._late[i])]
            if late:
                return abs(late[0]) <= NAMED
        return True

    def find(self, target, freq_mhz=None, headers=None, superseded=lambda: False):
        """The :class:`Found` image that was being taken at ``target``, or the
        nearest to it; None if no time is known, or it :attr:`lacks_frequencies`.
        Of the frequencies with an image about then it is of the one nearest
        ``freq_mhz``, if that is given. ``headers`` are read as for
        :func:`by_headers`; without that, or once it is ``superseded()``, it is
        the one by what is known already."""
        sure = np.full(len(self.files), headers is None)  # its header was read, or is not to be
        for looks in range(MOST_LOOKS + 1):  # (several can be of one second by their names)
            if not self._places or self.lacks_frequencies:
                return None
            known = np.abs(self._late) <= NAMED
            sure |= known
            if looks == MOST_LOOKS or superseded():
                sure[:] = True
            those = self._nearest(self._seconds(target), freq_mhz, known, sure)
            if not looks:  # (once it is not that one, all in one go: on a server each look is a way there and back)
                those = those[:1]
            unread = [i for one in those for i in _around(one.index, self._places[one.frequency]) if not sure[i]]
            if not unread:
                return those[0]
            sure[unread] = True
            self.note(unread, headers([self.files[i] for i in unread], None, superseded))

    def _nearest(self, target, freq_mhz, known, sure):
        """[:class:`Found`]: the last is the one :meth:`find` is after by the headers
        that are ``known`` now. Those before it are of frequencies nearer to
        ``freq_mhz`` that have none about then by these; but their own headers, not
        ``sure`` yet, may say that they have: a name can be out by as much."""
        best = {}  # frequency -> of its nearest image: s outside its exposure, s from its beginning, index, that beginning
        for freq, places in self._places.items():
            begun, lasts = self._taken(places, known)
            since = np.round(target - begun, 6)  # (to the microsecond, as the times are)
            off = np.maximum(-since, since - lasts)
            off[off <= ROUNDED] = 0.0
            near = np.flatnonzero(off == off.min())
            at = near[np.argmin(np.abs(since[near]))]
            best[freq] = float(off[at]), float(abs(since[at])), int(places[at]), float(begun[at])
        least, those = min(best.values())[0], []

        def order(freq):
            return (math.inf if freq is None else abs(freq - freq_mhz)) if freq_mhz else 0.0, best[freq]

        for freq in sorted(best, key=order):
            off, seconds, index, begun = best[freq]
            # (frequencies that take turns: within half a step, each has one of any time)
            about_then = off <= max(least + SAME_TIME, self._steps[freq] / 2)
            if about_then or off <= NAMED and not sure[index]:
                far = off > max(FAR, FAR_STEPS * self._steps[freq])
                apart = ((self._first, self._last), self._first + timedelta(seconds=begun)) if far else ()
                those.append(Found(index, seconds, freq, *apart))
            if about_then:
                break
        return those

    def _taken(self, places, known):
        """(when the exposures of the images at ``places`` began, how long they
        were), in seconds: by their headers and, where that is not ``known``, as
        in that of the image nearest in time for which it is, of the same
        frequency if there is one."""
        read = places[known[places]]
        if not len(read):
            read = np.flatnonzero(known)
            read = read[np.argsort(self._times[read], kind="stable")]
        if not len(read):
            return self._times[places], np.zeros(len(places))
        when = self._times[read]
        like = read[np.searchsorted((when[1:] + when[:-1]) / 2, self._times[places])]
        like = np.where(known[places], places, like)
        return self._times[places] - self._late[like], self._lasts[like]
