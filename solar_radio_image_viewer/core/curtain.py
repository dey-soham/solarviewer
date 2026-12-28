"""
Finished pictures on a pane's canvas, before its image.

A pane takes a fraction of a second to load and draw an image. Where images
come and go faster (a series played, a key held, the timeline dragged along),
the pane keeps the one it has, whole, and pictures of the others, made in
worker processes (processing/pictures.py), pass in front of it: on the pixels
of its canvas, and nowhere else. A picture brings what is of its image alone:
the image, its beam, its Sun with what is drawn on and round that, its scale on
the colorbar, and of a composite its contours, names, beams and key. The rest of
the drawing (the axes, the coordinate grid, the scale bar, annotations, contours
of another image) stays; the pane's own contours, which are not of that image,
are left out while it is there.
"""

import math
import time

import numpy as np
from matplotlib.cm import ScalarMappable
from matplotlib.colors import to_rgba
from matplotlib.figure import Figure
from matplotlib.patches import Ellipse, Rectangle
from matplotlib.ticker import FixedFormatter, FixedLocator
from matplotlib.transforms import IdentityTransform
from PyQt5.QtCore import QTimer

from ..coordinates.sun_globe import pixels_of
from ..processing.contour_layers import say_times
from ..processing.image_meta import coordsys_from_record, plane_frequency
from ..processing.layer_geometry import two_places
from ..processing.pictures import (
    Place,
    box_of,
    drawn_apart,
    over_image,
    pixel_box,
    pixels_in,
    renderer_apart,
    whole_pixels,
)
from ..processing.sky_view import goes_with_the_sun, suns_middle
from .on_screen import time_on_screen

FITTED_STRETCHES = ("zscale", "histeq")  # they find their scale in each image
NUMBERS_MS = 90  # so long the numbers on the colorbar stay in a fast movie: they take as long to draw as all the rest
SCALES_KEPT = 300  # of so many images what they look like is kept, some 40 kB each: a movie comes round to them again


class Curtain:
    """Where the pictures pass, over the canvas of ``pane``.

    ``show(picture, title)`` puts one there, ``redrawn()`` (the pane, after
    each drawing of its canvas) puts it over the new drawing, and
    ``open(...)`` takes it away. ``place`` is what a picture is to be made
    for: None while there is nothing to put one on.
    """

    def __init__(self, pane):
        self._pane = pane
        self.picture = None  # the one shown, None for the pane's own image
        self.title = ""  # its title
        self.place = None
        self._middle = None  # the Sun's, in the pixels of the pane's image in Solar XY: see _limits
        self._over = None  # what the drawing has over the image: see _drawn_over
        self._sun = None  # (a frequency, places, the Sun of a picture there): see _sun_over
        self._above = None  # the canvas above the image, without the title
        self._untitled = False  # whether the title on the canvas was taken away
        self._bar = None  # the picture whose scale the colorbar on the canvas shows
        self._key = None  # the rows and columns the key of a composite is in, beside the image
        self._numbers = None  # what draws such a scale: see _bar_without_numbers
        self._inked = None  # the pixels of the canvas with numbers beside the colorbar
        self._scales = {}  # and with those of the images that passed, and their colours: see _draw_bar
        self._numbers_drawn = 0.0  # when it last did as a picture came (time.monotonic)
        self._numbers_due = QTimer(pane, singleShot=True, interval=NUMBERS_MS)
        self._numbers_due.timeout.connect(self._draw_late_numbers)

    # ------------------------------------------------------------ pictures
    def show(self, picture, title):
        """Put ``picture`` on the canvas, under its ``title``."""
        self.picture, self.title = picture, title
        if not self._as_drawn():
            return  # (it is put there with the next drawing: redrawn)
        canvas, made_for_it = self._pane.canvas, picture.place == self.place
        part = np.asarray(canvas.buffer_rgba())[box_of(self.place)]
        part[...] = picture.pixels if made_for_it else self._moved(picture, part.shape)
        beam = self._beam_of(picture)
        if beam is not None:
            beam.draw(canvas.get_renderer())
        if self._over is None:
            self._over, self._above = self._drawn_over()
        (disk, names), (under, over) = self._sun_over(picture, beam, made_for_it) or (None, None), self._over
        # (the contours, names and beams of a composite are where its own view has them)
        lines, marks = (picture.lines, picture.marks) if made_for_it else (None, None)
        for drawn in (disk, under, lines, names, over):
            _paste(part, drawn)
        self._draw_legend()
        _paste(part, marks)
        self._take_title_away()
        self._draw_bar(picture)
        self._draw_key(picture)
        self._pane.say_what_is_shown()
        canvas.update()

    def prepare(self, picture=None):
        """Make a part of what is needed for whichever picture comes first
        after a drawing, at last the Sun of ``picture``, if it is known to be
        that. Whether there was one left to make."""
        if self.picture is not None or not self._as_drawn():
            return False
        if self._over is None:
            self._over, self._above = self._drawn_over()
        elif self._numbers is None and self._pane.colorbar is not None:
            pane, image = self._pane, self._pane.image_plot
            vmin, vmax, stretch, _gamma = pane._last_norm_params
            scale = ScalarMappable(image.norm, image.get_cmap())
            numbers, line, *_ = self._numbers = self._bar_without_numbers(scale)
            # (all of it once, as _draw_bar does: Matplotlib makes the ticks the first time, which takes long)
            pane.scale_colorbar(numbers, scale, stretch, vmin, vmax)
            _copy_ticks(_axis_along(numbers), line)
            line.get_tightbbox(pane.canvas.get_renderer())
        elif self._sun is None and picture is not None:
            self._sun_over(picture, self._beam_of(picture), picture.place == self.place)
        else:
            return False
        return True

    def _as_drawn(self):
        """Whether the canvas is of the size that it was drawn in. One that got
        another is not till its plot is, which a pane that goes small puts off."""
        return self.place is not None and self.place.pixels == whole_pixels(self._pane.figure)

    def open(self):
        """No picture any more: the next drawing of the canvas has the pane's
        own image (nothing is drawn here)."""
        self.picture = None

    def redrawn(self):
        """The canvas was drawn afresh, with the pane's own image."""
        self._over = self._sun = self._above = self._bar = self._key = self._numbers = None
        self._untitled, self._numbers_drawn, self._scales = False, 0.0, {}
        self.place = self._place_now()
        if self.picture is not None:
            if self.place is None:
                self.picture = None
            else:
                self.show(self.picture, self.title)
        if self._pane.page is not None:
            self._pane.page.player.redrawn(self._pane)

    def series_known(self):
        """How the view goes from image to image may be another (Place.sun)."""
        now = self.place and self._place_now()
        if now and now.sun != self.place.sun:
            if self.picture is None:
                self.redrawn()
            else:  # (whose title and numbers are on the canvas: it is drawn afresh, and then that)
                self._pane.canvas.draw_idle()

    def _place_now(self):
        pane = self._pane
        ax = pane._nav_axes()
        if ax is None:
            return None
        frame, _unit = pane._view_kind()
        box, xlim, ylim = (
            tuple(float(side) for side in sides) for sides in (ax.get_position().extents, ax.get_xlim(), ax.get_ylim())
        )
        view = pane._view_shown()._replace(xlim=xlim, ylim=ylim)
        self._middle, sun = suns_middle(view.wcs), goes_with_the_sun(view)
        if sun:
            # (without the last digits: it is the same place after a step, and the pictures made for it serve on)
            box = tuple(round(side, 9) for side in box)
            xlim, ylim = (
                tuple(round(limit - at, 6) for limit in limits) for limits, at in zip((xlim, ylim), self._middle)
            )
        return Place(
            size=tuple(float(side) for side in pane.figure.get_size_inches()),
            dpi=float(pane.figure.dpi),
            pixels=whole_pixels(pane.figure),
            box=box,
            xlim=xlim,
            ylim=ylim,
            shape=tuple(pane.current_image_data.shape[:2]),
            frame=frame or "",
            turned=pane.converted_to()[0] is not None,
            sun=sun,
        )

    def _from(self, place):
        """What the limits of ``place`` are counted from: a pixel of the pane's image."""
        return self._middle if place.sun and self._middle else (0.0, 0.0)

    def _limits(self, place):
        """The limits of ``place``, along x and y, in the pixels of the pane's image."""
        return [np.add(limits, at) for limits, at in zip((place.xlim, place.ylim), self._from(place))]

    def _moved(self, picture, shape):
        """The pixels of a ``picture`` made for another view, where they lie
        in this one, till the one made for it is there."""
        old, new, image = picture.place, self.place, picture.pixels
        if picture.lines is not None:
            image = image.copy()
            _paste(image, picture.lines)
        pixels = np.empty(shape, dtype=np.uint8)
        pixels[...] = np.round(255 * np.array(to_rgba(self._pane.image_plot.axes.get_facecolor())))
        box, old_box = pixel_box(new), pixel_box(old)
        (xlim, ylim), (old_xlim, old_ylim) = self._limits(new), self._limits(old)
        places = []
        for first, last, old_first, old_last, limits, old_limits in (
            (*box[2:], *old_box[2:], ylim[::-1], old_ylim[::-1]),
            (*box[:2], *old_box[:2], xlim, old_xlim),
        ):
            at = (np.arange(last - first) + 0.5) / (last - first)
            at = limits[0] + at * (limits[1] - limits[0])
            at = (at - old_limits[0]) / (old_limits[1] - old_limits[0]) * (old_last - old_first)
            places.append(np.floor(at).astype(int))
        rows, columns = places
        in_rows = np.flatnonzero((rows >= 0) & (rows < image.shape[0]))
        in_columns = np.flatnonzero((columns >= 0) & (columns < image.shape[1]))
        pixels[np.ix_(in_rows, in_columns)] = image[np.ix_(rows[in_rows], columns[in_columns])]
        return pixels

    def fits(self, picture):
        """Whether ``picture`` can stand in the pane's drawing: it is of the
        product and unit the colorbar is of (a composite has none), a
        difference if the pane shows one, a plane of as many, taken from the
        same place in space (what is marked lies elsewhere in others), and its
        sky lies under the grid and the ticks as the pane's image does, to a
        pixel of the screen (the images of a long series in RA/Dec follow the
        Sun). Others have to be drawn whole."""
        pane = self._pane
        composite = picture.facts is not None and picture.facts.paints
        if picture.whole or composite != (pane.painted_composite() is not None):
            return False
        if not composite and (picture.stokes, picture.unit) != (pane._range_stokes, pane.value_unit()):
            return False
        if len(picture.planes) != pane.plane_count:
            return False
        of = pane.difference_of()
        if (picture.compared and picture.compared.kind) != (of and of.kind):
            return False
        wcs = getattr(pane._nav_axes(), "wcs", None)
        if wcs is None:
            return True
        if two_places(getattr(pane, "current_header", None) or {}, picture.header) is not None:
            return False
        other = self.wcs_of(picture)
        if other is None:
            return False
        (left, right, _top, _bottom), (xlim, ylim) = pixel_box(self.place), self._limits(self.place)
        scale = (right - left) / abs(xlim[1] - xlim[0])
        # (the corners of the view, and its middle)
        xs = np.array([xlim[0], xlim[1], xlim[0], xlim[1], np.mean(xlim)])
        ys = np.array([ylim[0], ylim[0], ylim[1], ylim[1], np.mean(ylim)])
        dx, dy = np.subtract(picture.shift, self._from(picture.place))
        sky = other.wcs_pix2world(xs + dx, ys + dy, 0)
        there = wcs.wcs_world2pix(*sky, 0)
        off = scale * np.hypot(there[0] - xs, there[1] - ys)
        return bool(np.isfinite(off).any() and np.nanmax(off) <= 1)

    def wcs_of(self, picture):
        """The 2D WCS of the image of ``picture``, as the pane would have it of
        that, or None."""
        if picture.csys_record is None:
            return None
        csys = coordsys_from_record(picture.csys_record)
        return self._pane._build_display_wcs(
            csys, bool(picture.header), picture.header, csys, {"axisnames": csys.names()}
        )

    # ------------------------------------------------- what is of the image
    def _own(self, artist):
        """Whether ``artist`` of the pane's axes is of its own image alone."""
        return (
            getattr(artist, "_solar_disk", False)
            or getattr(artist, "_own_contour", False)
            or getattr(artist, "_of_composite", False)
            or (isinstance(artist, Ellipse) and not getattr(artist, "_shape_annotation", False))
        )

    def _beam_of(self, picture):
        """The ellipse of the picture's beam, where the pane shows its own, or None."""
        pane = self._pane
        if picture.beam is None or not pane.show_beam_checkbox.isChecked():
            return None
        return self._on_axes(pane.beam_ellipse(pane.image_plot.axes, *picture.beam))

    def _sun_over(self, picture, beam, made_for_it):
        """The picture's Sun, where the pane shows its own: the disk with the
        plasma levels, and the Sun grid, their names beside the picture's
        ``beam`` and, if it was ``made_for_it`` (the view there is), what a
        composite has written there. (What lies under the contours of a
        composite, and their names, which lie over them, or None without one),
        each as over_image has it; None if nothing of the Sun is shown.

        In a series the Sun is mostly where it was in the image before. It is
        drawn anew (the names take several times as long as the rest of a
        picture) when it is off by more than a quarter of a pixel of the
        screen, or a box that the names keep clear of by more than the two
        pixels they are away from it."""
        pane = self._pane
        # (it may have been made for another view, whose limits are counted from elsewhere)
        sun = picture.sun and np.subtract(picture.sun, (*np.subtract(picture.shift, self._from(picture.place)), 0))
        disk = frequency = grid = None
        if pane.show_solar_disk_checkbox.isChecked():
            # (where the user has put it, or the pane for want of better)
            put = not pane.solar_disk_auto_compute or (sun is None and pane._solar_disk_guess)
            disk = (*pane.solar_disk_center, pane.disk_radius()) if put else sun
            frequency = plane_frequency(picture.header or None, picture.csys_record)
        if picture.globe is not None and pane.show_sun_grid_checkbox.isChecked():
            globe, axes, zero = picture.globe
            # (their skies are the same to a pixel of the screen: see fits)
            wcs = pane._cached_wcs_obj
            off = sun[:2] - pixels_of(wcs, (globe.distance, 0.0, 0.0), axes)
            grid = pane.sun_grid(globe, lambda points: pixels_of(wcs, points, axes) + off, zero)
        left, right, _top, _bottom = pixel_box(self.place)
        scale = (right - left) / abs(self.place.xlim[1] - self.place.xlim[0])
        taken = picture.taken if made_for_it else ()
        places = np.concatenate([
            np.full(3, np.nan) if disk is None else scale * np.array(disk),
            np.full(6, np.nan) if grid is None else scale * grid.marks().ravel(),
            np.full(4, np.nan) if beam is None else beam.get_window_extent().extents / 8,
            np.ravel(taken) / 8,
        ])
        kept = self._sun
        if (
            kept is None or kept[0] != frequency or kept[1].shape != places.shape
            or not np.allclose(kept[1], places, rtol=0, atol=0.25, equal_nan=True)
        ):
            nothing = disk is None and grid is None
            self._sun = frequency, places, None if nothing else self._drawn_sun(disk, frequency, grid, beam, taken)
        return self._sun[2]

    def _drawn_sun(self, disk, frequency, grid, beam, taken):
        """The ``disk`` (its centre and radius) with the plasma levels of an
        image at ``frequency``, and its Sun ``grid``, or either; their names
        beside the ``beam`` and the boxes ``taken``."""
        pane, renderer = self._pane, renderer_apart(self._pane.figure)
        above = renderer_apart(pane.figure) if pane.shown_composite() is not None else renderer
        named = [grid]
        if disk is not None:
            for artist in pane.disk_artists(*disk):
                self._on_axes(artist).draw(renderer)
            named.insert(0, pane.plasma_levels(*disk, frequency and frequency / 1e6))
        self._draw_named([lines for lines in named if lines is not None], beam, taken, renderer, above)
        each = [over_image(np.asarray(one.buffer_rgba()), self.place) for one in dict.fromkeys((renderer, above))]
        return each[0], each[1] if len(each) > 1 else None

    def _on_axes(self, artist):
        """``artist`` as it is on the pane's axes, without being added to
        them: to be drawn there."""
        ax = self._pane.image_plot.axes
        artist.axes = ax
        artist.set_figure(self._pane.figure)
        artist.set_transform(ax.transData)
        artist.set_clip_path(ax.patch)
        return artist

    def _draw_named(self, named, beam, taken, renderer, above):
        """Draw NamedLines of a picture, their names with the renderer
        ``above``: these find room on the axes as those of the pane's own image
        do, beside the picture's ``beam`` (None if it has none) and the boxes
        ``taken`` by what is written on it, and not those of the pane's."""
        ax = self._pane.image_plot.axes
        own = [artist for artist in ax.get_children() if self._own(artist) and artist.get_visible()]
        for artist in own:
            artist.set_visible(False)
        there = [lines.on(ax) for lines in named]
        if beam is not None:
            there.append(ax.add_artist(beam))
        for x0, y0, x1, y1 in taken:
            box = Rectangle((x0, y0), x1 - x0, y1 - y0, transform=IdentityTransform())
            box._keep_clear = True  # (see sun_artists: it is not drawn)
            there.append(ax.add_artist(box))
        try:
            for lines in named:
                lines.draw_named(renderer, above)
        finally:
            for artist in there:
                artist.remove()
            for artist in own:
                artist.set_visible(True)

    def _drawn_over(self):
        """(What the drawing has over the image and is not of the image, as
        over_image has it: that which lies under the contours of a composite,
        and that over them, None without one); and the canvas above the image
        without the title, where the ticks reach into it."""
        pane, ax = self._pane, self._pane.image_plot.axes
        image = pane.image_plot
        artists = [
            artist
            for artist in ax.get_children()
            if artist not in (image, ax.patch, ax.title, *ax.child_axes)
            and artist.get_zorder() >= image.get_zorder()
            and not artist.get_animated()
            and not self._own(artist)
            and not getattr(artist, "_of", ())  # (see _draw_legend)
        ]
        artists.sort(key=lambda artist: artist.get_zorder())
        drawn = drawn_apart(pane.figure, artists)
        _left, _right, top, _bottom = pixel_box(self.place)
        above = self._on_paper(drawn[:top])
        if pane.shown_composite() is None:
            return (over_image(drawn, self.place), None), above
        from ..processing.composite_look import CONTOURS

        under = [artist for artist in artists if artist.get_zorder() < CONTOURS]
        each = under, artists[len(under):]
        return tuple(over_image(drawn_apart(pane.figure, some), self.place) for some in each), above

    def _draw_legend(self):
        """The legend of contours of other images: these stay, but it says how
        long before or after the image on screen they were taken. (Those that follow
        go with the pane's own image: they are of others for this one.)"""
        pane, legend = self._pane, self._pane.image_plot.axes.get_legend()
        if getattr(legend, "_of", ()) and not legend._own_contour:
            say_times(legend, time_on_screen(pane))
            legend.draw(pane.canvas.get_renderer())
            say_times(legend, pane._observation_datetime())

    def _take_title_away(self):
        """A title on the canvas is one that the user typed for the pane's own
        image: another image goes without."""
        title = self._pane.image_plot.axes.title
        if self._untitled or not title.get_text().strip():
            return
        rows, columns = self._pixels_of(title)
        rows = slice(rows.start, min(rows.stop, len(self._above)))
        np.asarray(self._pane.canvas.buffer_rgba())[rows, columns] = self._above[rows, columns]
        self._untitled = True

    def _draw_bar(self, picture):
        """The colorbar with the scale of the picture, where that is not the
        one it has. Its colours are the same from the lowest to the highest
        for any scale: only the numbers along it are others. Where pictures come
        faster than one can read these, those of a few are left out, never of the
        last; an image that comes again has them as they were."""
        pane, bar = self._pane, self._pane.colorbar
        vmin, vmax, stretch, _gamma = pane._last_norm_params
        shown = self._bar.range if self._bar is not None else (vmin, vmax)
        if bar is None or (picture.range == shown and (stretch not in FITTED_STRETCHES or picture is self._bar)):
            return
        which = picture.path, picture.plane, picture.range
        known = self._scales.get(which)
        if known is None and time.monotonic() - self._numbers_drawn < NUMBERS_MS / 1000:
            self._numbers_due.start()
            return
        self._numbers_due.stop()
        scale = ScalarMappable(picture.norm, pane.image_plot.get_cmap())
        if self._numbers is None:
            self._numbers = self._bar_without_numbers(scale)
        numbers, line, bare, (rows, columns) = self._numbers
        pixels = np.asarray(pane.canvas.buffer_rgba())
        pixels[self._inked] = bare[self._inked]
        if known is None:
            pane.scale_colorbar(numbers, scale, stretch, *picture.range)
            _copy_ticks(_axis_along(numbers), line)
            line.draw(pane.canvas.get_renderer())
            there = np.nonzero((pixels[rows, columns] != bare[rows, columns]).any(axis=2))
            inked = there[0] + rows.start, there[1] + columns.start
            known = self._scales[which] = inked, pixels[inked]
            if len(self._scales) > SCALES_KEPT:
                del self._scales[next(iter(self._scales))]
            self._numbers_drawn = time.monotonic()
        self._inked, colours = known
        pixels[self._inked] = colours
        self._bar = picture

    def _draw_late_numbers(self):
        """No other picture came after the one whose numbers were left out. (While the
        pane goes over to that image it has no plot: redrawn() sees to it then.)"""
        if self.picture is not None and self._pane.image_plot is not None and self._as_drawn():
            with_one = self._numbers_drawn
            self._draw_bar(self.picture)
            self._numbers_drawn = with_one  # (else those of the next would be late again, and so on)
            self._pane.canvas.update()

    def _draw_key(self, picture):
        """The key beside a composite, in the place of the one there."""
        key = self._pane.composite_key_beside()
        if self._key is None and key is not None:
            self._key = self._pixels_of(key)
        # (it is beside the axes whatever view they have, but where they were)
        if self._key is None or picture.place.box != self.place.box or picture.place.pixels != self.place.pixels:
            return
        pixels = np.asarray(self._pane.canvas.buffer_rgba())
        pixels[self._key] = pixels[0, 0]
        self._key = slice(0, 0), slice(0, 0)
        if picture.key is not None:
            row, column, key = picture.key
            self._key = slice(row, row + key.shape[0]), slice(column, column + key.shape[1])
            pixels[self._key] = key

    def _bar_without_numbers(self, scale):
        """To draw the numbers of a ``scale`` on the pane's colorbar: another
        colorbar to take them from; an axis in the place and the style of
        that of the pane's, from 0 to 1, to draw them with; the canvas as it
        is without any; and the rows and columns of it where those of any
        scale are."""
        pane, bar = self._pane, self._pane.colorbar
        own = _axis_along(bar)
        figure = Figure(pane.figure.get_size_inches(), pane.figure.dpi)
        place = bar.ax.get_position()
        numbers = figure.colorbar(scale, cax=figure.add_axes(place), orientation=bar.orientation)
        axes = figure.add_axes(place)
        line = axes.xaxis if bar.orientation == "horizontal" else axes.yaxis
        for which in ("major", "minor"):
            style = own.get_tick_params(which)
            line.set_tick_params(which, **style)
            _axis_along(numbers).set_tick_params(which, **style)  # (as many as there is room for at that size)
        line.set_label_position(own.get_label_position())
        line.label.update_from(own.label)
        if bar.orientation == "vertical":
            pane.place_unit(line)
        bare = np.array(pane.canvas.buffer_rgba())
        self._inked = rows, columns = self._pixels_of(bar.ax)
        own.set_visible(False)
        try:
            bare[self._inked] = self._on_paper(drawn_apart(self._pane.figure, [bar.ax])[self._inked])
        finally:
            own.set_visible(True)
        if bar.orientation == "horizontal":
            return numbers, line, bare, (rows, slice(0, None))
        # (one at an end of the bar reaches over it, and a power of ten stands there)
        high = math.ceil(own.get_major_ticks(1)[0].label1.get_fontsize() * figure.dpi / 36)
        return numbers, line, bare, (slice(max(0, rows.start - high), rows.stop + high), slice(columns.start, None))

    # ---------------------------------------------------------- the canvas
    def _pixels_of(self, artist):
        """The rows and columns of the canvas ``artist`` is drawn in."""
        canvas = self._pane.canvas
        return pixels_in(artist.get_tightbbox(canvas.get_renderer()), np.asarray(canvas.buffer_rgba()).shape)

    def _on_paper(self, drawn):
        """Pixels ``drawn`` apart on the figure's colour (that of the
        canvas's corner)."""
        paper = np.asarray(self._pane.canvas.buffer_rgba())[0, 0].astype(np.uint16)
        pixels = drawn.astype(np.uint16)
        opacity = pixels[..., 3:]
        pixels[..., :3] = (pixels[..., :3] * opacity + paper[:3] * (255 - opacity) + 127) // 255
        pixels[..., 3] = paper[3]
        return pixels.astype(np.uint8)


def _paste(pixels, over):
    """Put what over_image gave, or None, over the ``pixels`` of the image."""
    if over is not None:
        rows, columns, ink, through = over
        pixels[rows, columns, :3] = (pixels[rows, columns, :3] * through + ink) // 255


def _axis_along(bar):
    """The axis with the numbers of a colorbar."""
    return bar.ax.xaxis if bar.orientation == "horizontal" else bar.ax.yaxis


def _copy_ticks(axis, line):
    """Put the ticks of a colorbar's ``axis`` on ``line``, an axis from 0 to
    1. Drawn there they take a fifth of the time: the scale of a stretch is
    slow, and Matplotlib works out the place of each tick some ten times."""
    to_line = axis.get_transform().transform
    low, high = to_line(axis.get_view_interval())
    for minor, formatter, put, name in (
        (False, axis.get_major_formatter(), line.set_major_locator, line.set_major_formatter),
        (True, axis.get_minor_formatter(), line.set_minor_locator, line.set_minor_formatter),
    ):
        ticks = axis.get_ticklocs(minor=minor)
        names = FixedFormatter(formatter.format_ticks(ticks))
        names.set_offset_string(formatter.get_offset())
        put(FixedLocator((np.asarray(to_line(ticks)) - low) / (high - low)))
        name(names)
    if axis.axis_name == "x":  # (a compare pane keeps those at the ends within its strip)
        for label, there in zip(axis.get_ticklabels(), line.get_ticklabels()):
            there.set_horizontalalignment(label.get_horizontalalignment())
    line.offsetText.set_visible(axis.offsetText.get_visible())
    line.set_label_text(axis.label.get_text())
