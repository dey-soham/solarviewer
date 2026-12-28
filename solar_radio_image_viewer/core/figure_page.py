"""
A page for a file: one pane, or several as the panels of one figure, those of a
compare page or images that are not open (core/unopened.py).

Each pane draws itself on its panel (core/pane_figure.py), with its text, lines
and gaps as they are on the screen. Then it is measured how much room what
stands round the images takes, and the images get all the rest: nothing is cut
off, and nothing is blank that need not be. What the panels have in common is
written once. The page is written larger or smaller for text of the size wanted
(processing/figure_files.py).

Many images take a second or two: page_in_steps draws them bit by bit, for a
window that goes on answering meanwhile.
"""

import itertools
import math
import re
from string import ascii_lowercase
from typing import Mapping, NamedTuple

import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure, SubplotParams

from ..processing.contour_layers import colour_legend
from ..processing.figure_files import MOST_PIXELS, pixels, pixels_in_steps, size_in_pixels, write_figure
from ..processing.plot_style import clear_figure, strip_beside
from ..tools.preview import contrast_colors, halo
from ..ui.busy import busy
from .pane_figure import AS_ON_SCREEN, draw_in_look, look, write_region_names
from .rendering import CB_GAP_PT, CB_WIDTH_PT

INCH = 25.4  # mm

# In inches of the page as it is drawn
EDGE = 3 / 72  # blank round the page
GAP = 10 / 72  # blank between two panels
NAME_GAP = 6 / 72  # and between the panels and what is written for several of them
SMALLEST_IMAGE = 0.5
TALLEST = 250 / INCH  # a page whose height nobody chose, as it is written
# What stands round an image in the usual style (as _Panel.measure has it): with
# this for a first guess it is measured at nearly the size it ends up in
USUAL = np.array([44, 69.4, 17.6, 38.9, 0]) / 72
TICKS = 3 / 72  # what is left at a side without numbers
# For columns_for: the usual room between two columns and two rows of images of
# one field; an image narrower than this has none for its time in the corner
BETWEEN = 22 / 72, 17 / 72
SNUG = 1.0
HALF_A_PAGE = 120 / INCH  # how tall a page of many images is best, as it is written
MEASURED = 0.2  # inches: no image is placed with a longer side smaller than this, to be measured
CORNER = 0.58, -0.5  # how far from the corner of its image a letter is, of its size
# What is in the corner of an image is written so much smaller for it to stay on
# one line; and no smaller than this if a word alone is too long
A_LITTLE_SMALLER, SMALLEST_TEXT = 0.85, 0.6
HARDLY_SMALLER = 0.95  # what is said of images is not said where it leaves them less of their size

WORDS = re.compile(r"(?<!\d) | (?=\d)")  # where a title may be broken: a number keeps its unit


class NoRoom(Exception):
    """What stands round the images leaves no room for them."""


class Words(NamedTuple):
    """What a page says of images that have no titles of their own."""

    title: str = ""  # over them all
    corners: Mapping = {}  # pane -> the facts in the corner of its image, after its letter
    heads: tuple = ()  # over the columns
    sides: tuple = ()  # beside the rows


class Page:
    """A page that is drawn: ``width`` x ``height`` in inches, as written."""

    def __init__(self, figure, scale, dark):
        self.figure = figure
        self._scale, self._dark = scale, dark
        self.width, self.height = figure.get_size_inches() * scale

    def size_in_pixels(self, dpi):
        return size_in_pixels(self.width, self.height, dpi)

    def most_dpi(self):
        """The resolution at which it has as many pixels as are drawn at most."""
        return math.sqrt(MOST_PIXELS / (self.width * self.height))

    def pixels(self, dpi, transparent=False):
        """The page at ``dpi``, as (rows, columns, RGBA) bytes."""
        with busy(), look(self._dark):
            return pixels(self.figure, self._scale, dpi, transparent)

    def pixels_in_steps(self, dpi, transparent=False):
        """The same as a generator, as page_in_steps."""
        return pixels_in_steps(self.figure, self._scale, dpi, transparent)

    def clear(self):
        """Give the memory of its images back: it is not shown any more."""
        for part in self.figure.subfigs:
            clear_figure(part)

    def write(self, path, kind, dpi, transparent=False):
        with busy(), look(self._dark):
            write_figure(self.figure, path, kind, self._scale, dpi, transparent)


def draw_page(
    places, text=None, width=None, height=None, dark=False, shown=AS_ON_SCREEN, letters=False, compact=False, words=None
):
    """The :class:`Page` with the panes of ``places`` (pane -> (row, column)),
    all of which have drawn their image.

    ``width`` and ``height`` in mm; without a width the images are as large as
    on the screen, and without a height the page is as tall as they need.
    ``text`` is the size of the axis labels in points (None: as on the screen),
    to which all other text keeps its proportion. ``letters``: (a), (b)… in the
    images. ``dark``, ``shown`` and ``compact`` as for draw_pane. ``words``
    stand on the page for the titles of the panes. Raises NoRoom if the text is
    too large for the page."""
    steps = page_in_steps(places, text, width, height, dark, shown, letters, compact, words)
    with busy(), look(dark):
        while True:
            try:
                next(steps)
            except StopIteration as done:
                return done.value


def page_in_steps(places, text, width, height, dark, shown, letters=False, compact=False, words=None):
    """The same as a generator, which draws a bit of the page each time and
    returns it in the end. To be run in the ``look(dark)``."""
    panes = list(places)
    scale = text / panes[0].plot_settings["axis_label_fontsize"] if text else 1.0
    wide = width / INCH / scale if width else None
    tall = height / INCH / scale if height else None
    on_screen = panes[0].image_plot.axes.get_window_extent().width / panes[0].figure.dpi / scale
    title, corners, heads, sides = words or Words()
    if words:
        shown = shown._replace(title=False)

    columns = {column: index for index, column in enumerate(sorted({column for _row, column in places.values()}))}
    rows = {row: index for index, row in enumerate(sorted({row for row, _column in places.values()}))}
    # (at 100 dpi Matplotlib's words are up to 2% narrower than they are
    # written: the longest one of a composite's key reached the edge)
    figure = Figure(((wide or 5 * len(columns)), (tall or 5 * len(rows))), dpi=300)
    FigureCanvasAgg(figure)
    parts = figure.subfigures(len(rows), len(columns), squeeze=False)
    panels = []
    for pane, (row, column) in places.items():
        part = parts[rows[row], columns[column]]
        # (Matplotlib's parts of a figure share its margins and have no size)
        part.subplotpars = SubplotParams()
        part.get_size_inches = lambda part=part: part.bbox.size / part.dpi
        drawing = draw_in_look(pane, part, dark, shown, compact)
        panels.append(_Panel(part, drawing, rows[row], columns[column]))
        yield
    for index, (pane, panel) in enumerate(zip(panes, panels)):
        letter = f"({ascii_lowercase[index]})" if letters and len(panels) > 1 else ""
        # (with more than a letter to say, it says it smaller)
        size = "axis_tick_fontsize" if words else "axis_label_fontsize"
        panel.write_corner(letter, corners.get(pane, ()), panel.drawing.plot_settings[size])
    _share_legends(panels)
    layout = _Layout(figure, panels, _share_colorbars(panels), wide, tall, on_screen, TALLEST / scale)
    layout.write_names(title, heads, sides)
    yield from layout.settle()
    # The page has the ground of the panes, and its parts have none: it
    # would cover a colorbar that goes along several of them
    figure.set_facecolor(panels[0].part.get_facecolor())
    for part in parts.flat:
        part.patch.set_visible(False)
    return Page(figure, scale, dark)


def _in_lines(facts, too_wide):
    """The ``facts`` on as many lines as it takes for none to be ``too_wide``
    (a function of the text): broken between the facts, and a fact that is too
    wide itself between its words."""

    def parts(fact):
        words = WORDS.split(fact)
        if len(words) < 2 or not too_wide(fact):
            return [fact]
        halves = [(" ".join(words[:at]), " ".join(words[at:])) for at in range(1, len(words))]
        one, other = min(halves, key=lambda pair: max(map(len, pair)))
        return parts(one) + parts(other)

    lines = []
    for at, fact in enumerate(facts):
        first, *others = parts(fact)
        if at and not too_wide(f"{lines[-1]} · {first}"):
            lines[-1] += f" · {first}"
        else:
            lines.append(first)
        lines += others
    return lines


def _fit_text(text, title, width, renderer):
    """Write the ``title`` as the Matplotlib ``text``, on as many lines as it
    takes to be no wider than ``width`` pixels."""

    def too_wide(line):
        text.set_text(line)
        return text.get_window_extent(renderer).width > width

    text.set_text("\n".join(line for part in title.split("\n") for line in _in_lines(part.split(" · "), too_wide)))


def columns_for(count, shape, wide, tall, scale, own_colorbars=False):
    """How many columns suit ``count`` images, ``shape`` times as tall as they
    are wide, on a page ``wide`` and ``tall`` (each 0 if it follows), in inches
    as it is drawn, ``scale`` times as large as it is written. On a page of a
    height chosen that is what makes them largest. On any other, what fills
    about half a page of paper and never more than one, with few places left
    empty and no image so small that its text does not fit. With
    ``own_colorbars`` there is one beside each image."""
    left, right, top, bottom, _title = USUAL
    wide = wide or 1.5 * tall or 180 / INCH / scale
    between = right + GAP + TICKS if own_colorbars else BETWEEN[0]

    def cost(columns):
        rows = math.ceil(count / columns)
        empty = (rows * columns - count) / columns
        image = (wide - left - right - (columns - 1) * between) / columns
        around = top + bottom + (rows - 1) * BETWEEN[1]
        if tall:
            return -min(image, (tall - around) / rows / shape), empty
        if image < SMALLEST_IMAGE:
            return math.inf, -image
        height = (rows * image * shape + around) * scale
        too_small = max(0, math.log(SNUG / image))
        return max(0, height - TALLEST), abs(math.log(height / HALF_A_PAGE)) + 1.2 * empty + 2 * too_small

    return min(range(1, count + 1), key=cost)


class _Panel:
    """A pane drawn on its ``part`` of the page."""

    def __init__(self, part, drawing, row, column):
        self.part, self.drawing = part, drawing
        self.row, self.column = row, column
        self.axes = drawing.image_plot.axes
        self.colorbar = drawing.colorbar
        (x0, x1), (y0, y1) = self.axes.get_xlim(), self.axes.get_ylim()
        self.shape = abs((y1 - y0) / (x1 - x0))  # the height of the image, of its width
        self._title = self.axes.get_title().strip()
        self.axes.title.set_text(self._title)  # (one left out is a space, which has a height)
        self.letter, self._facts, self.corner = "", (), None  # see write_corner
        self._without = {}  # side -> whether its numbers are left out, too
        # (the ground of a WCSAxes is at the image's first pixel until it is drawn)
        self.axes.patch.set_in_layout(False)
        if self.axes.get_legend() is not None:
            self.axes.get_legend().set_in_layout(False)  # (it is on the image: see fit_legend)
        # That of a composite has a key for a colorbar (in a small pane it is on the image)
        self.key = None if drawing.compact_plot or not drawing.plot_colorbar else drawing._composite_key

    def write_corner(self, letter, facts, size):
        """The ``letter`` of the image and the ``facts`` on it in its corner, in
        text of ``size``; see _Layout._fit_corners."""
        if not letter and not facts:
            return
        if self.key:
            self.key.corners = "upper right", "lower right"
        line, shadow = contrast_colors(self.drawing)
        self.letter, self._facts = letter, facts
        self.corner = self.axes.annotate(
            f"{letter} {' · '.join(facts)}".strip(), (0, 1), xycoords="axes fraction",
            xytext=np.multiply(CORNER, size), textcoords="offset points", ha="left", va="top",
            color=line, fontsize=size, path_effects=halo(shadow, 1.0), zorder=20,
        )
        self.corner.set_in_layout(False)  # (it comes to be within the image)

    def break_corner(self, renderer, apart):
        """Write it on as many lines as its image is wide enough for, the letter
        on one of its own if it is to stand ``apart``. Whether that is needed."""
        def too_wide(text):
            self.corner.set_text(text)
            return self.room_in_corner(renderer) < 1

        lines = _in_lines(self._facts, too_wide)
        if self.letter and lines and not apart and not too_wide(f"{self.letter} {lines[0]}"):
            lines[0] = f"{self.letter} {lines[0]}"
        elif self.letter:
            lines, apart = [self.letter, *lines], bool(lines)
        self.corner.set_text("\n".join(lines))
        return apart

    def room_in_corner(self, renderer):
        """How much room there is for it, of its width."""
        beside = 2 * CORNER[0] * self.corner.get_fontsize() * self.part.dpi / 72
        return (self.axes.bbox.width - beside) / self.corner.get_window_extent(renderer).width

    def fit_legend(self, renderer):
        """Have the legend of the contours no wider than the image, and under
        what is in the corner of that if it would lie over it."""
        legend, image = self.axes.get_legend(), self.axes.bbox
        if legend is None:
            return
        texts = legend.get_texts()
        size = texts[0].get_fontsize()
        around = 2 * legend.borderaxespad * size * self.part.dpi / 72
        fits = image.width / (legend.get_window_extent(renderer).width + around)
        if fits < 1:
            over = legend.get_zorder()
            legend = self.axes.legend(
                legend.legend_handles, [text.get_text() for text in texts], loc=self.drawing.contour_options["legend_loc"],
                fontsize=fits * size, framealpha=legend.get_frame().get_alpha(),
            )
            legend.set_zorder(over)
            colour_legend(legend)
        corner = self.corner.get_window_extent(renderer) if self.corner is not None else None
        if corner is not None and corner.overlaps(legend.get_window_extent(renderer)):
            legend.set_bbox_to_anchor((0, 0, 1, (corner.y0 - image.y0) / image.height), self.axes.transAxes)

    def measure(self, renderer):
        """What stands out from the image, in inches: at its left, right, top
        and bottom, less its title's width, and that width."""
        self.axes.apply_aspect()
        image = self.axes.bbox
        boxes = [self.axes.get_tightbbox(renderer, for_layout_only=True)]
        if self.colorbar is not None:
            boxes.append(self.colorbar.ax.get_tightbbox(renderer))
        left, right = min(box.x0 for box in boxes), max(box.x1 for box in boxes)
        low, high = min(box.y0 for box in boxes), max(box.y1 for box in boxes)
        if self.key is not None and self.key.apart:  # (it is under the image, as wide as the page lets it be)
            low = self.key.beside.get_window_extent(renderer).y0
        out = np.array([image.x0 - left, right - image.x1, high - image.y1, image.y0 - low]) / self.part.dpi
        return np.maximum([*out, self.size_of_title(renderer)[0]], 0)

    def room_beside_title(self, renderer):
        """How far its title may stand out over its image, in inches: up to a
        name beside that which is longer than the image is tall, the one of the
        axis at the left or that of the colorbar."""
        image, names = self.axes.bbox, []
        if hasattr(self.axes, "coords"):
            named = [c for c in self.axes.coords if c.get_axislabel() and "l" in c.get_axislabel_position()]
            # (older versions of astropy have it without the underscore)
            names += [getattr(c, "_axislabels", None) or c.axislabels for c in named]
        elif self.axes.get_ylabel():
            names.append(self.axes.yaxis.label)
        if self.colorbar is not None and self.colorbar.ax.get_ylabel():
            names.append(self.colorbar.ax.yaxis.label)
        boxes = [name.get_window_extent(renderer) for name in names]
        gaps = [max(image.x0 - box.x1, box.x0 - image.x1) for box in boxes if box.y1 > image.y1]
        return min(gaps, default=math.inf) / self.part.dpi

    def fit_title(self, width, renderer):
        """Write the title on as many lines as it takes to be no wider than
        ``width`` inches. Returns its (width, height)."""
        _fit_text(self.axes.title, self._title, width * self.part.dpi, renderer)
        return self.size_of_title(renderer)

    def size_of_title(self, renderer):
        box = self.axes.title.get_window_extent(renderer)
        return np.array([box.width, box.height]) / self.part.dpi if self.axes.get_title() else np.zeros(2)

    def names(self):
        """What is written at the axes, by the side of the image: "b", "l"."""
        if not hasattr(self.axes, "coords"):
            return {"b": self.axes.get_xlabel(), "l": self.axes.get_ylabel()}
        return {side: coord.get_axislabel() for coord in self.axes.coords for side in coord.get_axislabel_position()}

    def leave_out(self, side, numbers):
        """No name of the axis at ``side``, and with ``numbers`` none of those."""
        self._without[side] = numbers
        if not hasattr(self.axes, "coords"):
            along = {"b": "x", "l": "y"}[side]
            self.axes.set(**{f"{along}label": ""})
            self.axes.tick_params(axis=along, labelbottom=not numbers, labelleft=not numbers)
            return
        for coord in self.axes.coords:
            if side in coord.get_axislabel_position():
                coord.set_axislabel("")
                if numbers:
                    coord.set_ticklabel_visible(False)

    def is_like(self, other):
        """Whether what stands round this image is what stands round the other."""
        alike = all(
            getattr(self, name) == getattr(other, name) for name in ("_without", "_title", "colorbar", "key", "shape")
        )
        return alike and self.shows_field_of(other)

    def name_axes_as(self, other):
        """Have the names of the axes at the sides where they are of the other,
        which is like this one. (astropy finds these out as it measures.)"""
        if hasattr(self.axes, "coords"):
            for mine, others in zip(self.axes.coords, other.axes.coords):
                mine.set_axislabel_position(others.get_axislabel_position())

    def shows_field_of(self, other):
        """Whether the same numbers would stand at the same places."""
        mine, theirs = (
            np.array(list(itertools.product(panel.axes.get_xlim(), panel.axes.get_ylim()))).T for panel in (self, other)
        )
        wcs, others = (getattr(panel.axes, "wcs", None) for panel in (self, other))
        if (wcs is None) != (others is None):
            return False
        if wcs is not None:
            with np.errstate(all="ignore"):
                mine = np.array(others.world_to_pixel_values(*wcs.pixel_to_world_values(*mine)))
        return bool(np.all(np.abs(mine - theirs) <= np.ptp(theirs, axis=1, keepdims=True) / 500))


class _TallBar:
    """The colorbar of the ``panel`` as the one of several: right of all there is
    round the images of the last column, of which ``beside`` is one, and as tall
    as the rows ``first`` to ``last``, in which the axes ``along`` are."""

    def __init__(self, panel, beside, along, first, last):
        self.drawing, self.colorbar, self.axes = panel.drawing, panel.colorbar, panel.colorbar.ax
        self._beside, self._along = beside, along
        self.first, self.last = first, last
        self.stand(0)

    def is_like(self, _other):
        return False

    def stand(self, clear):
        """``clear``: how far what is beside those images reaches, in inches."""
        self.axes.set_axes_locator(strip_beside(self._beside, clear * 72 + CB_GAP_PT, CB_WIDTH_PT, self._along))

    def measure(self, renderer):
        """As of a panel: how wide it is with its text, and how far that
        reaches over it and under it."""
        box, strip = self.axes.get_tightbbox(renderer), self.axes.bbox
        out = np.array([0, box.x1 - strip.x0, box.y1 - strip.y1, strip.y0 - box.y0, 0])
        return np.maximum(out, 0) / self.axes.figure.dpi


def _share_colorbars(panels):
    """One colorbar for all the ``panels`` if theirs all say the same, or else
    one for each row if those of every row do. Beside the last of a single row
    it stays that panel's own; the others are returned as _TallBars."""
    rows = [list(row) for _at, row in itertools.groupby(sorted(panels, key=lambda panel: panel.row), lambda panel: panel.row)]
    shared = next((sets for sets in ([panels], rows) if all(_all_say_the_same(one) for one in sets)), [])
    if len(shared) == len(panels):
        return []  # (each has its own)
    last = max(panels, key=lambda panel: panel.column)
    bars = []
    for panels_of_one in shared:
        keeps = min(panels_of_one, key=lambda panel: (-panel.column, panel.row))
        for panel in panels_of_one:
            if panel is not keeps:
                panel.colorbar.ax.remove()
                panel.colorbar = None
        if len(rows) > 1:
            at = [panel.row for panel in panels_of_one]
            bars.append(_TallBar(keeps, last.axes, [panel.axes for panel in panels_of_one], min(at), max(at)))
            keeps.colorbar = None
    return bars


def _share_legends(panels):
    """A legend of contours that says what one before it does is left out."""
    said = set()
    for panel in panels:
        legend = panel.axes.get_legend()
        if legend is None:
            continue
        says = tuple(
            (text.get_text(), line.get_color(), line.get_linestyle(), line.get_linewidth())
            for text, line in zip(legend.get_texts(), legend.get_lines())
        )
        if says in said:
            legend.remove()
        said.add(says)


def _all_say_the_same(panels):
    return all(_say_the_same(panels[0].colorbar, panel.colorbar) for panel in panels)


def _say_the_same(one, other):
    """Whether two colorbars give every value the same colour, in one unit."""
    if one is None or other is None:
        return False
    if one is other:
        return True
    ends = one.norm.vmin, one.norm.vmax
    if ends != (other.norm.vmin, other.norm.vmax) or one.ax.get_ylabel() != other.ax.get_ylabel():
        return False
    values = np.linspace(*ends, 65)
    return np.array_equal(one.cmap(one.norm(values)), other.cmap(other.norm(values)))


class _Layout:
    """Where the ``panels`` stand on ``figure``. Their images are all of one
    width: on a page ``wide`` and ``tall`` (either may be None) the largest there
    is room for, and without a width that ``on_screen``. A page of no height
    chosen is no taller than ``tallest``. ``bars`` are their _TallBars."""

    def __init__(self, figure, panels, bars, wide, tall, on_screen, tallest):
        self.figure, self.panels, self.bars = figure, panels, bars
        self.wide, self.tall, self.on_screen, self.tallest = wide, tall, on_screen, tallest
        self.columns, self.rows = (1 + max(getattr(panel, at) for panel in panels) for at in ("column", "row"))
        self.shapes = np.array([max(panel.shape for panel in panels if panel.row == row) for row in range(self.rows)])
        # The texts for the axes of all the panels, by their side ("b", "l"), and for them all: over
        # them ("t"), and under them what their keys do not say ("k")
        self.names = {}
        self.heads, self.sides = [], []  # and over each column, beside each row
        self._title, self._told, self._strips = "", "", None  # see _measure_names

    def write_names(self, title, heads, sides):
        """The ``title`` of them all, the ``heads`` of the columns and what
        stands beside the rows."""
        settings, self._title = self.panels[0].drawing.plot_settings, title
        if title:
            self.names["t"] = self._write(title, settings["title_fontsize"], "center", "bottom")
        size = settings["axis_label_fontsize"]
        self.heads = [self._write(head, size, "center", "bottom") for head in heads] if any(heads) else []
        self.sides = [self._write(side, size, "left", "center", rotation=90) for side in sides] if any(sides) else []
        self._measure_names()

    def _write(self, text, size, ha, va, **how):
        color = self.panels[0].axes.title.get_color()
        return self.figure.text(0, 0, text, fontsize=size, color=color, ha=ha, va=va, **how)

    def settle(self):
        """Place them, with all that stands round them and on them. A generator:
        it does a bit of it each time."""
        out = np.array([USUAL] * (len(self.panels) + len(self.bars)))
        self._fit_keys(out)
        out = yield from self._settle_and_tell(out)
        self._mark_composites()
        # A composite whose image came out too small for any key on it has the
        # names of its colours beside it, if that leaves room for the images
        untold = [panel for panel in self.panels if panel.key and panel.key.drawing.paints and not panel.key.artists]
        for columns in (1, 0) if untold else ():
            for panel in untold:
                panel.key.stand(columns)
            try:
                yield from self._settle_images(out)
            except NoRoom:
                continue
            self._mark_composites()
            break
        self._fit_corners()
        renderer = self.figure.canvas.get_renderer()
        for panel in self.panels:
            corner = [panel.corner.get_window_extent(renderer).extents] if panel.corner is not None else []
            write_region_names(panel.drawing, corner)

    def _mark_composites(self):
        """Their names and beams, and a key on the image, stand where its size
        puts them."""
        for panel in self.panels:
            panel.drawing.mark_composite()

    def _settle_images(self, out):
        """Measure and place the images, until what stands round them (which
        depends a little on their size) has the room it takes. Returns that."""
        image = self._place(out)
        for again in range(5):
            before = image
            out = yield from self._measure()
            changed = not again and self._share_names(out)
            changed |= self._fit_titles(out)
            image = self._place(out)
            if abs(image - before) <= before / 100 and not changed:
                break
        if (self.wide or self.tall) and image < SMALLEST_IMAGE * min(1, 1 / self.shapes.max()):
            raise NoRoom()
        return out

    def _fit_corners(self):
        """What is in the corners of the images stays on one line, if need be a
        little smaller, or is broken, as it takes: in all of them alike."""
        renderer = self.figure.canvas.get_renderer()
        panels = [panel for panel in self.panels if panel.corner is not None]
        for broken in (False, True) if panels else ():
            if broken and any([panel.break_corner(renderer, apart=False) for panel in panels]):
                for panel in panels:
                    panel.break_corner(renderer, apart=True)
            fits = min(panel.room_in_corner(renderer) for panel in panels)
            if fits >= A_LITTLE_SMALLER:
                break
        for panel in panels if panels and fits < 1 else ():
            panel.corner.set_fontsize(max(fits, SMALLEST_TEXT) * panel.corner.get_fontsize())
        for panel in self.panels:
            panel.fit_legend(renderer)

    def _fit_keys(self, out):
        """How much the keys of composites say beside the images: all, but on a
        page of a width chosen no more than leaves the images half of it, or
        nearly the size they would have without. With nothing beside them the
        names are on the images. That of an image alone goes under it, whole, rather
        than say less. ``out`` follows."""
        beside = [(panel.key, takes) for panel, takes in zip(self.panels, out) if panel.key and panel.key.drawing.paints]

        def width_of_images(columns):
            for key, takes in beside:
                takes[1] = key.width(columns) / 72 if columns else 0
            return self._width_of_images(out)

        enough = min(0.98 * width_of_images(0), self.wide / 2 / self.columns) if self.wide else 0
        columns = next(columns for columns in (3, 2, 1, 0) if width_of_images(columns) >= enough)
        alone = len(self.panels) == 1
        if alone and beside and columns < 3 and not self.tall:
            key, page = beside[0][0], 72 * self.wide
            if key.wide_below(page) <= page:
                width_of_images(0)
                key.stand(3, below=True, apart=True)
                return
        for panel in self.panels:
            if panel.key and panel.key.drawing.paints:
                panel.key.stand(columns)
            elif panel.key:  # (of contours alone: beside the image is its colorbar)
                panel.key.stand(3 if alone else 0, below=alone)

    def _settle_and_tell(self, out):
        """Settle the images with what the keys of composites among several of them have
        no room for, as at what levels the contours are: once under all of them, as far as
        it is the same. Without it where it would take from the images, as it may on a page
        of a height chosen."""
        keys = [panel.key for panel in self.panels if panel.key and panel.key.columns < 3]
        if not self._tell_below(keys):
            return (yield from self._settle_images(out))
        try:
            settled = yield from self._settle_images(out)
            image = self._width_of_images(settled)
        except NoRoom:
            settled, image = out, 0
        text = self.names.pop("k")
        self._measure_names()
        if image > HARDLY_SMALLER * self._width_of_images(settled):
            self.names["k"] = text
            self._measure_names()
            return settled
        text.remove()
        for key in keys:
            key.leave_out("")
        return (yield from self._settle_images(out))

    def _tell_below(self, keys):
        """Write that, for the ``keys``. Whether there is anything to say."""
        if len(self.panels) < 2 or not keys:
            return False
        from ..processing.composite_words import foot_of_all

        self._told = foot_of_all([key.drawing.facts for key in keys], keys[0].kelvin)
        if not self._told:
            return False
        for key in keys:
            key.leave_out(self._told)
        if len(keys) < len(self.panels):  # (whose it is)
            letters = [panel.letter for panel in self.panels if panel.key in keys and panel.letter]
            self._told = f"{', '.join(letters)} {self._told}".lstrip()
        self.names["k"] = self.figure.text(0, 0, self._told, ha="left", va="bottom", **keys[0].small_print)
        self._measure_names()
        return True

    def _measure(self):
        renderer, out = self.figure.canvas.get_renderer(), []
        for part in (*self.panels, *self.bars):
            # (of many images of one field most have the same round them)
            like = next((at for at, other in enumerate(self.panels[: len(out)]) if part.is_like(other)), None)
            if like is None:
                out.append(part.measure(renderer))
                yield
            else:
                part.name_axes_as(self.panels[like])
                out.append(out[like])
        return np.array(out)

    def _share_names(self, out):
        """The name of an axis that all the panels have is written once for
        them all, and the numbers that a panel shares with the one below it, or
        at its left, there alone. ``out`` follows, nearly. Whether there was
        such a name."""
        names, at = [panel.names() for panel in self.panels], {(panel.row, panel.column): panel for panel in self.panels}
        size = self.panels[0].drawing.plot_settings["axis_label_fontsize"]
        shared = False
        for side in "bl" if len(self.panels) > 1 else "":
            name = names[0].get(side)
            if not name or any(others.get(side) != name for others in names):
                continue
            how = ("center", "bottom") if side == "b" else ("left", "center")
            self.names[side] = self._write(name, size, *how, rotation=0 if side == "b" else 90)
            shared = True
            for panel, takes in zip(self.panels, out):
                nearer = at.get((panel.row + 1, panel.column) if side == "b" else (panel.row, panel.column - 1))
                numbers = nearer is not None and panel.shows_field_of(nearer)
                panel.leave_out(side, numbers)
                place = "lrtb".index(side)
                takes[place] = TICKS if numbers else max(takes[place] - 1.5 * size / 72, TICKS)
        self._measure_names()
        return shared

    def _fit_titles(self, out):
        """Break the titles that are wider than there is room for over their
        image: all by the same width, so that they look alike. ``out`` follows,
        nearly. Whether any changed."""
        bare = out * (1, 1, 1, 1, 0)
        image = self._width_of_images(bare)
        lefts, rights, *_ = self._round(bare, image)
        page = self._page(bare, image)
        blank = max(self.wide - page, 0) if self.wide else 0
        renderer = self.figure.canvas.get_renderer()
        beside = min(panel.room_beside_title(renderer) for panel in self.panels)
        room = image + min(2 * min(*lefts, *rights) + blank / self.columns, 2 * beside)
        changed = False
        for panel, takes in zip(self.panels, out):
            _wide, before = panel.size_of_title(renderer)
            takes[4], tall = panel.fit_title(room, renderer)
            takes[2] += tall - before
            changed |= tall != before
        if "t" in self.names:
            before = self._size_of(self.names["t"])[1]
            width = ((self.wide or page) - 2 * EDGE) * self.figure.dpi
            _fit_text(self.names["t"], self._title, width, renderer)
            changed |= self._size_of(self.names["t"])[1] != before
        if "k" in self.names:  # (from the left edge of the images on)
            before = self._size_of(self.names["k"])[1]
            _fit_text(self.names["k"], self._told, (page - 2 * EDGE - lefts[0]) * self.figure.dpi, renderer)
            changed |= self._size_of(self.names["k"])[1] != before
        # What is written over a column or beside a row, no longer than that is
        self._shrink(self.heads, [image + GAP] * len(self.heads), 0)
        self._shrink(self.sides, image * self.shapes + GAP, 1)
        self._measure_names()
        return changed

    def _shrink(self, texts, rooms, along):
        """Write the ``texts`` smaller, all alike, if one is longer than its room."""
        if texts:
            fits = min(room / max(self._size_of(text)[along], 0.01) for text, room in zip(texts, rooms))
            size = self.panels[0].drawing.plot_settings["axis_label_fontsize"]
            for text in texts:
                text.set_fontsize(np.clip(text.get_fontsize() * fits, size / 2, size))

    def _size_of(self, text):
        """The (width, height) of a ``text`` on the page."""
        box = text.get_window_extent(self.figure.canvas.get_renderer())
        return np.array([box.width, box.height]) / self.figure.dpi

    def _measure_names(self):
        """How wide the strips are that what is written round the panels takes,
        outwards from them: at the left, over them and under them."""
        across = {"b": 1, "l": 0, "t": 1, "k": 1}
        names = {side: self._size_of(text)[across[side]] + NAME_GAP for side, text in self.names.items()}
        heads, sides = (
            max(self._size_of(text)[at] for text in texts) + NAME_GAP if texts else 0
            for texts, at in ((self.heads, 1), (self.sides, 0))
        )
        self._strips = (names.get("l", 0), sides), (heads, names.get("t", 0)), (names.get("b", 0), names.get("k", 0))

    def _round(self, out, image):
        """The room for what stands round images ``image`` wide: left and right
        of each column, over and under each row."""
        lefts, rights, tops, bottoms = (np.zeros(count) for count in (self.columns, self.columns, self.rows, self.rows))
        for panel, (left, right, top, bottom, title) in zip(self.panels, out):
            row, column = panel.row, panel.column
            over = (title - image) / 2  # (a title is centred over its image, and may stand out from it)
            lefts[column], rights[column] = max(lefts[column], left, over), max(rights[column], right, over)
            tops[row], bottoms[row] = max(tops[row], top), max(bottoms[row], bottom)
        for bar, (_left, _wide, over, under, _title) in zip(self.bars, out[len(self.panels) :]):
            tops[bar.first], bottoms[bar.last] = max(tops[bar.first], over), max(bottoms[bar.last], under)
        rights[-1] += self._width_of_bars(out)
        left, over, under = self._strips
        lefts[0] += sum(left)
        tops[0] += sum(over)
        bottoms[-1] += sum(under)
        return lefts, rights, tops, bottoms

    def _width_of_bars(self, out):
        return CB_GAP_PT / 72 + max(out[len(self.panels) :, 1]) if self.bars else 0

    def _page(self, out, image):
        """How wide a page with images ``image`` wide is."""
        lefts, rights, *_ = self._round(out, image)
        return 2 * EDGE + lefts.sum() + rights.sum() + (self.columns - 1) * GAP + self.columns * image

    def _width_of_images(self, out):
        """How wide the images can be; 0 where they have no room."""
        _lefts, _rights, tops, bottoms = self._round(out, 0)
        around = 2 * EDGE + tops.sum() + bottoms.sum() + (self.rows - 1) * GAP
        image = self.on_screen
        if self.wide:
            image, too_wide = 0, self.wide
            while too_wide - image > 0.01 / 72:
                middle = (image + too_wide) / 2
                if self._page(out, middle) > self.wide:
                    too_wide = middle
                else:
                    image = middle
        if self.tall or self.wide:
            tall = self.tall or max(self.tallest, around + SMALLEST_IMAGE)
            image = min(image, (tall - around) / self.shapes.sum())
        return max(image, 0)

    def _place(self, out):
        """Put the panels on a page of just their size, or in the middle of the
        one chosen. Returns how wide there is room for their images to be."""
        room = self._width_of_images(out)
        # (without room it can be measured, but nothing else)
        image = max(room, MEASURED * min(1, 1 / self.shapes.max()))
        lefts, rights, tops, bottoms = self._round(out, image)
        widths, heights = lefts + image + rights, tops + image * self.shapes + bottoms
        needed = np.array([widths.sum() + (self.columns - 1) * GAP, heights.sum() + (self.rows - 1) * GAP]) + 2 * EDGE
        size = np.array([self.wide or needed[0], self.tall or needed[1]])
        if image > room:
            size = np.maximum(size, needed)
        margin = (size - needed) / 2 + EDGE
        self.figure.set_size_inches(size)
        boxes = []
        for panel in self.panels:
            column, row = panel.column, panel.row
            x = margin[0] + widths[:column].sum() + column * GAP
            y = size[1] - margin[1] - heights[: row + 1].sum() - row * GAP
            # The parts meet half way between the panels, and the outer ones
            # reach to the edges of the page
            low = np.array([x - GAP / 2 if column else 0, y - GAP / 2 if row < self.rows - 1 else 0])
            high = np.array(
                [
                    x + widths[column] + GAP / 2 if column < self.columns - 1 else size[0],
                    y + heights[row] + GAP / 2 if row else size[1],
                ]
            )
            panel.part.bbox_relative.p0, panel.part.bbox_relative.p1 = low / size, high / size
            box = np.array([x + lefts[column], y + bottoms[row], image, image * self.shapes[row]])
            panel.axes.set_position((box - [*low, 0, 0]) / np.tile(high - low, 2))
            boxes.append(box)
        for bar in self.bars:
            bar.stand(rights[-1] - self._width_of_bars(out))
        self._place_names(np.array(boxes), size, margin, tops[0])
        return room

    def _place_names(self, boxes, size, margin, top):
        """Put what is written round the panels in the strips there are for it.
        ``boxes`` are those of the images, and ``top`` is the room over them."""
        (_name, side), (head, title), (_axis, told) = self._strips
        x, y, right = boxes[:, 0], boxes[:, 1], boxes[:, 0] + boxes[:, 2]
        over = y + boxes[:, 3]
        middle = {"b": (x.min() + right.max()) / 2, "l": (y.min() + over.max()) / 2}
        middle["t"] = middle["b"]
        for name, text in self.names.items():
            along, across = (1, 0) if name == "l" else (0, 1)
            # Along the middle of the images, but not beyond the page
            half = self._size_of(text)[along] / 2 + EDGE
            at = np.zeros(2)
            at[along] = x.min() if name == "k" else np.clip(middle[name], half, max(size[along] - half, half))
            at[across] = {
                "b": margin[1] + told, "l": margin[0] + side, "t": size[1] - margin[1] - title + NAME_GAP, "k": margin[1],
            }[name]
            text.set_position(at / size)
        for column, text in enumerate(self.heads):
            here = next(at for at, panel in enumerate(self.panels) if panel.column == column)
            text.set_position((np.array([(x[here] + right[here]) / 2, over.max() + top - head - title + NAME_GAP])) / size)
        for row, text in enumerate(self.sides):
            here = next(at for at, panel in enumerate(self.panels) if panel.row == row)
            text.set_position(np.array([margin[0], (y[here] + over[here]) / 2]) / size)
