"""
A drawn Matplotlib figure as pixels, or as a PDF, PNG, SVG or TIFF file.

It is written ``scale`` times as large as it was drawn. So a figure is drawn
with the text, the lines and the gaps it has on the screen, on a page as much
larger as its text is to be smaller: with text of 12 points on 132 mm, two
thirds as large, it is 88 mm wide with text of 8, and everything on it keeps
its proportions.

A PDF and an SVG keep text as text, and an image in its own pixels.
"""

import io
import math
import re
from contextlib import contextmanager

import matplotlib
import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from PIL import Image
from PIL.PngImagePlugin import PngInfo

from .figure_colours import look
from .plot_style import clear_figure

INCH = 25.4  # mm

# The kinds of file, and what their names end in: a name typed without gets the first
KINDS = {"PDF": (".pdf",), "PNG": (".png",), "SVG": (".svg",), "TIFF": (".tiff", ".tif")}
# Those written, too, for a name that ends so
ALSO = {"EPS": (".eps",), "JPEG": (".jpg", ".jpeg"), "WEBP": (".webp",)}
OF_PIXELS = {  # and how Pillow is to write them
    "PNG": {},
    "TIFF": {"compression": "tiff_lzw"},
    "JPEG": {"quality": 95, "subsampling": 0},
    "WEBP": {"lossless": True},
}

# More pixels than these are not drawn: they would take gigabytes of memory
MOST_PIXELS = 100_000_000


def kind_of(path):
    """The kind of file ``path`` is named as, or None."""
    return next((kind for kind, ends in {**KINDS, **ALSO}.items() if path.lower().endswith(ends)), None)


# A page that comes out as 1999.9999 pixels wide is 2000 wide
_ROUNDED = 1 + 1e-6


def size_in_pixels(width, height, dpi):
    """The (columns, rows) of a page of ``width`` x ``height`` inches at ``dpi``."""
    return int(width * dpi * _ROUNDED), int(height * dpi * _ROUNDED)


@contextmanager
def _drawn_with(figure, dpi, transparent):
    """``figure`` at ``dpi``, and with ``transparent`` without the grounds it
    is drawn on, its own and those of its parts and axes."""
    before = figure.dpi
    grounds = [part.patch for part in (figure, *figure.subfigs, *figure.axes)] if transparent else []
    grounds = [ground for ground in grounds if ground.get_visible()]
    try:
        for ground in grounds:
            ground.set_visible(False)
        figure.dpi = dpi
        yield
    finally:
        for ground in grounds:
            ground.set_visible(True)
        figure.dpi = before


def pixels(figure, scale, dpi, transparent=False):
    """``figure`` at ``dpi``, as (rows, columns, RGBA) bytes."""
    with _drawn_with(figure, dpi * scale * _ROUNDED, transparent):
        canvas = FigureCanvasAgg(figure)
        canvas.draw()
        return np.array(canvas.buffer_rgba())


def pixels_in_steps(figure, scale, dpi, transparent=False):
    """The same as a generator, which draws a part of the figure each time and
    returns the bytes in the end."""
    with _drawn_with(figure, dpi * scale * _ROUNDED, transparent):
        canvas = FigureCanvasAgg(figure)
        renderer = canvas.get_renderer()
        renderer.clear()
        figure.patch.draw(renderer)
        parts = [part for part in figure.get_children() if part is not figure.patch]
        for part in sorted(parts, key=lambda part: part.get_zorder()):
            part.draw(renderer)
            yield
        return np.array(canvas.buffer_rgba())


def figure_file(figure, kind, scale, dpi, transparent=False, title=""):
    """The bytes of a file of ``kind`` with ``figure``. In one that is not of
    pixels ``dpi`` is of what cannot be kept as it is. A PNG, a PDF and an SVG
    have the ``title`` among their own properties, if there is one.

    In memory, since Pillow and Matplotlib, when they write to a disk that is
    full, end in errors of their own that do not say so."""
    file = io.BytesIO()
    if kind in OF_PIXELS:
        columns, rows = size_in_pixels(*(figure.get_size_inches() * scale), dpi)
        if columns * rows > MOST_PIXELS:  # (of a name typed: the window had another kind chosen)
            raise ValueError(
                f"{columns:,} × {rows:,} pixels are too many for a file. Choose a lower resolution (there is one "
                "with PNG and TIFF), or save it as PDF or SVG, which needs none."
            )
        transparent = transparent and kind != "JPEG"  # (which has no such thing)
        image = Image.fromarray(pixels(figure, scale, dpi, transparent))
        image = image if transparent else image.convert("RGB")
        said = {}
        if title and kind == "PNG":
            said["pnginfo"] = PngInfo()
            said["pnginfo"].add_text("Title", title)
        image.save(file, format=kind, dpi=(dpi, dpi), **OF_PIXELS[kind], **said)
        return file.getvalue()
    write = {"PDF": _write_pdf, "SVG": _write_svg, "EPS": _write_eps}[kind]
    says = {"Title": title} if title else None
    # Text as text: the letters embedded, or in an SVG named by their font
    with matplotlib.rc_context({"pdf.fonttype": 42, "ps.fonttype": 42, "svg.fonttype": "none"}):
        with _drawn_with(figure, dpi * scale, transparent):
            write(figure, file, scale, says)
    return file.getvalue()


class NoRoom(Exception):
    """What stands round the images or plots of a page leaves no room for them."""


class Page:
    """A figure that is drawn, as large as it is written: ``width`` x ``height``
    in inches. ``dark``: the look it was drawn in; ``title``: what its files say
    that they show."""

    def __init__(self, figure, scale, dark, title=""):
        self.figure = figure
        self._scale, self._dark, self._title = scale, dark, title
        self.width, self.height = figure.get_size_inches() * scale

    def size_in_pixels(self, dpi):
        return size_in_pixels(self.width, self.height, dpi)

    def most_dpi(self):
        """The resolution at which it has as many pixels as are drawn at most."""
        return math.sqrt(MOST_PIXELS / (self.width * self.height))

    def pixels(self, dpi, transparent=False):
        """The page at ``dpi``, as (rows, columns, RGBA) bytes."""
        with look(self._dark):
            return pixels(self.figure, self._scale, dpi, transparent)

    def pixels_in_steps(self, dpi, transparent=False):
        """The same as a generator, which draws a bit of it each time. To be run
        in its look."""
        return pixels_in_steps(self.figure, self._scale, dpi, transparent)

    def clear(self):
        """Give the memory of its images back: it is not shown any more."""
        for part in self.figure.subfigs or [self.figure]:
            clear_figure(part)

    def as_file(self, kind, dpi, transparent=False):
        """The bytes of a file of ``kind`` with the page."""
        with look(self._dark):
            return figure_file(self.figure, kind, self._scale, dpi, transparent, self._title)

    def write(self, path, kind, dpi, transparent=False):
        data = self.as_file(kind, dpi, transparent)
        with open(path, "wb") as file:
            file.write(data)


# (Matplotlib's writers of these three load what cuts fonts to size, 60 ms: with the
# first file and not with the window)
def _write_pdf(figure, file, scale, says):
    """As FigureCanvasPdf.print_pdf, but on a page ``scale`` times as large."""
    from matplotlib.backends.backend_mixed import MixedModeRenderer
    from matplotlib.backends.backend_pdf import Op, PdfFile, RendererPdf

    dpi, figure.dpi = figure.dpi, 72  # (the points of a PDF)
    width, height = figure.get_size_inches()
    pdf = PdfFile(file, metadata=says)
    try:
        pdf.newPage(width * scale, height * scale)
        pdf.output(scale, 0, 0, scale, 0, 0, Op.concat_matrix)
        # (what lies beyond these is left out: in the units it is drawn in)
        pdf.width, pdf.height = width, height
        renderer = MixedModeRenderer(figure, width, height, dpi, RendererPdf(pdf, dpi, height, width))
        figure.draw(renderer)
        renderer.finalize()
        pdf.finalize()
    finally:
        pdf.close()


def _write_svg(figure, file, scale, says):
    from matplotlib.backends.backend_svg import FigureCanvasSVG

    text = io.StringIO()
    sides = zip(("width", "height"), figure.get_size_inches() * 72 * scale)
    FigureCanvasSVG(figure).print_svg(text, metadata=says)
    text = text.getvalue()
    # How large the picture is, and not the units it is drawn in (its viewBox)
    for name, side in sides:
        text = re.sub(rf'(<svg\b[^>]*\b{name}=")[^"]*', rf"\g<1>{side:g}pt", text, count=1)
    file.write(text.encode())


def _write_eps(figure, file, scale, _says):
    from matplotlib.backends.backend_ps import FigureCanvasPS

    drawn = io.BytesIO()
    width, height = figure.get_size_inches() * 72 * scale
    FigureCanvasPS(figure).print_eps(drawn)
    text = drawn.getvalue()
    text = re.sub(rb"%%BoundingBox:.*", b"%%%%BoundingBox: 0 0 %d %d" % (np.ceil(width), np.ceil(height)), text, count=1)
    text = re.sub(rb"%%HiResBoundingBox:.*", b"%%%%HiResBoundingBox: 0 0 %f %f" % (width, height), text, count=1)
    # The first command of the page itself
    prolog, end, page = text.partition(b"%%EndProlog")
    page = page.replace(b"mpldict begin\n", b"mpldict begin\n%f %f scale\n" % (scale, scale), 1)
    file.write(prolog + end + page)
