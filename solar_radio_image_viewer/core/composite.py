"""
A composite in a pane: the image it shows and others in one picture
(processing/composite.py), drawn in the axes of that image.

The pane keeps its one image. The cursor's readout, the statistics, the
regions, the fits and the exports of data are of that and nothing else, and
"One image" has it on screen as it was. ``set_composite`` is the only way to
change which images are with it and how they are drawn. When the pane goes to
another image of the series, or shows its own in another unit or sky frame, the
composite goes with it before the one drawing of that (``follow_composite``).
With the first picture under the colours of an image in RA/Dec the pane goes to
Solar X/Y, and back when the composite is closed.

The images are read, and what takes time is worked out, on a thread. The
button and the card are in core/composite_controls.py, the list of the images in
core/composite_layers.py, what is fetched for it in core/composite_pictures.py,
and what is written while its folder is followed in core/composite_following.py.
"""

import logging
import math
import os
import threading
import traceback
import weakref
from typing import NamedTuple, Optional

import numpy as np
from PyQt5.QtCore import QTimer
from PyQt5.QtGui import QImage

from ..processing.companions import HERE, Away, name_frequency
from ..ui.background import Cancelled, run_in_thread
from ..ui.errors import ITSELF_NEEDED
from ..ui.messages import THE_PICTURE, clear_fault, fault
from ..ui.saving import told_path
from ..utils.reasons import GONE, why_failed
from .session import pane_entry

logger = logging.getLogger(__name__)

KEY_EDGE_PT = 7  # between the key, or an image that has none beside it, and the canvas's edge
OVERVIEW_PIXELS = 512  # a side of the coarse picture round the view, for a pan
NO_COMPOSITE = "Stopped: no composite was made"
REST_MS = 300  # after the last turn of the wheel the whole figure is drawn

_panes = weakref.WeakSet()  # the panes that have a composite


class _Made(NamedTuple):
    """A composite worked out for the image of a pane."""

    composite: object
    images: list  # of its layers and pictures: composite_images.read_images
    drawing: object
    around: object  # the companions.Around of the image, None if it was not looked for
    path: str  # the image
    apart: Optional[tuple] = None  # companions.farthest of it, None: as it was


class _OtherSeries(Exception):
    """The image shown now has nothing to do with the composite."""


class _Following(NamedTuple):
    """How a composite is taken to another image: its own images are those there
    are of that one's time."""

    files: object  # where they are: companions.HERE, or an OnServer
    folder: Optional[str]  # in which folder, None: beside the image
    around: object = None  # the companions.Around of the series, if that is known
    before: Optional[str] = None  # the image it was made for, None if it is new
    stays: Optional[list] = None  # the other image is one of its own: it keeps these files of its layers


def _work_out(composite, held, place, picture, path, cube, time, following, series, stop):
    """On a thread: the ``composite`` as a :class:`_Made`, in the ranges ``held``
    if there are any, for the image ``path`` that lies at ``place`` and was taken
    at ``time``; None once ``stop()``. ``cube``: (its planes, the number of the
    one shown). ``following``: a :class:`_Following` to look for its images;
    None: they are those it names. ``series``: the companions.Around of the image,
    if one is known. ``picture`` is the (view, size) that will be drawn; without a
    view, the one it begins with."""
    from ..processing.companions import beside, farthest, files_of, look, on_plane, own_image, with_own
    from ..processing.composite import Drawing
    from ..processing.composite_images import read_images

    around, composite = None, composite._replace(held=held)
    if following is not None:
        files, folder, around, before, stays = following
        around = look(path, files, folder, stop) if around is None else around.at(path, stop)
        if around is None:
            return None
        if stays:
            composite = beside(composite, around, stays, before)
        elif before is not None and not around.holds(before) and not _in_one_folder(files, before, path):
            raise _OtherSeries()
        else:
            there = composite.with_files(files_of(composite, around, cancelled=stop))
            composite = with_own(there, own_image(composite, before), path)
    composite = on_plane(composite, *cube)
    images = read_images(composite, stop)
    if images is None or stop():
        return None
    drawing, composite = Drawing(composite, images, place, time), composite._replace(held=None)
    view, size = picture
    drawing.prepare(view or drawing.field(), size)
    series, new = around or series, following is None or following.before is None
    apart = farthest(composite, series, stop) if new and series is not None else None
    return _Made(composite, images, drawing, around, path, apart)


def _in_one_folder(files, path, other):
    """Whether two images, where these ``files`` are, are in one folder: those
    one comes past there (residuals beside the images) do not end a composite."""
    return files.path.dirname(path) == files.path.dirname(other)


def images_of(composite):
    """What is read for each layer and then for each picture of a composite."""
    layers = [(layer.path, layer.stokes, layer.plane) for layer in composite.layers]
    return layers + [(picture.path, picture.filter) for picture in composite.pictures]


def _files(composite):
    """The files of all its images."""
    return {image.path for image in (*composite.layers, *composite.pictures) if image.path}


def _in_the_same_ranges(composite, other):
    """Whether what differs between two composites leaves the ranges their
    images are drawn in as they are (Composite.held)."""

    def says(composite):
        layers = [layer._replace(path="", plane=0, colour="", shown=True) for layer in composite.layers]
        return composite.kind, composite.floor, composite.scale, layers, len(composite.pictures)

    return says(composite) == says(other)


def without_files(composite):
    """What stays of a ``composite`` from one image of a series to the next."""
    return composite._replace(
        layers=tuple(layer._replace(path="", plane=0) for layer in composite.layers),
        pictures=tuple(picture._replace(path="") for picture in composite.pictures),
    )


def _within(sentence):
    """A ``sentence`` as it goes on after a colon."""
    return sentence[:1].lower() + sentence[1:] if sentence[1:2].islower() else sentence


class CompositeMixin:
    """The composite of a pane.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_animate_view``, ``begin_range_preview``, ``_blit_preview``, ``_cached_csys``,
    ``_cached_csys_record``, ``_cached_fits_flag``, ``_cached_fits_header``,
    ``_cached_summary``, ``close_overview``, ``compact_plot``, ``compared``, ``_copy_in``,
    ``current_image_data``, ``_end_fetching``,
    ``_end_look``, ``end_range_preview``, ``figure``, ``_full_title``,
    ``edge_is_wanted``, ``_get_wcs_object``, ``image_plot``, ``_is_remote_mode``, ``say_edge``,
    ``_marks_carried``, ``_nav_axes``, ``offer_composites``,
    ``page``, ``passing``, ``plane``, ``planes``, ``plot_colorbar``,
    ``plot_from_controls``, ``plot_is_dark``, ``_plot_pending``, ``plot_settings``,
    ``_plots_put_off``, ``_range_preview``,
    ``_refresh_metadata_cache``, ``remember_view``, ``saved_as``, ``_server_connection``,
    ``_server_image``, ``show_beam_checkbox``,
    ``show_status_message``, ``show_view``, ``shown_name``, ``shown_place``,
    ``source_path``, ``_step_view``, ``timeline``,
    ``_title_and_time``, ``_title_time``, ``_update_beam_position``,
    ``_view_kind``, ``_view_shown``
    """

    composite = None  # the Composite, None where the image is shown alone
    composite_on = True  # it is on screen; False: "One image" is chosen
    composite_images = None  # its images, as they were read
    composite_around = None  # the companions.Around of the image
    composite_folder = None  # the folder its other images are looked for in, None: beside the image
    _composite_drawing = None  # its Drawing on the image shown, None while that has to be made
    _composite_at = None  # the path of the image its files belong to
    _composite_stays = False  # the pane goes to another image of its composite, which stays as it is
    _composite_server = None  # where images on a server are looked for
    _composite_note = ""  # why it is not on screen
    # What its images are drawn in while a movie goes on (Composite.held), () for each in its own
    composite_ranges = None
    _composite_stop = None  # an Event: nobody waits any more for what a thread works out
    _composite_view = None  # (the view before it as _sky_view() has it, the limits it began with)
    _view_carried = False  # those are of the image before, and the user had not moved the view of that
    _view_alone = None  # the limits of the image alone, put back into the view it had before (show_composite)
    _view_asked = None  # what of the sky the next image is to show, as _sky_view() has it, None: as ever
    _composite_turned = False  # the pane went to Solar X/Y with it
    _seen_before = None  # (the view of the composite, the shape of the image) while the image alone is shown whole
    _composite_seen = None, None  # the (view, size) of the picture drawn last
    _composite_key = None
    # (what it is of, the room it needed, its corner on the image: that of the next
    # image is there too; None for a file, where no other comes after it)
    _composite_room = None, (), None
    _composite_apart = 0, 0  # how many seconds its layers and its pictures get from the images of the series
    _composite_over = ()  # the artists of its contours, and of the limb
    _composite_marks = ()  # and those of the beams and the names on it
    _composite_turning = _composite_rest = None  # QTimers for its levels being turned through

    # ------------------------------------------------------- what is shown
    def shown_composite(self):
        """The Drawing that is on screen instead of the image, or over it
        (contours alone); None where the image is shown by itself."""
        return self._composite_drawing if self.composite_on else None

    def composite_is_on(self):
        """Whether the image is to be seen with its composite, which it may lack
        for once, and not alone."""
        return self.composite is not None and self.composite_on

    def painted_composite(self):
        """The same, but None for contours alone: the image is drawn under
        them as ever."""
        drawing = self.shown_composite()
        return drawing if drawing is not None and drawing.paints else None

    def facts_on_screen(self):
        """The composite_rules.Facts of the composite on screen: the pane's own
        or, while a series passes, that before it. None without one."""
        drawing = self.shown_composite()
        if drawing is None or self.passing is None:
            return drawing and drawing.facts
        return self.passing.picture.facts

    def composite_caption(self, whole=False):
        """What a tab says of the composite on screen: "13:26:21 · 8
        frequencies"; "" without one. ``whole``: as the header does, which has
        room for the frequency of three times, and for what is under them."""
        facts = self.facts_on_screen()
        if facts is None:
            return ""
        from ..processing.composite_words import tab_text

        return tab_text(facts, whole)

    def composite_note(self):
        """Why the composite is not on screen, "" if nothing kept it off."""
        return self._composite_note

    def why_not_drawn(self, path):
        """Why the composite on screen lacks the picture in the file ``path``, which it
        is made of; "" if it does not."""
        facts = self.facts_on_screen()
        pictures = zip(facts.composite.pictures, facts.pictures) if facts is not None else ()
        return next((_within(drawn.error) for picture, drawn in pictures if picture.path == path), "")

    # ------------------------------------------------------- changing it
    def set_composite(self, composite, around=None, anew=False):
        """Show ``composite``; None: the image by itself again. ``around``: the
        companions.Around of the image that it was made from, if it is new;
        ``anew``: its images may have been written since they were read. Returns
        whether it is shown: if the image has no coordinates, or the user
        cancels, all stays as it was, and the status bar says so."""
        if composite is None:
            self._close_composite()
            return True
        if self.current_image_data is None:
            return False
        if self.compared is not None:
            self.show_status_message(ITSELF_NEEDED)
            return False
        had = self.composite
        if had is None or not _in_the_same_ranges(composite, had):
            self.composite_ranges = None
        if composite.pictures and not (had and had.pictures) and self._view_kind()[0] == "radec":
            shown = self._turn_with(composite, around)
            if shown is not None:
                return shown
        server = around is not None and around.files is not HERE  # (whose images have to be fetched)
        try:
            made = None if server or anew else self._made_again(composite)
            if made is None:
                following = _Following(around.files, around.folder, around) if server else None
                made = self._worked_out(composite, following, around=around)
        except Cancelled:
            self.show_status_message(NO_COMPOSITE)
            return False
        except ValueError as e:
            fault(self, "The composite could not be made", str(e), about=THE_PICTURE)
            return False
        except Exception as e:
            logger.exception("A composite could not be made")
            fault(self, "The composite could not be made", e, detail=traceback.format_exc(), about=THE_PICTURE)
            return False
        if made is None or self.current_image_data is None or made.path != self.composite_files()[1]:
            return False  # (the pane was closed meanwhile, or went to another image)
        clear_fault(self, THE_PICTURE)
        self._end_turning()
        self._take_composite(made._replace(around=around or made.around))
        self.see_as_before()
        self.composite_on = True
        self.close_overview()
        if had is None or _files(composite) - _files(had) and self._untouched():
            self._begin_view()
        self.plot_from_controls()
        return self.composite is not None  # (the pane may have been closed while it was drawn)

    def _turn_with(self, composite, around):
        """The first picture comes under the colours of an image in RA/Dec: the
        pane goes to Solar X/Y with the new ``composite``, in one drawing.
        Returns whether that is shown; None where the image cannot be turned."""
        try:
            self._copy_in(("solar", self._view_kind()[1]), self.source_path())  # (which show_view then finds)
        except Cancelled:
            self.show_status_message(NO_COMPOSITE)
            return False
        except Exception as e:
            logger.info("The image stays in RA/Dec under its composite: %s", e)
            return None
        before, had, on = self._sky_view(), self.composite, self.composite_on
        its = self.composite_around, self.composite_folder, self._composite_at
        whole = (had is None or self._untouched()) and self._alone_on_page()
        self._end_turning()
        self.composite, self.composite_on, self._composite_drawing = composite, True, None
        self._composite_seen = None, self._composite_seen[1]
        if around is not None:
            self.composite_around, self.composite_folder = around, around.folder
        # (on a server its images have yet to be fetched)
        self._composite_at = self.composite_files()[1] if around is None or around.files is HERE else None
        _panes.add(self)
        self._show_turned("solar", whole)
        self._composite_turned = True
        if had is None or whole:
            self._composite_view = before if had is None else self._composite_view[0], self._limits()
        if self.shown_composite() is not None:
            self.close_overview()
            return True
        note = self._composite_note  # (cancelled, or it cannot be made)
        if had is None:
            self._close_composite()
        else:
            self.composite, self.composite_on, self._composite_note = had, on, ""
            self.composite_around, self.composite_folder, self._composite_at = its
            self._composite_turned = False
            self._show_turned("radec", whole=False)
        self.show_status_message(note[:1].upper() + note[1:])
        return False

    def _show_turned(self, frame, whole):
        """Show the image in another sky ``frame``, for its composite. ``whole``:
        in the view that begins with, not in that of the same part of the sky."""
        if whole:
            view = self._view_shown()
            (wide, tall) = view.shape
            self._step_view = view._replace(xlim=(-0.5, wide - 0.5), ylim=(-0.5, tall - 0.5), zoom=None)
        try:
            return self.show_view(frame=frame, quiet=True)
        finally:
            if whole:
                self._step_view = self._marks_carried = None

    def _made_again(self, composite):
        """``composite`` drawn with the images there are; None if it has
        others."""
        drawing = self._composite_drawing
        if drawing is None:
            return None
        there = dict(zip(images_of(self.composite), self.composite_images))
        if not there.keys() >= set(images_of(composite)):
            return None
        from ..processing.composite import Drawing

        images = [there[image] for image in images_of(composite)]
        drawing = Drawing(composite._replace(held=self.composite_ranges), images, drawing.place, drawing.facts.time)
        return _Made(composite, images, drawing, None, self._composite_at)

    def hold_composite(self, ranges):
        """The images of the composite are drawn in these ``ranges``
        (Composite.held) while a movie goes on in them, and with None each in
        its own again; (): each in its own, in a movie."""
        if ranges == self.composite_ranges:
            return
        self.composite_ranges = ranges
        made = self.composite and self._made_again(self.composite)
        if made:
            self._take_composite(made)
            self.plot_from_controls()

    def turn_composite(self, composite):
        """The levels of the composite are turned through with the wheel or the
        keys: ``composite`` is drawn at once as far as the picture and the
        contours go, and the whole figure when that rests."""
        self.composite_ranges = None
        made = self._made_again(composite)
        if made is None or self._plot_pending():
            self.set_composite(composite)
            return
        self._take_composite(made)
        if self._composite_rest is None:
            self._composite_turning = self._single_shot(0, self._draw_turned)
            self._composite_rest = self._single_shot(REST_MS, self._composite_rests)
        if not self._composite_rest.isActive() and self.begin_range_preview():
            # (what is off the image stays in the figure under it)
            *figure, above = self._range_preview
            off = self._composite_key.beside, self.image_plot.axes.title
            self._range_preview = *figure, [artist for artist in above if artist not in off]
        self._composite_rest.start()
        self._composite_turning.start()  # (of several turns that wait, the last one is drawn)

    def _single_shot(self, msec, slot):
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.setInterval(msec)
        timer.timeout.connect(slot)
        return timer

    def _draw_turned(self):
        """The picture and the contours as they are now, in the figure there is."""
        if getattr(self, "_range_preview", None) is None:
            return  # (it was drawn anew meanwhile)
        full, extent, background, above = self._range_preview
        others = [artist for artist in above if artist not in self._composite_over]
        for artist in self._composite_over:
            artist.remove()
        self.draw_composite_over(self.image_plot.axes)
        above = sorted([*others, *self._composite_over], key=lambda artist: artist.get_zorder())
        self._range_preview = full, extent, background, above
        self._blit_preview()

    def _composite_rests(self):
        self._end_turning()
        self.plot_from_controls()

    def _end_turning(self):
        """The levels rest, or something else is drawn."""
        for timer in (self._composite_turning, self._composite_rest):
            if timer is not None and timer.isActive():
                timer.stop()
        if self._composite_rest is not None:
            self.end_range_preview()

    def _worked_out(self, composite, following=None, view=None, around=None):
        """What :func:`_work_out` makes of ``composite``, the window drawing
        meanwhile; ``around`` the image, if it is not what the pane has. Raises
        Cancelled, and ValueError, saying why, if nothing can be put on the
        image."""
        place, path = self._place_of_axes(), self.composite_files()[1]
        self._end_composite_work()
        self._composite_stop = stop = threading.Event()
        size = self._composite_seen[1] or tuple(self.image_plot.axes.bbox.size if self.image_plot else (600, 600))
        count = len(composite.layers) + len(composite.pictures)
        try:
            return run_in_thread(
                self, f"Reading {count} images…", _work_out,
                composite, self.composite_ranges, place, (view, size), path, (self.planes(), self.plane),
                self._time_of_image(), following, around or self.composite_around, stop.is_set,
            )
        except Cancelled:
            stop.set()
            raise

    def _end_composite_work(self):
        """What a thread still works out is wanted no more."""
        if self._composite_stop is not None:
            self._composite_stop.set()

    def _take_composite(self, made):
        self.composite, self.composite_images, self._composite_drawing = made[:3]
        if made.around is not None:
            self.composite_around, self.composite_folder = made.around, made.around.folder
        if made.apart is not None:
            self._composite_apart = made.apart
        self._composite_at, self._composite_note = made.path, ""
        _panes.add(self)

    def forget_composite(self):
        """The pane has no composite from now on. What was read for it goes
        once no pane has one."""
        self._end_composite_work()
        self._end_look()
        self._end_fetching()
        if self.composite is None:
            return
        self._end_turning()
        self.composite = self.composite_images = self._composite_drawing = self.composite_folder = None
        self.composite_ranges, self._composite_apart = None, (0, 0)
        self.composite_on, self._composite_view, self._composite_note = True, None, ""
        self._view_carried, self._seen_before, self._view_alone = False, None, None
        self._composite_turned, self._composite_seen = False, (None, None)
        self._composite_room = None, (), None
        _panes.discard(self)
        if not _panes:
            from ..processing.composite_images import forget

            forget()

    def _close_composite(self):
        """The image by itself again, in the sky frame it had before the
        composite, and in the view too unless the user has moved that since."""
        if self.composite is None:
            return
        self.page.player.hold()  # (what passes is a composite)
        self.see_as_before()
        before = self._composite_view[0] if self._untouched() else None
        turned = self._composite_turned and self._view_kind()[0] == "solar"
        self.forget_composite()
        if turned:
            self._view_asked = before
            try:
                if self._show_turned("radec", whole=before is not None):
                    return
            finally:
                self._view_asked = None
        elif before is not None:
            self._see_again(before)
        self.plot_from_controls()

    def _see_again(self, view):
        """The ``view`` (of _sky_view()) that the image had before its composite."""
        ax, limits = self._nav_axes(), self._limits_of(view) or self._whole_image()
        ax.set_xlim(limits[0])
        ax.set_ylim(limits[1])
        if self.show_beam_checkbox.isChecked():
            self._update_beam_position(ax)  # (a quick redraw leaves the beam where it is)

    def show_composite(self, on, whole=False, view_too=False):
        """Have the composite on screen, or (``on`` False) the image alone, as
        it was: at the same place, for the two to be compared; ``whole`` where all of the
        composite was to be seen and the image is smaller than that; ``view_too`` in the
        view it had before the composite, unless the user has moved that since."""
        if self.composite is None or on == (self.shown_composite() is not None):
            return
        self.close_overview()
        self.page.player.stop()  # (what is then on screen is what it is made of)
        before = self._composite_view[0] if view_too and self._untouched() and self._alone_on_page() else None
        if not on:
            self._seen_before = self._see_image_whole() if whole else None
        self.composite_on = on
        if on:
            self._composite_note = ""
            if self._composite_drawing is None:  # (the pane went to the image with that alone)
                self.follow_composite()
            if self._view_alone is not None and self._view_alone == self._limits() and self.shown_composite() is not None:
                self._begin_view()
            self._view_alone = None
            self.see_as_before()
        elif before is not None:
            self._see_again(before)
            self._view_alone = self._limits()
        self.plot_from_controls()
        what = "Composite" if self.shown_composite() is not None else "One image"
        self.show_status_message(" · ".join(filter(None, (what, self._composite_note))))

    def _see_image_whole(self):
        """If all of the composite is to be seen, and the image would leave a part of
        that empty, the view is that of the whole image. Returns what it was, else None."""
        limits, field, whole = self._limits(), self.composite_field(), self._whole_image()
        if field is None or np.abs(np.subtract(limits, field)).max() > np.ptp(field) / 100:
            return None
        if not all(np.ptp(its) < np.ptp(seen) for its, seen in zip(whole, field)):
            return None
        self._nav_axes().set(xlim=whole[0], ylim=whole[1])
        return limits, self.current_image_data.shape[:2]

    def see_as_before(self):
        """The view is that of the composite again, if that of the image alone took its
        place and the user has not moved it since."""
        before, self._seen_before = self._seen_before, None
        if before is None or self._nav_axes() is None or before[1] != self.current_image_data.shape[:2]:
            return
        if self._limits() == self._whole_image():
            self._nav_axes().set(xlim=before[0][0], ylim=before[0][1])

    def composite_or_image(self):
        """The key C: the composite, or the image alone; without a composite,
        what can be made of the image."""
        if self.composite is None:
            self.offer_composites()
        else:
            self.show_composite(self.shown_composite() is None)

    # ------------------------------------------------- following the image
    def steps_in_time(self):
        """Whether a step from file to file goes to another time, along the
        timeline: beside a composite, of this pane or of one that steps with it,
        which has the files of the same time at other frequencies already, and
        would be another picture over an image of another wavelength."""
        timeline, together = self.timeline, self.page.sync.stepping_with(self) if self.page is not None else ()
        on = any(pane.composite_is_on() for pane in (self, *together))
        if self._is_remote_mode:  # (of the files of a server the timeline does not know the frequencies)
            return on and self._server_image is not None and name_frequency(self._server_image.path) is not None
        return on and timeline.of_one_kind and timeline.place_on_screen() >= 0

    def is_in_time(self, path):
        """Whether such a step may go to the file ``path`` of the pane's list."""
        if self._is_remote_mode:
            return name_frequency(path) == name_frequency(self._server_image.path)
        return self.timeline.place(path) >= 0

    def follow_composite(self):
        """The pane has another image, or its own in another way (converted, in
        larger pixels, another Stokes product), to be drawn next: the composite
        is worked out for it. One of another series ends it, unless it is in the
        same folder: then the composite is of its like or, if there are none,
        there again at the next image that belongs to it."""
        if self.composite is None:
            return
        self._view_carried = self._view_carried or self._untouched()
        self._composite_note, self._composite_drawing = "", None
        files, path = self.composite_files()
        around = self.composite_around
        if around is not None and around.files is not files:
            around = None
        other, stays = path != self._composite_at, self.layer_files() if self._composite_stays else None
        if other and around is not None and not around.holds(path):
            if not stays and not _in_one_folder(files, self._composite_at, path):
                self.forget_composite()
                return
            around = None  # (that other image is of another series)
        if self.compared is not None:
            self._composite_note = "a difference has no composite: D shows the image, and its composite with it"
        if not self.composite_on or self._composite_note:
            return  # (it is made when it is to be seen)
        gone = any(not layer.path and not layer.source for layer in self.composite.layers)
        gone = gone and not isinstance(files, Away)
        following = None
        if other or gone:
            folder = None if stays and around is None else self.composite_folder
            before = self._composite_at if other else None
            following = _Following(files, folder, around, before, stays)
        try:
            with self._plots_put_off():
                made = self._worked_out(self.composite, following, self._composite_seen[0])
        except _OtherSeries:
            self.forget_composite()
        except Cancelled:
            self.composite_on = False
            self._composite_note = "its composite was stopped: C makes it"
        except ValueError as e:
            self._composite_note = f"no composite: {_within(str(e))}"
        except Exception as e:
            logger.exception("The composite could not follow the image")
            self._composite_note = f"no composite: {why_failed(e)}"
        else:
            if made is not None:
                self._take_composite(made)

    def composite_files(self):
        """(where the images of its series are: companions.HERE, OnServer, or
        Away while its server is not connected; the path there) of the image
        shown."""
        from ..processing.companions import OnServer

        if not self._is_remote_mode:
            return HERE, os.path.abspath(self.source_path())
        connection = self._server_connection()
        if connection is None:
            return Away(self._why_away()), self._server_image.path
        if self._composite_server is None or self._composite_server.files.connection is not connection:
            from ..remote.remote_files import RemoteFiles

            self.leave_composite_server()
            self._composite_server = OnServer(RemoteFiles(connection, self.window().remote_cache))
        return self._composite_server, self._server_image.path

    def leave_composite_server(self):
        """The pane is closed, or on another server."""
        if self._composite_server is not None:
            self._composite_server.files.close()
            self._composite_server = None

    def layer_files(self):
        """The files of the composite's layers where the pane's own is: those on
        the server, not their copies here."""
        layers = self.composite.layers
        if self._is_remote_mode and self.composite_around is not None:
            there = self.composite_around.files_for(layers)
            return [layer.path if layer.like else path for layer, path in zip(layers, there)]
        return [layer.path for layer in layers]

    def _place_of_axes(self):
        """The layer_geometry.Place of the image shown, of which the axes are."""
        self._refresh_metadata_cache()
        self._get_wcs_object(
            self._cached_fits_flag, self._cached_fits_header or {}, self._cached_csys, self._cached_summary
        )
        return self.shown_place()

    def _time_of_image(self):
        """When the image shown was taken (UTC, naive), None if it does not
        say."""
        from ..processing.image_meta import header_time, record_time, utc_time

        if self._cached_fits_flag:
            return utc_time(header_time(self._cached_fits_header))
        return record_time(self._cached_csys_record)

    def own_name(self):
        """What the image shown is, whatever is on screen with it, or taken away
        from it: "110.74 MHz", "SDO AIA 171 Å", else the name of its file."""
        self._refresh_metadata_cache()
        title, time = self._title_and_time(
            self._cached_fits_flag, self._cached_fits_header or {}, self._cached_csys_record or {},
            self.shown_name(), self.planes(), self.plane, self.saved_as,
        )
        return title.removeprefix(self._title_time(time)).removeprefix(" · ") if time else title

    # ---------------------------------------------------------- the drawing
    def paint_composite(self, image):
        """Have ``image``, the AxesImage of a new drawing, show the picture of
        the composite while there is one."""
        self._composite_key, self._composite_over, self._composite_marks = None, (), ()  # (gone with the last drawing)
        if self.shown_composite() is not None:
            from ..processing.composite_look import draw_as

            draw_as(image, self.painted_composite)

    def composite_field(self):
        """((x0, x1), (y0, y1)): the view the picture of a composite begins
        with, and Reset goes back to; None: the whole image."""
        drawing = self.painted_composite()
        field = drawing and drawing.field()
        return field and (field[:2], field[2:])

    def show_sun_and_sources(self):
        """The view goes to what a composite of the image would begin with: the Sun's
        disk, and the sources of the image."""
        from ..processing.composite import field_of
        from ..processing.composite_images import LayerImage
        from ..processing.resampling import Pyramid

        try:
            place = self._place_of_axes()
            field = field_of([LayerImage(("",), "", Pyramid(self.current_image_data.T), place)], place)
        except ValueError as e:
            logger.info("The view stays as it is: %s", e)
            return
        self.remember_view()
        self._animate_view(self._nav_axes(), field[:2], field[2:])

    def _limits(self):
        """(xlim, ylim) of the view now, None without an image."""
        ax = self._nav_axes()
        return ax and (ax.get_xlim(), ax.get_ylim())

    def _whole_image(self):
        """The same of all of the image."""
        return tuple((-0.5, size - 0.5) for size in self.current_image_data.shape[:2])

    def _sky_view(self):
        """What of the sky is seen now: (the Place of the image, its limits),
        with None for those of the whole image."""
        limits, whole = self._limits(), self._whole_image()
        return self._place_of_axes(), limits if np.abs(np.subtract(limits, whole)).max() > 0.01 else None

    def _limits_of(self, view):
        """The limits that show in the image there is now what the ``view``
        (of _sky_view()) shows: the same middle, and as much round it. None for
        the whole image, and where it has none of that."""
        from ..processing.layer_geometry import onto

        place, limits = view
        if limits is None:
            return None
        (x0, x1), (y0, y1) = limits
        x, y = (x0 + x1) / 2, (y0 + y1) / 2
        try:
            xs, ys = onto(place, self._place_of_axes(), np.array([x, x + 1, x]), np.array([y, y, y + 1]))
        except ValueError as e:
            logger.info("The view is not kept: %s", e)
            return None
        size = math.sqrt(abs((xs[1] - xs[0]) * (ys[2] - ys[0]) - (xs[2] - xs[0]) * (ys[1] - ys[0])))
        if not (np.isfinite([*xs, *ys]).all() and size):
            return None
        wide, tall = size * (x1 - x0) / 2, size * (y1 - y0) / 2
        return (float(xs[0]) - wide, float(xs[0]) + wide), (float(ys[0]) - tall, float(ys[0]) + tall)

    def limits_asked(self):
        """The view the image that is to be drawn now has to be seen in, as it is
        one of the same composite as the last, or alone again; None: as ever."""
        return self._limits_of(self._view_asked) if self._view_asked is not None else None

    def marks_asked(self):
        """Where what is marked on the image before lies on the one that is to be
        drawn now, another of the same composite: as sky_view.marks_map has it.
        None: as ever."""
        if not self._composite_stays:
            return None
        from ..processing.layer_geometry import onto

        before, now = self._view_asked[0], self._place_of_axes()
        return None if before == now else lambda xs, ys: onto(before, now, xs, ys)

    def _alone_on_page(self):
        """On a page of several panes they all keep the view they have together."""
        return self.page is None or len(self.page.panes) < 2

    def _untouched(self):
        """Whether the view is the one that the composite began with."""
        return self._composite_view is not None and self._limits() == self._composite_view[1]

    def _note_view(self):
        """The view is still that one, in the pixels there are now."""
        self._composite_view = self._composite_view[0], self._limits()

    def _begin_view(self):
        """A composite is seen whole at first, and again when images come to it
        unless the user has moved the view since. (Contours alone begin with
        the view of the image, which is noted for what may come after them.)"""
        if not self._alone_on_page():
            return
        ax, before = self._nav_axes(), self._composite_view[0] if self._composite_view else self._sky_view()
        field = self.composite_field()
        if field is not None:
            ax.set_xlim(field[0])
            ax.set_ylim(field[1])
        self._composite_view = before, self._limits()

    def whole_extent(self):
        """(x0, x1, y0, y1) of all there is to see: of the image, and of a
        composite all that is in it."""
        left, right, bottom, top = self.image_plot.get_extent()
        drawing = self.painted_composite()
        whole = drawing and drawing.extent()
        if not whole:
            return left, right, bottom, top
        return min(left, whole[0]), max(right, whole[1]), min(bottom, whole[2]), max(top, whole[3])

    def composite_title(self, own, time, picture=None):
        """The title of what is on screen: of the composite, over what the
        image's ``own`` title says it is where that is seen; its ``time`` is the
        image's. ``picture``: that of another image of the series, which passes
        before the pane's own."""
        from ..processing.companions import of_channels
        from ..processing.composite_words import title

        shown = self.shown_composite() if picture is None else picture
        planes, at = (self.planes(), self.plane) if picture is None else (picture.planes, picture.plane)
        facts, when = shown.facts, self._title_time(time) if time else ""
        over = "" if facts.paints else own.removeprefix(when).removeprefix(" · ")
        if facts.composite.kind == "times":  # (whose title has its times)
            return title(facts, over)
        products = {layer.stokes for layer in facts.composite.layers}
        what = title(facts._replace(time=None), over)
        if len(products) == 1 and facts.composite.kind == "frequencies" and not over:
            what = self._full_title(what, *products)
        if of_channels(facts.composite.layers):
            of = zip(planes.axes, planes.place(at))
            where = " · ".join(axis.text(place) for axis, place in of if axis.frequencies is None)
        else:
            where = "" if over else planes.title(at)
        return " · ".join(filter(None, (when, what, where)))

    def draw_composite_over(self, axes):
        """The contours of the composite, and the Sun's limb if no overlay
        has it, over the image."""
        drawing = self.shown_composite()
        if drawing is None:
            self.say_edge(False)
            return
        from ..processing.composite_look import draw_over

        edge = self.edge_is_wanted()
        self._composite_over = draw_over(axes, drawing, limb=edge)
        self.say_edge(edge and self.composite_needs_edge())

    def make_room_for_key(self, margins):
        """The key of the composite, beside the image where the colorbar of one
        image stands, or on it. Returns ``margins`` (subplots_adjust's) with the
        room it takes."""
        from ..processing.composite_look import SIZE, Key
        from ..processing.composite_words import as_in_others

        drawing, axes = self.shown_composite(), self.image_plot.axes
        if self._composite_key is not None:
            self._composite_key.remove()
        if drawing.paints:
            axes.set_facecolor("black")  # (the ground of a pan, and where no image reaches)
        view, figure = self._view_kind(), self._composite_room is None  # (that is laid out by core/figure_page.py)
        inside = not drawing.paints or self.compact_plot and figure
        size, kelvin = SIZE * self.plot_settings["colorbar_tick_fontsize"] / 10, view[1] == "k"
        of, room, corner = (without_files(self.composite)._replace(floor=None, levels=None), view, size), None, None
        if self._composite_room is not None:
            before, room, corner = self._composite_room if self._composite_room[0] == of else (None, (), None)
        key = self._composite_key = Key(
            axes, drawing, dark=self.plot_is_dark, kelvin=kelvin, size=size, inside=inside,
            room=room, corner=corner, stays=self.composite_ranges is not None,
            others=as_in_others(drawing.facts, self._composite_apart, kelvin=kelvin),
        )
        if not self.plot_colorbar:
            return margins  # (a figure that is saved may do without)
        if not (inside or self.compact_plot):
            edge = 1 - KEY_EDGE_PT * self.figure.dpi / 72 / max(self.figure.bbox.width, 1)
            if not self.plot_settings["use_tight_layout"]:
                edge = min(edge, margins["right"])
            margins = {**margins, "right": edge}
        # (in a pane among others the image stays in the middle, in line with those of the others)
        left, right = key.fit(**margins, still=self.compact_plot)
        margins = {**margins, "left": left, "right": right}
        if room is not None:
            self._composite_room = of, key.taken, key.corner
        return margins

    def composite_key_beside(self):
        """The artist of the key while that stands beside the image, else None."""
        return self._composite_key.beside if self._composite_key is not None else None

    def composite_dress(self, moves=False):
        """How the composites of the other images of the series are drawn, as
        this one is: a composite_pictures.Dress. ``moves``: in a movie."""
        from ..processing.composite_pictures import Dress

        key = self._composite_key
        return Dress(
            key.dark, key.kelvin, self.edge_is_wanted(), self.show_beam_checkbox.isChecked(),
            key.size, key.columns, key.room, key.corner, moves,
        )

    def mark_composite(self):
        """The names on the image and the beams, where the view as it is now
        puts them. (No names in a movie: they would jump from one side of a
        contour to the other. The key has them.)"""
        drawing, axes = self.shown_composite(), self._nav_axes()
        if drawing is None or self._composite_key is None or axes is None:
            return
        from ..processing.composite_look import draw_marks, view_of

        for artist in self._composite_marks:
            artist.remove()
        self._composite_seen, key = view_of(axes), self._composite_key
        if self._view_carried and self._composite_view is not None:
            self._note_view()
        self._view_carried = False
        if self.plot_colorbar and not key.columns:
            key.settle()
            if self._composite_room is not None:
                self._composite_room = *self._composite_room[:2], key.corner
        self._composite_marks = draw_marks(
            axes, drawing, beams=self.show_beam_checkbox.isChecked(), names=self.composite_ranges is None
        )

    def composite_overview(self, axes):
        """(a coarse picture of the composite within a view's width and height
        of the view, the data range it covers)."""
        (x0, x1), (y0, y1) = axes.get_xlim(), axes.get_ylim()
        wide, tall, side = x1 - x0, y1 - y0, OVERVIEW_PIXELS
        view = x0 - wide, x1 + wide, y0 - tall, y1 + tall
        rows = np.ascontiguousarray(self.painted_composite().pixels(view, (side, side))[::-1])
        return QImage(rows.data, side, side, 4 * side, QImage.Format_RGBA8888).copy(), view


# ------------------------------------------------------------- in a session
def _save_composite(pane, files):
    if pane.composite is None:
        return None
    from ..processing.composite import as_saved

    # (of the images of a server, where they are there: a copy here may go)
    named = (lambda path: path) if pane._is_remote_mode else files.name
    saved = as_saved(pane.composite)
    for layer, path in zip(saved["layers"], pane.layer_files()):
        layer["path"] = path and (files.name if layer["like"] else named)(path)
        layer["like"] = layer["like"] and files.name(layer["like"])
    for picture in saved["pictures"]:
        picture["path"] = picture["path"] and files.name(picture["path"])
    folder = pane.composite_folder and named(pane.composite_folder)
    # (shown alone, the image may have been stepped away from the one that its layers are of the time of)
    of = named(pane._composite_at or pane.composite_files()[1])
    return {**saved, "on": pane.composite_on, "of": of, "folder": folder, "turned": pane._composite_turned}


def _restore_composite(pane, saved, files):
    from ..processing.composite import from_saved

    saved = dict(saved)
    on, own, folder, turned = saved.pop("on"), saved.pop("of"), saved.pop("folder", None), saved.pop("turned", False)
    remote = isinstance(own, str)
    for image in saved["layers"] + saved["pictures"]:
        for of in ("path", "like"):
            if of in image:
                image[of] = files.find(image[of]) if isinstance(image[of], dict) else ""
        if image["path"] and not files.is_there(image["path"]):
            note = f"A composite goes without {told_path(image['path'])}: {GONE}."
            if note not in files.notes:  # (that of another pane has it too)
                files.notes.append(note)
    pane.composite, pane.composite_on, pane._composite_turned = from_saved(saved), bool(on), bool(turned)
    pane._composite_at = _made_of(pane.composite, own if remote else files.find(own))
    pane.composite_folder = folder if remote or folder is None else files.find(folder)


def _made_of(composite, path):
    """The image that a ``composite`` out of a session is of: that of ``path``,
    unless one of its layers is in the same folder and of the time that it is of.
    (The sessions of 1.4 in the making had the image on screen here, also where
    that was one of another time and the composite hidden.)"""
    if path in [picture.path for picture in composite.pictures]:
        return path
    layers = [layer.path for layer in composite.layers if layer.path and not (layer.like or layer.offset)]
    beside = [layer for layer in layers if _in_one_folder(HERE, layer, path)]
    return beside[0] if len(beside) == 1 else path


pane_entry("composite", _save_composite, _restore_composite)
