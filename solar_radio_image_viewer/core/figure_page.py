"""
A page for a file: one pane, or all those of a compare page as the panels of
one figure.

Each pane draws itself on its panel (core/pane_figure.py), with its text, lines
and gaps as they are on the screen. Then it is measured how much room what
stands round the images takes, and the images get all the rest: nothing is cut
off, and nothing is blank that need not be. What the panels have in common is
written once. The page is written larger or smaller for text of the size wanted
(processing/figure_files.py).
"""

import itertools
import re

import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.gridspec import SubplotParams

from ..processing.figure_files import pixels, size_in_pixels, write_figure
from ..processing.plot_style import strip_beside
from ..tools.preview import contrast_colors, halo
from ..ui.busy import busy
from .pane_figure import AS_ON_SCREEN, draw_pane, look, write_region_names
from .rendering import CB_GAP_PT, CB_WIDTH_PT

INCH = 25.4  # mm

# In inches of the page as it is drawn
EDGE = 3 / 72  # blank round the page
GAP = 10 / 72  # blank between two panels
NAME_GAP = 6 / 72  # and between the panels and the name of an axis of them all
SMALLEST_IMAGE = 0.5
TALLEST = 250 / INCH  # a page whose height nobody chose, as it is written
# What stands round an image in the usual style (as _Panel.measure has it): with
# this for a first guess it is measured at nearly the size it ends up in
USUAL = np.array([44, 69.4, 17.6, 38.9, 0]) / 72
TICKS = 3 / 72  # what is left at a side without numbers
MEASURED = 0.2  # inches: no image is placed with a longer side smaller than this, to be measured

WORDS = re.compile(r"(?<!\d) | (?=\d)")  # where a title may be broken: a number keeps its unit


class NoRoom(Exception):
    """What stands round the images leaves no room for them."""


class Page:
    """A page that is drawn: ``width`` x ``height`` in inches, as written."""

    def __init__(self, figure, scale, dark):
        self.figure = figure
        self._scale, self._dark = scale, dark
        self.width, self.height = figure.get_size_inches() * scale

    def size_in_pixels(self, dpi):
        return size_in_pixels(self.width, self.height, dpi)

    def pixels(self, dpi, transparent=False):
        """The page at ``dpi``, as (rows, columns, RGBA) bytes."""
        with busy(), look(self._dark):
            return pixels(self.figure, self._scale, dpi, transparent)

    def write(self, path, kind, dpi, transparent=False):
        with busy(), look(self._dark):
            write_figure(self.figure, path, kind, self._scale, dpi, transparent)


def draw_page(
    places, text=None, width=None, height=None, dark=False, shown=AS_ON_SCREEN, letters=False, compact=False
):
    """The page with the panes of ``places`` (pane -> (row, column)), all of
    which have drawn their image.

    ``width`` and ``height`` in mm; without a width the images are as large as
    on the screen, and without a height the page is as tall as they need.
    ``text`` is the size of the axis labels in points (None: as on the screen),
    to which all other text keeps its proportion. ``letters``: (a), (b)… in the
    images. ``dark``, ``shown`` and ``compact`` as for draw_pane. Raises NoRoom
    if the text is too large for the page."""
    panes = list(places)
    scale = text / panes[0].plot_settings["axis_label_fontsize"] if text else 1.0
    wide = width / INCH / scale if width else None
    tall = height / INCH / scale if height else None
    on_screen = panes[0].image_plot.axes.get_window_extent().width / panes[0].figure.dpi / scale

    columns = {column: index for index, column in enumerate(sorted({column for _row, column in places.values()}))}
    rows = {row: index for index, row in enumerate(sorted({row for row, _column in places.values()}))}
    with busy(), look(dark):
        figure = Figure(((wide or 5 * len(columns)), (tall or 5 * len(rows))), dpi=100)
        FigureCanvasAgg(figure)
        parts = figure.subfigures(len(rows), len(columns), squeeze=False)
        panels = []
        for pane, (row, column) in places.items():
            part = parts[rows[row], columns[column]]
            # (Matplotlib's parts of a figure share its margins and have no size)
            part.subplotpars = SubplotParams()
            part.get_size_inches = lambda part=part: part.bbox.size / part.dpi
            drawing = draw_pane(pane, part, dark, shown, compact)
            panels.append(_Panel(part, drawing, rows[row], columns[column]))
        bar = _share_colorbar(panels)
        if letters and len(panels) > 1:
            for letter, panel in zip("abcdef", panels):
                panel.write_letter(letter)
        _Layout(figure, panels, bar, wide, tall, on_screen, TALLEST / scale).settle()
        # The page has the ground of the panes, and its parts have none: it
        # would cover a colorbar that goes along several of them
        figure.set_facecolor(panels[0].part.get_facecolor())
        for panel in panels:
            panel.part.patch.set_visible(False)
    return Page(figure, scale, dark)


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
        # (the ground of a WCSAxes is at the image's first pixel until it is drawn)
        self.axes.patch.set_in_layout(False)
        # That of a composite has a key for a colorbar (in a small pane it is on the image)
        self.key = None if drawing.compact_plot or not drawing.plot_colorbar else drawing._composite_key

    def write_letter(self, letter):
        if self.key:
            self.key.corners = "upper right", "lower right"
        line, shadow = contrast_colors(self.drawing)
        self.axes.annotate(
            f"({letter})", (0, 1), xycoords="axes fraction", xytext=(7, -6), textcoords="offset points",
            ha="left", va="top", color=line, fontsize=self.drawing.plot_settings["axis_label_fontsize"],
            path_effects=halo(shadow, 1.0), zorder=20,
        )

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
        out = np.array([image.x0 - left, right - image.x1, high - image.y1, image.y0 - low]) / self.part.dpi
        return np.maximum([*out, self.size_of_title(renderer)[0]], 0)

    def fit_title(self, width, renderer):
        """Write the title on as many lines as it takes to be no wider than
        ``width`` inches: broken between its facts, and a fact that is too wide
        itself between its words. Returns its (width, height)."""
        title = self.axes.title

        def too_wide(text):
            title.set_text(text)
            return title.get_window_extent(renderer).width > width * self.part.dpi

        def parts(fact):
            words = WORDS.split(fact)
            if len(words) < 2 or not too_wide(fact):
                return [fact]
            halves = [(" ".join(words[:at]), " ".join(words[at:])) for at in range(1, len(words))]
            one, other = min(halves, key=lambda pair: max(map(len, pair)))
            return parts(one) + parts(other)

        lines = []
        for line in self._title.split("\n"):
            for at, fact in enumerate(line.split(" · ")):
                first, *others = parts(fact)
                if at and not too_wide(f"{lines[-1]} · {first}"):
                    lines[-1] += f" · {first}"
                else:
                    lines.append(first)
                lines += others
        title.set_text("\n".join(lines))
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
    """The one ``colorbar`` of panels in several rows: right of all there is
    round the images of the last column, of which ``beside`` is one, and as tall
    as all of ``along``."""

    def __init__(self, colorbar, beside, along):
        self.axes, self._beside, self._along = colorbar.ax, beside, along
        self.stand(0)

    def stand(self, clear):
        """``clear``: how far what is beside those images reaches, in inches."""
        self.axes.set_axes_locator(strip_beside(self._beside, clear * 72 + CB_GAP_PT, CB_WIDTH_PT, self._along))

    def measure(self, renderer):
        """As of a panel: how wide it is with its text, and how far that
        reaches over it and under it."""
        box, strip = self.axes.get_tightbbox(renderer), self.axes.bbox
        out = np.array([0, box.x1 - strip.x0, box.y1 - strip.y1, strip.y0 - box.y0, 0])
        return np.maximum(out, 0) / self.axes.figure.dpi


def _share_colorbar(panels):
    """One colorbar for all the ``panels`` if theirs all say the same: beside
    the last of one row; that of several rows is returned as a _TallBar."""
    if len(panels) < 2 or not all(_say_the_same(panels[0].colorbar, panel.colorbar) for panel in panels):
        return None
    keeps = min(panels, key=lambda panel: (-panel.column, panel.row))
    for panel in panels:
        if panel is not keeps:
            panel.colorbar.ax.remove()
            panel.colorbar = None
    if all(panel.row == keeps.row for panel in panels):
        return None
    colorbar, keeps.colorbar = keeps.colorbar, None
    return _TallBar(colorbar, keeps.axes, [panel.axes for panel in panels])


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
    chosen is no taller than ``tallest``. ``bar`` is their _TallBar or None."""

    def __init__(self, figure, panels, bar, wide, tall, on_screen, tallest):
        self.figure, self.panels, self.bar = figure, panels, bar
        self.wide, self.tall, self.on_screen, self.tallest = wide, tall, on_screen, tallest
        self.columns, self.rows = (1 + max(getattr(panel, at) for panel in panels) for at in ("column", "row"))
        self.shapes = np.array([max(panel.shape for panel in panels if panel.row == row) for row in range(self.rows)])
        self.names = {}  # the texts for the axes of all the panels, by their side: "b", "l"

    def settle(self):
        """Measure and place them, until what stands round the images (which
        depends a little on their size) has the room it takes."""
        out = np.array([USUAL] * (len(self.panels) + bool(self.bar)))
        self._fit_keys(out)
        image = self._place(out)
        for again in range(5):
            out, before = self._measure(), image
            changed = not again and self._share_names(out)
            changed |= self._fit_titles(out)
            image = self._place(out)
            if abs(image - before) <= before / 100 and not changed:
                break
        if (self.wide or self.tall) and image < SMALLEST_IMAGE * min(1, 1 / self.shapes.max()):
            raise NoRoom()
        for panel in self.panels:
            # (names and beams of a composite, and names of regions, stand where the size puts them)
            panel.drawing.mark_composite()
            write_region_names(panel.drawing)

    def _fit_keys(self, out):
        """How much the keys of composites say beside the images: all, but on a
        page of a width chosen no more than leaves the images half of it, or
        nearly the size they would have without. With nothing beside them the
        names are on the images. ``out`` follows."""
        beside = [(panel.key, takes) for panel, takes in zip(self.panels, out) if panel.key and panel.key.drawing.paints]

        def width_of_images(columns):
            for key, takes in beside:
                takes[1] = key.width(columns) / 72 if columns else 0
            return self._width_of_images(out)

        enough = min(0.98 * width_of_images(0), self.wide / 2 / self.columns) if self.wide else 0
        columns = next(columns for columns in (3, 2, 1, 0) if width_of_images(columns) >= enough)
        alone = len(self.panels) == 1
        for panel in self.panels:
            if panel.key and panel.key.drawing.paints:
                panel.key.stand(columns)
            elif panel.key:  # (of contours alone: beside the image is its colorbar)
                panel.key.stand(3 if alone else 0, below=alone)

    def _measure(self):
        renderer = self.figure.canvas.get_renderer()
        return np.array([part.measure(renderer) for part in (*self.panels, *([self.bar] if self.bar else []))])

    def _share_names(self, out):
        """The name of an axis that all the panels have is written once for
        them all, and the numbers that a panel shares with the one below it, or
        at its left, there alone. ``out`` follows, nearly. Whether there was
        such a name."""
        names, at = [panel.names() for panel in self.panels], {(panel.row, panel.column): panel for panel in self.panels}
        for side in "bl" if len(self.panels) > 1 else "":
            name = names[0].get(side)
            if not name or any(others.get(side) != name for others in names):
                continue
            size = self.panels[0].drawing.plot_settings["axis_label_fontsize"]
            self.names[side] = self.figure.text(
                0, 0, name, fontsize=size, color=self.panels[0].axes.title.get_color(),
                **({"ha": "center", "va": "bottom"} if side == "b" else {"ha": "left", "va": "center", "rotation": 90}),
            )
            for panel, takes in zip(self.panels, out):
                nearer = at.get((panel.row + 1, panel.column) if side == "b" else (panel.row, panel.column - 1))
                numbers = nearer is not None and panel.shows_field_of(nearer)
                panel.leave_out(side, numbers)
                place = "lrtb".index(side)
                takes[place] = TICKS if numbers else max(takes[place] - 1.5 * size / 72, TICKS)
        return bool(self.names)

    def _fit_titles(self, out):
        """Break the titles that are wider than there is room for over their
        image: all by the same width, so that they look alike. ``out`` follows,
        nearly. Whether any changed."""
        bare = out * (1, 1, 1, 1, 0)
        image = self._width_of_images(bare)
        lefts, rights, *_ = self._round(bare, image)
        blank = max(self.wide - self._page(bare, image), 0) if self.wide else 0
        room = image + 2 * min(*lefts, *rights) + blank / self.columns
        renderer = self.figure.canvas.get_renderer()
        changed = False
        for panel, takes in zip(self.panels, out):
            _wide, before = panel.size_of_title(renderer)
            takes[4], tall = panel.fit_title(room, renderer)
            takes[2] += tall - before
            changed |= tall != before
        return changed

    def _size_of_name(self, side):
        """(how much of the page's side it takes, how long it is) of the name
        of an axis of all the panels."""
        if side not in self.names:
            return 0, 0
        box = self.names[side].get_window_extent(self.figure.canvas.get_renderer())
        thick, length = np.array([box.height, box.width] if side == "b" else [box.width, box.height]) / self.figure.dpi
        return thick + NAME_GAP, length

    def _round(self, out, image):
        """The room for what stands round images ``image`` wide: left and right
        of each column, over and under each row."""
        lefts, rights, tops, bottoms = (np.zeros(count) for count in (self.columns, self.columns, self.rows, self.rows))
        for panel, (left, right, top, bottom, title) in zip(self.panels, out):
            row, column = panel.row, panel.column
            over = (title - image) / 2  # (a title is centred over its image, and may stand out from it)
            lefts[column], rights[column] = max(lefts[column], left, over), max(rights[column], right, over)
            tops[row], bottoms[row] = max(tops[row], top), max(bottoms[row], bottom)
        if self.bar:
            _left, wide, over, under, _title = out[-1]
            rights[-1] += CB_GAP_PT / 72 + wide
            tops[0], bottoms[-1] = max(tops[0], over), max(bottoms[-1], under)
        lefts[0] += self._size_of_name("l")[0]
        bottoms[-1] += self._size_of_name("b")[0]
        return lefts, rights, tops, bottoms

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
        if self.bar:
            self.bar.stand(rights[-1] - CB_GAP_PT / 72 - out[-1][1])
        for side, text in self.names.items():
            along, across = (0, 1) if side == "b" else (1, 0)
            # Along the middle of the images, but not beyond the page
            half = self._size_of_name(side)[1] / 2 + EDGE
            middle = (min(box[along] for box in boxes) + max(box[along] + box[along + 2] for box in boxes)) / 2
            at = np.zeros(2)
            at[along], at[across] = np.clip(middle, half, max(size[along] - half, half)), margin[across]
            text.set_position(at / size)
        return room
