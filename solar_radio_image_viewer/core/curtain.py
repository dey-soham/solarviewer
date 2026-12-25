"""
Finished pictures on a pane's canvas, before its image.

A pane takes a fraction of a second to load and draw an image. Where images
come and go faster (a series played, a key held, the timeline dragged along),
the pane keeps the one it has, whole, and pictures of the others, made in
worker processes (processing/pictures.py), pass in front of it: on the pixels
of its canvas, and nowhere else. A picture brings what is of its image alone:
the image, its beam, its Sun with what is drawn on and round that, its title,
its scale on the colorbar. The rest of the drawing (the axes, the coordinate
grid, the scale bar, annotations) stays; the pane's own contours, which are
not of that image, are left out while it is there.
"""

import numpy as np
from matplotlib.backends.backend_agg import RendererAgg
from matplotlib.cm import ScalarMappable
from matplotlib.colors import to_rgba
from matplotlib.patches import Ellipse

from ..coordinates.sun_globe import pixels_of
from ..processing.image_meta import coordsys_from_record, plane_frequency
from ..processing.pictures import Place, pixel_box
from ..processing.plot_style import scaled_unit
from ..processing.sun_artists import NamedLines

FITTED_STRETCHES = ("zscale", "histeq")  # they find their scale in each image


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
        self._over = None  # what the drawing has over the image: see _drawn_over
        self._above = None  # the canvas above the image, without the title
        self._titled = None  # (the title, the rows and columns it is in) on the canvas
        self._bar = None  # the picture whose scale the colorbar on the canvas shows

    # ------------------------------------------------------------ pictures
    def show(self, picture, title):
        """Put ``picture`` on the canvas, under its ``title``."""
        self.picture, self.title = picture, title
        canvas = self._pane.canvas
        left, right, top, bottom = pixel_box(self.place)
        part = np.asarray(canvas.buffer_rgba())[top:bottom, left:right]
        part[...] = picture.pixels if picture.place == self.place else self._moved(picture, part.shape)
        self._draw_own(picture)
        if self._over is None:
            self._over, self._above = self._drawn_over()
        rows, columns, ink, through = self._over
        part[rows, columns, :3] = (part[rows, columns, :3] * through + ink) // 255
        self._draw_title(title)
        self._draw_bar(picture)
        canvas.update()

    def open(self):
        """No picture any more: the next drawing of the canvas has the pane's
        own image (nothing is drawn here)."""
        self.picture = None

    def redrawn(self):
        """The canvas was drawn afresh, with the pane's own image."""
        self._over = self._above = self._titled = self._bar = None
        self.place = self._place_now()
        if self.picture is not None:
            if self.place is None:
                self.picture = None
            else:
                self.show(self.picture, self.title)
        if self._pane.page is not None:
            self._pane.page.player.redrawn(self._pane)

    def _place_now(self):
        pane = self._pane
        ax = pane._nav_axes()
        if ax is None:
            return None
        frame, _unit = pane._view_kind()
        return Place(
            size=tuple(float(side) for side in pane.figure.get_size_inches()),
            dpi=float(pane.figure.dpi),
            box=tuple(float(side) for side in ax.get_position().extents),
            xlim=tuple(float(limit) for limit in ax.get_xlim()),
            ylim=tuple(float(limit) for limit in ax.get_ylim()),
            shape=tuple(pane.current_image_data.shape[:2]),
            frame=frame or "",
            turned=pane.converted_to()[0] is not None,
        )

    def _moved(self, picture, shape):
        """The pixels of a ``picture`` made for another view, where they lie
        in this one, till the one made for it is there."""
        old, new = picture.place, self.place
        pixels = np.empty(shape, dtype=np.uint8)
        pixels[...] = np.round(255 * np.array(to_rgba(self._pane.image_plot.axes.get_facecolor())))
        box, old_box = pixel_box(new), pixel_box(old)
        places = []
        for first, last, old_first, old_last, limits, old_limits in (
            (*box[2:], *old_box[2:], new.ylim[::-1], old.ylim[::-1]),
            (*box[:2], *old_box[:2], new.xlim, old.xlim),
        ):
            at = (np.arange(last - first) + 0.5) / (last - first)
            at = limits[0] + at * (limits[1] - limits[0])
            at = (at - old_limits[0]) / (old_limits[1] - old_limits[0]) * (old_last - old_first)
            places.append(np.floor(at).astype(int))
        rows, columns = places
        in_rows = np.flatnonzero((rows >= 0) & (rows < picture.pixels.shape[0]))
        in_columns = np.flatnonzero((columns >= 0) & (columns < picture.pixels.shape[1]))
        pixels[np.ix_(in_rows, in_columns)] = picture.pixels[np.ix_(rows[in_rows], columns[in_columns])]
        return pixels

    def fits(self, picture):
        """Whether ``picture`` can stand in the pane's drawing: it is of the
        product and unit the colorbar is of, and its sky lies under the grid
        and the ticks as the pane's image does, to a pixel of the screen (the
        images of a long series in RA/Dec follow the Sun). Others have to be
        drawn whole."""
        pane = self._pane
        if picture.whole or (picture.stokes, picture.unit) != (pane._range_stokes, pane.value_unit()):
            return False
        wcs = getattr(pane._nav_axes(), "wcs", None)
        if wcs is None:
            return True
        csys = coordsys_from_record(picture.csys_record)
        other = pane._build_display_wcs(csys, bool(picture.header), picture.header, csys, {"axisnames": csys.names()})
        if other is None:
            return False
        place = self.place
        left, right, _top, _bottom = pixel_box(place)
        scale = (right - left) / abs(place.xlim[1] - place.xlim[0])
        # (the corners of the view, and its middle)
        xs = np.array([place.xlim[0], place.xlim[1], place.xlim[0], place.xlim[1], np.mean(place.xlim)])
        ys = np.array([place.ylim[0], place.ylim[0], place.ylim[1], place.ylim[1], np.mean(place.ylim)])
        sky = other.wcs_pix2world(xs + picture.shift[0], ys + picture.shift[1], 0)
        there = wcs.wcs_world2pix(*sky, 0)
        off = scale * np.hypot(there[0] - xs, there[1] - ys)
        return bool(np.isfinite(off).any() and np.nanmax(off) <= 1)

    # ------------------------------------------------- what is of the image
    def _own(self, artist):
        """Whether ``artist`` of the pane's axes is of its own image alone."""
        return (
            getattr(artist, "_solar_disk", False)
            or getattr(artist, "_own_contour", False)
            or (isinstance(artist, Ellipse) and not getattr(artist, "_shape_annotation", False))
        )

    def _draw_own(self, picture):
        """The picture's beam and Sun, where the pane shows its own."""
        pane, ax = self._pane, self._pane.image_plot.axes
        artists, named = [], []
        if picture.beam is not None and pane.show_beam_checkbox.isChecked():
            artists.append(pane.beam_ellipse(ax, *picture.beam))
        sun = picture.sun and np.subtract(picture.sun, (*picture.shift, 0))
        disk = sun if pane.solar_disk_auto_compute else (*pane.solar_disk_center, pane.disk_radius())
        if disk is not None and pane.show_solar_disk_checkbox.isChecked():
            artists += pane.disk_artists(*disk)
            frequency = plane_frequency(picture.header or None, picture.csys_record)
            named.append(pane.plasma_levels(*disk, frequency and frequency / 1e6))
        if picture.globe is not None and pane.show_sun_grid_checkbox.isChecked():
            globe, axes, zero = picture.globe
            # (their skies are the same to a pixel of the screen: see fits)
            wcs = pane._cached_wcs_obj
            off = sun[:2] - pixels_of(wcs, (globe.distance, 0.0, 0.0), axes)
            named.append(pane.sun_grid(globe, lambda points: pixels_of(wcs, points, axes) + off, zero))
        renderer = pane.canvas.get_renderer()
        for artist in artists:
            artist.axes = ax
            artist.set_figure(pane.figure)
            artist.set_transform(ax.transData)
            artist.set_clip_path(ax.patch)
            artist.draw(renderer)
        self._draw_named([lines for lines in named if lines is not None], renderer)

    def _draw_named(self, named, renderer):
        """Draw NamedLines of a picture: their names find room on the axes as
        those of the pane's own image do, which are not there meanwhile."""
        ax = self._pane.image_plot.axes
        own = [artist for artist in ax.artists if isinstance(artist, NamedLines)]
        for lines in own:
            lines.set_visible(False)
        named = [lines.on(ax) for lines in named]
        try:
            for lines in named:
                lines.draw_named(renderer)
        finally:
            for lines in named:
                lines.remove()
            for lines in own:
                lines.set_visible(True)

    def _drawn_over(self):
        """What the drawing has over the image and is not of the image: the
        rows and columns of its pixels in the picture, their colour times
        their opacity, and what they let through (of 255). And the canvas
        above the image without the title, where the ticks reach into it."""
        pane, ax = self._pane, self._pane.image_plot.axes
        image = pane.image_plot
        artists = [
            artist
            for artist in ax.get_children()
            if artist not in (image, ax.patch, ax.title, *ax.child_axes)
            and artist.get_zorder() >= image.get_zorder()
            and not artist.get_animated()
            and not self._own(artist)
        ]
        renderer = RendererAgg(*pane.figure.bbox.size, pane.figure.dpi)
        for artist in sorted(artists, key=lambda artist: artist.get_zorder()):
            artist.draw(renderer)
        left, right, top, bottom = pixel_box(self.place)
        drawn = np.asarray(renderer.buffer_rgba())
        above = drawn[:top].astype(np.uint16)
        bare = np.asarray(pane.canvas.buffer_rgba())[0, 0].astype(np.uint16)
        above[..., :3] = (above[..., :3] * above[..., 3:] + bare[:3] * (255 - above[..., 3:]) + 127) // 255
        above[..., 3] = bare[3]
        drawn = drawn[top:bottom, left:right]
        rows, columns = np.nonzero(drawn[..., 3])
        opacity = drawn[rows, columns, 3].astype(np.uint16)[:, None]
        over = rows, columns, drawn[rows, columns, :3] * opacity + 127, 255 - opacity
        return over, above.astype(np.uint8)

    def _draw_title(self, text):
        pane, title = self._pane, self._pane.image_plot.axes.title
        text = "" if pane.compact_plot else pane._fit_title(text)
        shown = self._titled or (title.get_text(), self._pixels_of(title))
        if text == shown[0]:
            self._titled = shown
            return
        own = title.get_text()
        title.set_text(text)
        try:
            rows, columns = shown[1]
            rows = slice(rows.start, min(rows.stop, len(self._above)))
            np.asarray(pane.canvas.buffer_rgba())[rows, columns] = self._above[rows, columns]
            title.draw(pane.canvas.get_renderer())
            self._titled = text, self._pixels_of(title)
        finally:
            title.set_text(own)

    def _draw_bar(self, picture):
        """The colorbar with the scale of the picture, where that is not the
        one it has."""
        pane, bar = self._pane, self._pane.colorbar
        vmin, vmax, stretch, _gamma = pane._last_norm_params
        shown = self._bar.range if self._bar is not None else (vmin, vmax)
        if bar is None or (picture.range == shown and (stretch not in FITTED_STRETCHES or picture is self._bar)):
            return
        named = bar.ax.get_xlabel() if pane.compact_plot else bar.ax.get_ylabel()
        self._clear(self._pixels_of(bar.ax))
        try:
            pane.scale_colorbar(ScalarMappable(picture.norm, pane.image_plot.get_cmap()), stretch, *picture.range)
            if not pane.compact_plot and not pane.plot_style().get("colorbar_label"):
                bar.set_label(scaled_unit(bar, pane.display_unit()))
            bar.ax.draw(pane.canvas.get_renderer())
        finally:
            pane.scale_colorbar(pane.image_plot, stretch, vmin, vmax)
            bar.set_label(named)
        self._bar = picture

    # ---------------------------------------------------------- the canvas
    def _pixels_of(self, artist):
        """The rows and columns of the canvas ``artist`` is drawn in."""
        canvas = self._pane.canvas
        box = artist.get_tightbbox(canvas.get_renderer())
        height, width = np.asarray(canvas.buffer_rgba()).shape[:2]
        if box is None or not np.all(np.isfinite(box.extents)):
            return slice(0, 0), slice(0, 0)
        x0, y0, x1, y1 = box.extents
        return (
            slice(int(np.clip(height - y1 - 1, 0, height)), int(np.clip(height - y0 + 2, 0, height))),
            slice(int(np.clip(x0 - 1, 0, width)), int(np.clip(x1 + 2, 0, width))),
        )

    def _clear(self, pixels):
        """The canvas is bare there, in the figure's colour (its corner's)."""
        drawn = np.asarray(self._pane.canvas.buffer_rgba())
        drawn[pixels] = drawn[0, 0]
