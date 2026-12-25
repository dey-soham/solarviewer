"""
A composite in a pane: the image it shows and others in one picture
(processing/composite.py), drawn in the axes of that image.

The pane keeps its one image. The cursor's readout, the statistics, the
regions, the fits and the exports of data are of that and nothing else, and
"One image" has it on screen as it was. ``set_composite`` is the only way to
change which images are with it and how they are drawn. When the pane goes to
another image of the series, or shows its own in another unit or sky frame, the
composite goes with it before the one drawing of that (``follow_composite``).

The images are read, and what takes time is worked out, on a thread. The
button, the card and the list of layers are in core/composite_controls.py.
"""

import logging
import os
import threading
import traceback
import weakref
from typing import NamedTuple

import numpy as np
from PyQt5.QtCore import QTimer
from PyQt5.QtGui import QImage

from ..ui.background import Cancelled, run_in_thread
from ..ui.errors import ITSELF_NEEDED, show_error
from .session import pane_entry

logger = logging.getLogger(__name__)

KEY_EDGE = 10  # pixels between the key, or an image that has none beside it, and the canvas's edge
OVERVIEW_PIXELS = 512  # a side of the coarse picture round the view, for a pan
REST_MS = 300  # after the last turn of the wheel the whole figure is drawn

_panes = weakref.WeakSet()  # the panes that have a composite


class _Made(NamedTuple):
    """A composite worked out for the image of a pane."""

    composite: object
    images: list  # of its layers and pictures: composite_images.read_images
    drawing: object
    around: object  # the companions.Around of the image, None if it was not looked for
    path: str  # the image


class _OtherSeries(Exception):
    """The image shown now has nothing to do with the composite."""


def _work_out(composite, held, place, picture, path, cube, time, before, files, folder, around, stop):
    """On a thread: the ``composite`` as a :class:`_Made`, in the ranges ``held``
    if there are any, for the image ``path`` that lies at ``place`` and was taken
    at ``time``; None once ``stop()``. ``cube``: (its planes, the number of the
    one shown). With ``files`` (of companions) its images are those there are of
    that time, looked for from ``around`` on, if that is known, or in the
    ``folder`` where they were; else those it names. ``before``: the image it was
    made for, if another. ``picture`` is the (view, size) that will be drawn;
    without a view, the one it begins with."""
    from ..processing.companions import files_of, look, on_plane
    from ..processing.composite import Drawing
    from ..processing.composite_images import read_images

    if files is not None:
        around = look(path, files, folder, stop) if around is None else around.at(path, stop)
        if around is None:
            return None
        if before is not None and not around.holds(before):
            raise _OtherSeries()
        composite = composite.with_files(files_of(composite, around, cancelled=stop))
    composite = on_plane(composite, *cube)
    images = read_images(composite, stop)
    if images is None or stop():
        return None
    drawing = Drawing(composite._replace(held=held), images, place, time)
    view, size = picture
    drawing.prepare(view or drawing.field(), size)
    return _Made(composite, images, drawing, around, path)


def _images_of(composite):
    """What is read for each layer and then for each picture of a composite."""
    layers = [(layer.path, layer.stokes, layer.plane) for layer in composite.layers]
    return layers + [(picture.path, picture.filter) for picture in composite.pictures]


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

    ``begin_range_preview``, ``_blit_preview``, ``_cached_csys``,
    ``_cached_csys_record``, ``_cached_fits_flag``, ``_cached_fits_header``,
    ``_cached_summary``, ``close_overview``, ``compact_plot``, ``compared``, ``current_image_data``,
    ``_end_look``, ``end_range_preview``, ``figure``, ``_full_title``,
    ``_get_wcs_object``, ``image_plot``, ``_is_remote_mode``, ``limb_is_drawn``,
    ``_nav_axes``, ``offer_composites``, ``page``, ``passing``, ``plane``, ``planes``,
    ``plot_colorbar``, ``plot_from_controls``, ``plot_is_dark``,
    ``_plot_pending``, ``plot_settings``, ``_plots_put_off``, ``_range_preview``,
    ``_refresh_metadata_cache``, ``_server_connection``,
    ``_server_image``, ``show_beam_checkbox``,
    ``show_status_message``, ``shown_name``, ``shown_place``, ``source_path``,
    ``_title_and_time``, ``_title_time``, ``_update_beam_position``,
    ``_view_kind``
    """

    composite = None  # the Composite, None where the image is shown alone
    composite_on = True  # it is on screen; False: "One image" is chosen
    composite_waits = False  # the image is about to be converted: the composite is made for that
    composite_images = None  # its images, as they were read
    composite_around = None  # the companions.Around of the image
    composite_folder = None  # the folder its other images are looked for in, None: beside the image
    _composite_drawing = None  # its Drawing on the image shown, None while that has to be made
    _composite_at = None  # the path of the image its files belong to
    _composite_server = None  # where images on a server are looked for
    _composite_note = ""  # why it is not on screen
    composite_ranges = None  # what its images are drawn in while a movie goes on (Composite.held)
    _composite_stop = None  # an Event: nobody waits any more for what a thread works out
    _composite_view = None  # (the view before it, the view it began with)
    _composite_seen = None, None  # the (view, size) of the picture drawn last
    _composite_key = None
    # (what it is of, the room it took, its corner on the image: that of the next
    # image is there too; None for a file, where no other comes after it)
    _composite_room = None, (), None
    _composite_over = ()  # the artists of its contours, and of the limb
    _composite_marks = ()  # and those of the beams and the names on it
    _composite_turned = _composite_rest = None  # QTimers for its levels being turned through

    # ------------------------------------------------------- what is shown
    def shown_composite(self):
        """The Drawing that is on screen instead of the image, or over it
        (contours alone); None where the image is shown by itself."""
        return self._composite_drawing if self.composite_on else None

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

    def composite_caption(self):
        """What a tab says of the composite on screen: "13:26:21 · 8
        frequencies"; "" without one."""
        facts = self.facts_on_screen()
        if facts is None:
            return ""
        from ..processing.composite_words import tab_text

        return tab_text(facts)

    def composite_note(self):
        """Why the composite is not on screen, "" if nothing kept it off."""
        return self._composite_note

    # ------------------------------------------------------- changing it
    def set_composite(self, composite, around=None):
        """Show ``composite``; None: the image by itself again. ``around``, the
        companions.Around of the image, has the files of its layers looked for
        there; else they are those it names. Returns whether it is shown: if
        the image has no coordinates, or the user cancels, all stays as it was,
        and the status bar says so."""
        if composite is None:
            self._close_composite()
            return True
        if self.current_image_data is None:
            return False
        if self.compared is not None:
            self.show_status_message(ITSELF_NEEDED)
            return False
        begins = self.composite is None
        if begins or not _in_the_same_ranges(composite, self.composite):
            self.composite_ranges = None
        try:
            made = self._made_again(composite) if around is None else None
            if made is None:
                made = self._worked_out(composite, None if around is None else around.files, around)
        except Cancelled:
            self.show_status_message("Composite cancelled")
            return False
        except ValueError as e:
            self.show_status_message(f"No composite: {_within(str(e))}")
            return False
        except Exception as e:
            logger.exception("A composite could not be made")
            self.show_status_message("The composite could not be made")
            show_error(
                self, "Could not make the composite", f"Something went wrong making it: {e}", traceback.format_exc()
            )
            return False
        if made is None or self.current_image_data is None or made.path != self.composite_files()[1]:
            return False  # (the pane was closed meanwhile, or went to another image)
        self._end_turning()
        self._take_composite(made)
        self.composite_on = True
        self.close_overview()
        if begins:
            self._begin_view()
        self.plot_from_controls()
        return True

    def _made_again(self, composite):
        """``composite`` drawn with the images there are; None if it has
        others."""
        drawing = self._composite_drawing
        if drawing is None:
            return None
        there = dict(zip(_images_of(self.composite), self.composite_images))
        if not there.keys() >= set(_images_of(composite)):
            return None
        from ..processing.composite import Drawing

        images = [there[image] for image in _images_of(composite)]
        drawing = Drawing(composite._replace(held=self.composite_ranges), images, drawing.place, drawing.facts.time)
        return _Made(composite, images, drawing, None, self._composite_at)

    def hold_composite(self, ranges):
        """The images of the composite are drawn in these ``ranges``
        (Composite.held) while a movie goes on in them, and with None each in
        its own again."""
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
            self._composite_turned = self._single_shot(0, self._draw_turned)
            self._composite_rest = self._single_shot(REST_MS, self._composite_rests)
        if not self._composite_rest.isActive() and self.begin_range_preview():
            # (what is off the image stays in the figure under it)
            *figure, above = self._range_preview
            off = self._composite_key.beside, self.image_plot.axes.title
            self._range_preview = *figure, [artist for artist in above if artist not in off]
        self._composite_rest.start()
        self._composite_turned.start()  # (of several turns that wait, the last one is drawn)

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
        for timer in (self._composite_turned, self._composite_rest):
            if timer is not None and timer.isActive():
                timer.stop()
        if self._composite_rest is not None:
            self.end_range_preview()

    def _worked_out(self, composite, files=None, around=None, before=None, view=None):
        """What :func:`_work_out` makes of ``composite``, the window drawing
        meanwhile. Raises Cancelled, and ValueError, saying why, if nothing can
        be put on the image."""
        place, path = self._place_of_axes(), self.composite_files()[1]
        self._end_composite_work()
        self._composite_stop = stop = threading.Event()
        size = self._composite_seen[1] or tuple(self.image_plot.axes.bbox.size if self.image_plot else (600, 600))
        count = len(composite.layers) + len(composite.pictures)
        try:
            return run_in_thread(
                self, f"Reading {count} images…", _work_out,
                composite, self.composite_ranges, place, (view, size), path, (self.planes(), self.plane),
                self._time_of_image(), before, files, self.composite_folder, around, stop.is_set,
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
        self._composite_at, self._composite_note = made.path, ""
        _panes.add(self)

    def forget_composite(self):
        """The pane has no composite from now on. What was read for it goes
        once no pane has one."""
        self._end_composite_work()
        self._end_look()
        if self.composite is None:
            return
        self._end_turning()
        self.composite = self.composite_images = self._composite_drawing = self.composite_folder = None
        self.composite_ranges = None
        self.composite_on, self._composite_view, self._composite_note = True, None, ""
        self._composite_seen = None, None
        _panes.discard(self)
        if not _panes:
            from ..processing.composite_images import forget

            forget()

    def _close_composite(self):
        """The image by itself again, in the view it had before the composite,
        unless the user has moved that since."""
        if self.composite is None:
            return
        ax, views = self._nav_axes(), self._composite_view
        self.forget_composite()
        if ax is not None and views is not None and (ax.get_xlim(), ax.get_ylim()) == views[1]:
            ax.set_xlim(views[0][0])
            ax.set_ylim(views[0][1])
            if self.show_beam_checkbox.isChecked():
                self._update_beam_position(ax)  # (a quick redraw leaves the beam where it is)
        self.plot_from_controls()

    def show_composite(self, on):
        """Have the composite on screen, or (``on`` False) the image alone, as
        it was."""
        if self.composite is None or on == (self.shown_composite() is not None):
            return
        self.close_overview()
        self.page.player.stop()  # (what is then on screen is what it is made of)
        self.composite_on = on
        if on:
            self._composite_note = ""
            self.settle_composite(draw=False)
        self.plot_from_controls()
        what = "Composite" if self.shown_composite() is not None else "One image"
        self.show_status_message(" · ".join(filter(None, (what, self._composite_note))))

    def composite_or_image(self):
        """The key C: the composite, or the image alone; without a composite,
        what can be made of the image."""
        if self.composite is None:
            self.offer_composites()
        else:
            self.show_composite(self.shown_composite() is None)

    # ------------------------------------------------- following the image
    def follow_composite(self):
        """The pane has another image, or its own in another way (converted, in
        larger pixels, another Stokes product), to be drawn next: the composite
        is worked out for it. One of another series ends it."""
        if self.composite is None:
            return
        self._composite_note, self._composite_drawing = "", None
        files, path = self.composite_files()
        around = self.composite_around
        if around is not None and around.files is not files:
            around = None
        other = path != self._composite_at
        if other and around is not None and not around.holds(path):
            self.forget_composite()
            return
        if self.compared is not None:
            self._composite_note = "a difference has no composite"
        if not self.composite_on or self.composite_waits or self._composite_note:
            return  # (it is made when it is to be seen)
        gone = any(not layer.path for layer in self.composite.layers)
        try:
            with self._plots_put_off():
                made = self._worked_out(
                    self.composite,
                    files if other or gone else None,
                    around,
                    self._composite_at if other else None,
                    self._composite_seen[0],
                )
        except _OtherSeries:
            self.forget_composite()
        except Cancelled:
            self.composite_on = False
            self._composite_note = "its composite was cancelled: C makes it"
        except ValueError as e:
            self._composite_note = f"no composite: {_within(str(e))}"
        except Exception as e:
            logger.exception("The composite could not follow the image")
            self._composite_note = f"no composite: {e}"
        else:
            if made is not None:
                self._take_composite(made)

    def settle_composite(self, draw=True):
        """The composite of an image that was to be converted, and was not, or
        that was shown alone when the pane went to it."""
        made = self._composite_drawing is not None or self._composite_note
        if self.composite is None or not self.composite_on or made:
            return
        self.follow_composite()
        if draw and self.shown_composite() is not None:
            self.plot_from_controls()

    def composite_files(self):
        """(where the images of its series are: companions.HERE or OnServer;
        the path there) of the image shown."""
        from ..processing.companions import HERE, OnServer

        connection = self._server_connection() if self._is_remote_mode else None
        if connection is None:
            return HERE, os.path.abspath(self.source_path())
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
        if self._is_remote_mode and self.composite_around is not None:
            return self.composite_around.files_for(self.composite.layers)
        return [layer.path for layer in self.composite.layers]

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
        """What the image shown is, whatever is on screen with it: "110.74
        MHz", "SDO AIA 171 Å", else the name of its file."""
        self._refresh_metadata_cache()
        title, time = self._title_and_time(
            self._cached_fits_flag, self._cached_fits_header or {}, self._cached_csys_record or {},
            self.shown_name(), self.planes(), self.plane, self.compared,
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

    def _begin_view(self):
        """A new composite is seen whole at first; on a page of several panes
        they all keep the view they have together."""
        ax, field = self._nav_axes(), self.composite_field()
        if ax is None or field is None or self.page is not None and len(self.page.panes) > 1:
            return
        before = ax.get_xlim(), ax.get_ylim()
        ax.set_xlim(field[0])
        ax.set_ylim(field[1])
        self._composite_view = before, (ax.get_xlim(), ax.get_ylim())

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
            return
        from ..processing.composite_look import draw_over

        self._composite_over = draw_over(axes, drawing, limb=not self.limb_is_drawn())

    def make_room_for_key(self, margins):
        """The key of the composite, beside the image where the colorbar of one
        image stands, or on it. Returns ``margins`` (subplots_adjust's) with the
        room it takes."""
        from ..processing.composite_look import SIZE, Key

        drawing, axes = self.shown_composite(), self.image_plot.axes
        if self._composite_key is not None:
            self._composite_key.remove()
        if drawing.paints:
            axes.set_facecolor("black")  # (the ground of a pan, and where no image reaches)
        inside, view = self.compact_plot or not drawing.paints, self._view_kind()
        size, kelvin = SIZE * self.plot_settings["colorbar_tick_fontsize"] / 10, view[1] == "k"
        of, room, corner = (without_files(self.composite)._replace(floor=None, levels=None), view, size), None, None
        if self._composite_room is not None:
            before, room, corner = self._composite_room if self._composite_room[0] == of else (None, (), None)
        key = self._composite_key = Key(
            axes, drawing, dark=self.plot_is_dark, kelvin=kelvin, size=size, inside=inside,
            room=room, corner=corner, stays=self.composite_ranges is not None,
        )
        if not self.plot_colorbar:
            return margins  # (a figure that is saved may do without)
        if not inside:
            edge = 1 - KEY_EDGE / max(self.figure.bbox.width, 1)
            if not self.plot_settings["use_tight_layout"]:
                edge = min(edge, margins["right"])
            margins = {**margins, "right": edge}
        margins = {**margins, "right": key.fit(**margins)}
        if room is not None:
            self._composite_room = of, key.room, key.corner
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
            key.dark, key.kelvin, not self.limb_is_drawn(), self.show_beam_checkbox.isChecked(),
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
        layer["path"] = path and named(path)
    for picture in saved["pictures"]:
        picture["path"] = picture["path"] and files.name(picture["path"])
    folder = pane.composite_folder and named(pane.composite_folder)
    return {**saved, "on": pane.composite_on, "of": named(pane.composite_files()[1]), "folder": folder}


def _restore_composite(pane, saved, files):
    from ..processing.composite import from_saved

    saved = dict(saved)
    on, own, folder = saved.pop("on"), saved.pop("of"), saved.pop("folder", None)
    remote = isinstance(own, str)
    for image in saved["layers"] + saved["pictures"]:
        named = image["path"]
        image["path"] = files.find(named) if isinstance(named, dict) else None
        if image["path"] and not files.is_there(image["path"]):
            files.notes.append(f"A composite goes without {image['path']}: it does not exist.")
    pane.composite, pane.composite_on = from_saved(saved), bool(on)
    pane._composite_at = own if remote else files.find(own)
    pane.composite_folder = folder if remote or folder is None else files.find(folder)


pane_entry("composite", _save_composite, _restore_composite)
