"""
What a pane shows, drawn on another figure than the one on the screen: for a
file, for the clipboard, as one panel of several.

:func:`draw_pane` is the one way there. It has the pane's own drawing
(RenderingMixin.draw_plot) done on the figure given, by a stand-in for the pane.
So whatever a pane draws is there too, by the same rules, without being named
here; and the pane, its canvas and the window stay as they are.
"""

import copy
from inspect import getattr_static
from types import FunctionType, MethodType
from typing import NamedTuple

import numpy as np
from matplotlib.patches import Ellipse, Rectangle

from ..processing.figure_colours import look
from ..processing.plot_style import ground_is_dark
from ..tools.fitting import ellipse_outline
from ..tools.preview import contrast_colors, halo
from ..tools.roi_stats import Region, name_place, names_shown
from ..ui.busy import busy


class Shown(NamedTuple):
    """What is drawn of a pane besides its image. The beam and the overlays are
    those the pane has on; its regions are drawn as they are on the screen."""

    title: bool = True
    axes: bool = True
    colorbar: bool = True
    beam: bool = True
    overlays: bool = True  # (with the annotations, the measured lines and what the window Light curves has there)
    regions: bool = False


AS_ON_SCREEN = Shown()
SMALLEST_LETTERS = 6  # points: what is written on an image is made no smaller than that to have room there
BEAM, DISK = "show_beam_checkbox", "show_solar_disk_checkbox"


def _switches(pane):
    """The switches of the pane's beam and overlays, by the names of their attributes."""
    while isinstance(pane, Stead):
        pane = pane.pane
    return {name: box for name, box in vars(pane).items() if name.startswith("show_") and name.endswith("_checkbox")}


def there_is(pane):
    """What of Shown ``pane`` has to show: a beam there is and is switched on,
    any overlay that is on, a region."""
    marks = pane.shape_annotations, pane.text_annotations, pane.arrow_annotations, pane._ruler_ends, pane._profile_cut
    marks += tuple(layer.shows() for layer in pane.series_layers)
    marks += (pane.disk_is_drawn(),)  # (the edge that a composite has is part of it)
    return Shown(
        title=pane.plot_style()["title"] != " ",
        beam=bool(pane.psf) and pane.show_beam_checkbox.isChecked(),
        overlays=any(marks) or any(
            box.isEnabled() and box.isChecked() for name, box in _switches(pane).items() if name not in (BEAM, DISK)
        ),
        regions=bool(pane.regions),
    )


def draw_pane(pane, figure, dark=False, shown=AS_ON_SCREEN):
    """Draw what ``pane`` shows on ``figure``, an empty Figure or SubFigure: its
    image in its range, colours and view, and of the rest what ``shown`` says.
    The pane has to have drawn its image, or to be an Unopened. Returns the
    stand-in that drew: a pane of its own, with its ``figure``, ``image_plot``
    and ``colorbar``."""
    with busy(), look(dark):  # (a plot of the pane that is due is drawn on the way in)
        return draw_in_look(pane, figure, dark, shown)


def draw_in_look(pane, figure, dark, shown, compact=False):
    """The same, for who has set the ``look`` and drew the pane. ``compact``: as a
    pane of a compare page has it, if it is one."""
    drawing = _StandIn(pane, figure, dark, shown, compact)
    norm, *how = pane.as_drawn() if isinstance(pane, Stead) else _as_drawn(pane)
    # (a norm of its own: it tells its image of every change; and a PDF or
    # SVG has the image in its own pixels)
    drawing.draw_plot(copy.deepcopy(norm), *how, interpolation="none")
    if isinstance(pane, Stead) and pane.closer is not None:
        pixels, extent = pane.closer
        drawing.image_plot.set_data(pixels)
        drawing.image_plot.set_extent(extent)
    if shown.regions:
        _draw_regions(drawing)
    _leave_out_of_view(drawing.image_plot.axes)
    return drawing


def _as_drawn(pane):
    """What draw_plot was told for the image on the screen: its norm, colormap,
    stretch, vmin, vmax and limits."""
    image, axes = pane.image_plot, pane.image_plot.axes
    vmin, vmax, stretch, _gamma = pane._last_norm_params
    return image.norm, image.get_cmap(), stretch, vmin, vmax, (axes.get_xlim(), axes.get_ylim())


class _Switch:
    """A switch of the pane as it is now. What the drawing says of it (that it is
    of no use for this image) is for the one in the window."""

    def __init__(self, on):
        self._on = on

    def isChecked(self):
        return self._on

    def setEnabled(self, _on):
        pass

    def setToolTip(self, _tip):
        pass


class Stead:
    """Something in the place of ``pane`` (which may be such a thing itself): it
    has all that the pane has, and the pane's methods work on it; but what they
    set is set here, and nothing they say comes to the window."""

    def __init__(self, pane):
        self.pane = pane

    def __getattr__(self, name):  # (of what is not set here)
        pane = self.__dict__["pane"]
        while isinstance(pane, Stead):
            if name in vars(pane):
                return vars(pane)[name]
            pane = vars(pane)["pane"]
        made = getattr_static(type(pane), name, None)
        if isinstance(made, property):
            return made.fget(self)
        if isinstance(made, FunctionType) and name not in vars(pane):
            return MethodType(made, self)
        return getattr(pane, name)

    def show_status_message(self, *_args, **_kwargs):
        pass

    def show_observation_time(self, _time):
        pass

    def say_edge(self, _drawn):
        pass


class _StandIn(Stead):
    """Takes the place of ``pane`` while it is drawn on ``figure``."""

    def __init__(self, pane, figure, dark, shown, compact):
        super().__init__(pane)
        self.on_screen = False
        self.figure = figure
        self.canvas = figure.canvas
        self.plot_is_dark = ground_is_dark(pane.plot_settings, dark)
        self.compact_plot = pane.compact_plot and compact
        self.plot_axes = shown.axes
        self.plot_colorbar = shown.colorbar
        self.plot_settings = dict(pane.plot_settings)
        if not shown.title:
            self.plot_settings["title"] = " "  # (as one is left out in the plot style)
            self._labels_were_of = {name: of for name, of in pane._labels_were_of.items() if name != "title"}
        for name, box in _switches(pane).items():
            wanted = shown.beam if name == BEAM else shown.overlays
            setattr(self, name, _Switch(wanted and box.isChecked()))
        self._composite_room = None  # (the key of a composite takes the room it needs)
        # The pane's own marks are on its own axes, and have to stay there
        self._ruler_marks, self._profile_marks = [], []
        if not shown.overlays:
            self._ruler_start = self._ruler_ends = self._profile_start = self._profile_cut = None
            self.shape_annotations, self.text_annotations, self.arrow_annotations = [], [], []
            self.series_layers = ()
        self.settings_windows, self.overlay_cards = {}, {}  # (they show what the pane's own drawing found)


def _draw_regions(drawing):
    """The regions as RegionLayer paints them over the canvas, in the colours
    of their curves while the window Light curves is open; one that it measures
    elsewhere in this image is there too, and has its colour and its name there."""
    axes = drawing.image_plot.axes
    line, shadow = contrast_colors(drawing)
    marks = drawing.region_marks or {}

    def draw(region, colour):
        x1, y1, x2, y2 = region.corners
        kind, at = (Rectangle, region.outline()[0]) if region.shape == "rect" else (Ellipse, ((x1 + x2) / 2, (y1 + y2) / 2))
        return axes.add_patch(kind(
            at, x2 - x1, y2 - y1, angle=region.angle, fill=False, linewidth=0.9, alpha=0.85, edgecolor=colour,
            path_effects=halo(shadow, 0.9), zorder=11,
        ))

    for region in drawing.regions:
        if region.away:
            continue
        mark = marks.get(region.key)
        if mark is not None and mark.placed is not None:
            draw(region, line)
            corners, angle = mark.placed
            region = Region(region.shape, corners, region.key, angle, region.name)
        draw(region, line if mark is None else mark.colour)._region = region  # (write_region_names)
    for region, (middle, along, across) in drawing.fits.ellipses(drawing.current_image_data):
        # (the source fitted in it, with its axes)
        mark = marks.get(region.key)
        parts = ellipse_outline((middle, along, across)), [middle - along, middle + along], [middle - across, middle + across]
        for part in parts:
            axes.plot(*np.transpose(part), color=line if mark is None else mark.colour, linewidth=0.7, alpha=0.85,
                      path_effects=halo(shadow, 0.7), zorder=11, scalex=False, scaley=False)


def write_region_names(drawing, taken=()):
    """The names of the regions drawn, where they have them on the screen:
    written once the figure has its size, which says what there is room for.
    ``taken``: where something else is, as tools.roi_stats.name_place has it."""
    axes = drawing.image_plot.axes
    outlines = [patch for patch in axes.patches if getattr(patch, "_region", None)]
    if not outlines or not (drawing.region_marks or names_shown(drawing)):
        return
    _line, shadow = contrast_colors(drawing)
    axes.apply_aspect()
    gap = 2.5 / 72 * axes.figure.dpi
    written = list(taken)
    for outline in outlines:
        region = outline._region
        name = axes.text(
            0, 0, region.name, color=outline.get_edgecolor()[:3], va="bottom", parse_math=False,
            fontsize=drawing.plot_settings["axis_tick_fontsize"], path_effects=halo(shadow, 1.4), zorder=12,
        )
        name._region = region
        size = name.get_window_extent()
        width, height = size.width, size.height
        place = name_place(
            axes.transData.transform(region.outline()), axes.bbox.extents, (width, height), gap, taken=written
        )
        if place is None:
            name.remove()
        else:
            name.set_position(axes.transData.inverted().transform(place))
            written.append((*place, place[0] + width, place[1] + height))


def bring_in_labels(drawing):
    """What the user has written on the image, where it goes beyond the edge of that because
    the letters are larger there than on the screen: moved in until it is whole, and smaller if
    it is longer than the image is wide. (Cut off, "Radio source" was "Radio sourc".) Once the
    figure has its size, too."""
    axes = drawing.image_plot.axes
    axes.apply_aspect()
    view, gap = axes.bbox, 1.5 / 72 * axes.figure.dpi

    def way_in(low, high, first, last):
        return max(first + gap - low, min(0, last - gap - high))  # (its beginning, where all of it has no room)

    for text in axes.texts:
        if not hasattr(text, "_annotation") or not text.get_text() or not text.get_visible():
            continue
        box = text.get_window_extent()
        if box.x0 >= view.x0 and box.x1 <= view.x1 and box.y0 >= view.y0 and box.y1 <= view.y1:
            continue
        if box.width > view.width - 2 * gap:
            text.set_fontsize(max(SMALLEST_LETTERS, text.get_fontsize() * (view.width - 2 * gap) / box.width))
            box = text.get_window_extent()
        x, y = axes.transData.transform(text.get_position())
        x, y = x + way_in(box.x0, box.x1, view.x0, view.x1), y + way_in(box.y0, box.y1, view.y0, view.y1)
        text.set_position(axes.transData.inverted().transform((x, y)))


def _leave_out_of_view(axes):
    """Matplotlib writes a text beyond the view all the same, and draws an arrow
    from there: over what stands beside the image on a page, or over the next
    image."""
    (x0, x1), (y0, y1) = (sorted(ends) for ends in (axes.get_xlim(), axes.get_ylim()))
    for text in axes.texts:
        x, y = text.get_position()
        if getattr(text, "arrow_patch", None) is not None:
            text.arrow_patch.set_clip_box(axes.bbox)
        elif text.get_transform() == axes.transData and not (x0 <= x <= x1 and y0 <= y <= y1):
            text.set_visible(False)
