"""
The plot as the window has it: the image as large as there is room for and in
the middle, what is written round it as quiet as the text of the window, and no
title (the header says what the image is). What the user has chosen in the plot
style is drawn as it was chosen; and a file has everything as a figure has it
(core/pane_figure.py, processing/figure_colours.py).

The room round the image does not depend on what the numbers are at the moment:
it stays where it is from one image to the next, and while one zooms.
"""

import re
from functools import lru_cache

import numpy as np
from matplotlib.colors import to_rgba
from matplotlib.contour import ContourSet
from matplotlib.patheffects import AbstractPathEffect
from matplotlib.ticker import ScalarFormatter
from matplotlib.transforms import ScaledTranslation

from ..processing.plot_style import DEFAULT_PLOT_SETTINGS, ground_is_dark, title_height
from ..processing.sky_view import in_degrees, pixel_scales, wcs_kind
from ..processing.sun_artists import LABEL_PT, casing, shade
from ..ui.styles import FONT_BODY, FONT_CAPTION, RADIUS, palette_for, theme_manager
from ..ui.widgets import short_power

# In points, of which the canvas has 100 pixels to 72: a pixel of a screen that is not scaled
PIXEL = 0.72
TEXT, TITLE = FONT_CAPTION * 96 / 72 * PIXEL, FONT_BODY * 96 / 72 * PIXEL  # as large as the text of the window
SIZES_THERE = TEXT, TITLE, LABEL_PT, LABEL_PT + 1, 8  # of all text that nobody chose a size for (8: of the contours)
LINE = 1.25  # how tall a line of text is, of its size
TICK, TICK_GAP = 4 * PIXEL, 3 * PIXEL  # how long a tick is, and how far its number is from it
NAME_GAP = 5 * PIXEL  # between the numbers of an axis and its name
EDGE = 6 * PIXEL  # blank along the edge of the canvas
OVER = 10 * PIXEL  # over the image: half of a number at its upper corner
BAR_GAP, BAR_WIDTH = 10 * PIXEL, 12 * PIXEL  # of the colorbar
STRIP_GAP, STRIP_HEIGHT = 5, 6  # of that over the image of a pane among others
# The widest number there is as a rule at the left of an image, by its sky, and
# beside its colorbar: a wider one pushes the name of the axis out
WIDEST = {"radec": "−00°00′", "solar": "−0000", None: "0000"}
FAR, WIDEST_FAR = 10_000, "−00000"  # so many arcseconds from the middle of the Sun it has a digit more
WIDEST_VALUE = "−0,000"

# How loud it is what lies over the image, the louder the more it says of the
# data: a grid stands back, white at half its strength at a third. All lines have
# a thin dark one beside them, so strong, by which they are seen on every colormap
GRID_SHADE, LIMB_SHADE, CONTOUR_CASING, BEAM_CASING = 0.25, 0.5, 0.6, 0.8
LEGEND_GROUND, LEGEND_EDGE = 0.6, 8 * PIXEL  # how dark that of the contours is, and how far from the frame

SIZES = tuple(name for name in DEFAULT_PLOT_SETTINGS if name.endswith("_fontsize"))
INK = {  # the colours of the plot that nobody has chosen, by the names of ui/styles.py
    "text_color": "text_2",
    "tick_color": "edge",
    "border_color": "line",
    "plot_bg_color": "canvas",
    "figure_bg_color": "canvas",
}


class _FaceOver(AbstractPathEffect):
    """A shape of a few pixels, which is all casing, has its face over that again:
    a small beam beside the image, in the dark window, was black on black."""

    def draw_path(self, renderer, gc, tpath, affine, rgbFace):
        renderer.draw_path(gc, tpath, affine, rgbFace)
        box = tpath.get_extents(affine)
        if min(box.width, box.height) < 2 * renderer.points_to_pixels(gc.get_linewidth()):
            face = renderer.new_gc()
            face.copy_properties(gc)
            face.set_linewidth(0)
            renderer.draw_path(face, tpath, affine, rgbFace)
            face.restore()


def screen_style(settings, dark, scale=1.0):
    """The plot ``settings`` as the window draws them, on a ``dark`` ground or a
    light one: what the user has left as it comes has the window's colours, text
    and lines. (Once a size of text is chosen, all are as they are set.)
    ``scale``: that of the display, on which a line is of whole pixels."""
    style, palette = dict(settings), palette_for("dark" if dark else "light")
    line = max(1, round(scale)) / scale * PIXEL
    thin = {"border_width": line, "tick_width": line, "tick_length": TICK}
    if all(style[name] == DEFAULT_PLOT_SETTINGS[name] for name in SIZES):
        thin.update(dict.fromkeys(SIZES, TEXT), title_fontsize=TITLE)
    style.update({name: size for name, size in thin.items() if style[name] == DEFAULT_PLOT_SETTINGS[name]})
    if style["text_color"] == "auto":
        style.update(name_color=palette["text_3"], title_color=palette["text"])
    style.update({name: palette[colour] for name, colour in INK.items() if style[name] == "auto"})
    style["tick_pad"] = TICK_GAP
    return style


@lru_cache(maxsize=256)
def _width_of(text, points):
    """How wide ``text`` of that size is, in points."""
    from matplotlib.backends.backend_agg import RendererAgg
    from matplotlib.font_manager import FontProperties

    return RendererAgg(1, 1, 144).get_text_width_height_descent(text, FontProperties(size=points), False)[0] / 2


def _widest_number(wcs):
    """The widest number at the left of an image with this ``wcs``, as a rule. (By all of the
    image, not by what is seen of it: the name of the axis stays where it is.)"""
    kind = wcs_kind(wcs)
    if kind == "solar" and wcs.pixel_shape and not in_degrees(wcs):
        if max(np.multiply(wcs.pixel_shape, pixel_scales(wcs))) * 3600 >= 2 * FAR:
            return WIDEST_FAR
    return WIDEST[kind]


def as_in_window(number):
    """The text of a ``number`` as the window writes them: "−2,500", "1.5e6"."""
    return re.sub(r"(?<![\d.,])\d{4,}", lambda digits: f"{int(digits[0]):,}", short_power(number)).replace("-", "−")


class _AsInWindow(ScalarFormatter):
    """The numbers beside a colorbar, so written."""

    def __call__(self, x, pos=None):
        return as_in_window(super().__call__(x, pos))


def _out(style):
    """How far the ticks of a plot in this ``style`` stand out, in points."""
    return {"out": 1.0, "inout": 0.5}.get(style["tick_direction"], 0.0) * style["tick_length"]


def _ticks_at_numbers(ax):
    """Ticks only where the numbers of the WCSAxes ``ax`` are, not on all four sides."""
    for coord in ax.coords:
        sides = coord.get_ticklabel_position()
        # ("#": where astropy puts them as it draws; older versions have no such thing)
        coord.set_ticks_position(["#"] if "#" in sides else sides)


class ScreenPlotMixin:
    """The plot of a pane on the screen: its style, the room round its image and
    the places of the names of its axes.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``compact_plot``, ``figure``, ``grid_style``, ``image_plot``, ``pane_axes``,
    ``pane_colorbar``, ``plot_settings``, ``plot_style``, ``_size_of_strip``,
    ``whole_extent``
    """

    # (a figure that is saved is not: core/pane_figure.py)
    on_screen = True

    @property
    def plot_is_dark(self):
        """Whether the plot has the colours of the dark theme: as the window,
        unless the user has given it a ground of its own."""
        return ground_is_dark(self.plot_settings, theme_manager.is_dark)

    def drawn_style(self):
        """The plot style as it is drawn: the pane's own for a file, on the
        screen with what is of the screen."""
        style = self.plot_style()
        return screen_style(style, self.plot_is_dark, self.figure.dpi / 100) if self.on_screen else style

    # ---------------------------------------------- what lies over the image
    def with_shade(self, style, strength=LIMB_SHADE):
        """The ``style`` of lines, on the screen with their shade."""
        return {**style, "shade": strength} if self.on_screen else dict(style)

    def as_a_grid(self, style):
        """The ``style`` of a grid: on the screen it stands back."""
        return self.with_shade({**style, "alpha": style["alpha"] ** 1.5} if self.on_screen else style, GRID_SHADE)

    def grid_lines(self):
        """What the lines of the coordinate grid are drawn with."""
        style = self.as_a_grid(self.grid_style)
        strength = style.pop("shade", 0)
        if strength:
            style.update(linewidth=PIXEL, path_effects=shade(style["color"], strength))
        return style

    def give_shade(self, artist, color):
        """Give the ``artist``, a line in ``color``, its shade on the screen."""
        if self.on_screen:
            artist.set_path_effects(shade(color, LIMB_SHADE))

    def case_contours(self, ax):
        """On the screen a casing for the contours on ``ax`` (those of a
        composite have one in any case) and for the lines of their legend: that has
        a dark ground of its own, in either theme, a little away from the frame."""
        if not self.on_screen:
            return
        for drawn in ax.collections:
            if isinstance(drawn, ContourSet) and not getattr(drawn, "_of_composite", False) and len(drawn.get_edgecolor()):
                look = drawn.get_edgecolor()[0], max(drawn.get_linewidth()), CONTOUR_CASING
                drawn.set_path_effects(casing(*look))
                for text in getattr(drawn, "labelTexts", ()):
                    text.set_path_effects(casing(*look))
        legend = ax.get_legend()
        if legend is None:
            return
        for line in legend.get_lines():
            line.set_path_effects(casing(line.get_color(), line.get_linewidth(), CONTOUR_CASING))
        for text in legend.get_texts():
            text.set_color("white")
        ground = legend.get_frame()
        ground.set(facecolor="black", edgecolor="none", alpha=LEGEND_GROUND)
        ground.set_boxstyle("round", pad=0, rounding_size=RADIUS * PIXEL / legend._fontsize)  # (as the notes: picture_notes.py)
        legend.borderaxespad = LEGEND_EDGE / legend._fontsize

    @staticmethod
    def sharpen(beam):
        """Have the ``beam`` seen: its casing in full, however faint the beam is."""
        faint = beam.get_alpha()
        beam.set(alpha=None, facecolor=to_rgba(beam.get_facecolor(), faint))
        beam.set_edgecolor(to_rgba(beam.get_edgecolor(), max(faint, BEAM_CASING)))
        beam.set_path_effects([_FaceOver()])
        return beam

    # ------------------------------------------------------------- its place
    def _rooms(self, style):
        """(what the numbers, the name and the ticks take at the left of the
        image, under it and beside its colorbar), each as (to the middle of the
        name, in all), in points."""
        axes = self.figure.axes[0] if self.figure.axes else None
        number, name = style["axis_tick_fontsize"], style["axis_label_fontsize"]
        value, unit = style["colorbar_tick_fontsize"], style["colorbar_label_fontsize"]
        widest = _widest_number(getattr(axes, "wcs", None))
        tick = _out(style) + TICK_GAP
        across = tick + _width_of(widest, number) + NAME_GAP + LINE * name / 2
        down = tick + LINE * number + LINE * name / 2
        beside = BAR_GAP + BAR_WIDTH + tick + _width_of(WIDEST_VALUE, value) + NAME_GAP + LINE * unit / 2
        return (
            (across, across + LINE * name / 2 + EDGE),
            (down, down + LINE * name / 2 + EDGE / 2),
            (beside, beside + LINE * unit / 2 + EDGE),
        )

    def _screen_margins(self, middle=True):
        """The margins that leave the image all the room there is but for what is
        written round it; ``middle``: with it in the middle of the canvas, where
        there is room for that."""
        style = self.drawn_style()
        width, height = self.figure.get_size_inches() * 72
        (_name, left), (_name, bottom), (_name, right) = self._rooms(style)
        title = self.figure.axes[0].get_title() if self.figure.axes else ""
        top = OVER + (title_height(style, title.count("\n") + 1) if title.strip() else 0)
        if self.compact_plot:
            right = OVER if self.pane_axes else EDGE
            left, bottom, top = (left, bottom, OVER) if self.pane_axes else (EDGE, EDGE, EDGE)
            if self.pane_colorbar:
                top += STRIP_GAP + STRIP_HEIGHT + LINE * self._size_of_strip() + EDGE / 2
        # (a canvas may be hardly larger than its text)
        left, right = min(left, 0.35 * width), min(right, 0.4 * width)
        bottom, top = min(bottom, 0.3 * height), min(top, 0.3 * height)
        if middle:
            left, right = self._in_the_middle(left, right, width, height - bottom - top)
        # (from pixel to pixel: a frame and the edge of an image between two are blurred)
        dot = 72 / self.figure.dpi
        left, right, bottom, top = (round(room / dot) * dot for room in (left, right, bottom, top))
        return {
            "pad_left": left / width, "pad_right": 1 - right / width,
            "pad_top": 1 - top / height, "pad_bottom": bottom / height,
        }

    def _in_the_middle(self, left, right, width, tall):
        """The margins at the left and the right, at least as large as these,
        that have the image in the middle of the canvas, or as near as they let
        it without being smaller. (The whole image, wherever one has zoomed to.)
        ``tall``: the room there is for its height."""
        if self.image_plot is None or self.image_plot.axes is None:
            return left, right
        x0, x1, y0, y1 = self.whole_extent()
        wide = min(width - left - right, tall * (x1 - x0) / (y1 - y0))
        beside = (width - wide) / 2
        if beside >= max(left, right):
            return max(left, right), max(left, right)  # (it stays there when the view is wider)
        left = float(np.clip(beside, left, width - right - wide))
        return left, width - left - wide

    def _settle_on_screen(self, ax, bar):
        """Have the names of the axes, and the unit beside the colorbar, stand at
        one place, whatever the numbers are; and ticks only at the numbers."""
        ax.patch.set_linewidth(0)  # (astropy draws a white line round it)
        if self.compact_plot and not self.pane_axes:
            return
        style = self.drawn_style()
        (across, _all), (down, _all), _beside = self._rooms(style)
        if hasattr(ax, "coords"):
            from ..processing.still_name import keep_still

            keep_still(ax, across, down, NAME_GAP / 2)
            for coord in ax.coords:
                if coord.get_axislabel() not in (style["xlabel"], style["ylabel"]):  # (one that was typed)
                    coord.set_axislabel(coord.get_axislabel().replace("Right Ascension", "Right ascension"))
            if style["tick_direction"] == "out":
                _ticks_at_numbers(ax)
        else:
            half = LINE * style["axis_label_fontsize"] / 2
            points = ax.figure.dpi_scale_trans
            ax.xaxis.set_label_coords(0.5, 0, ax.transAxes + ScaledTranslation(0, -(down - half) / 72, points))
            ax.yaxis.set_label_coords(0, 0.5, ax.transAxes + ScaledTranslation(-(across - half) / 72, 0, points))
        if bar is not None and bar.orientation == "vertical":
            self.write_as_in_window(bar)
            self.place_unit(bar.ax.yaxis)

    def write_as_in_window(self, bar):
        """Have the colorbar ``bar`` write its numbers so, on the screen."""
        if self.on_screen and type(bar.formatter) is ScalarFormatter:  # (one of a log scale has powers of ten)
            bar.formatter.__class__ = _AsInWindow

    def place_unit(self, axis):
        """The same for the unit at the ``axis`` of a colorbar."""
        style = self.drawn_style()
        (_name, _all), (_name, _all), (beside, _all) = self._rooms(style)
        half = LINE * style["colorbar_label_fontsize"] / 2
        out = (beside - BAR_GAP - BAR_WIDTH - half) / 72
        axis.set_label_coords(
            1, 0.5, axis.axes.transAxes + ScaledTranslation(out, 0, axis.axes.figure.dpi_scale_trans)
        )
