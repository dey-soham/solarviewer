"""
A drawn Matplotlib figure as pixels, or as a PDF, PNG, SVG or TIFF file.

It is written ``scale`` times as large as it was drawn. So a figure is drawn
with the text, the lines and the gaps it has on the screen, on a page as much
larger as its text is to be smaller: with text of 12 points on 132 mm, two
thirds as large, it is 88 mm wide with text of 8, and everything on it keeps
its proportions.

A PDF and an SVG keep text as text, and an image in its own pixels.

To make a file takes two steps: the figure is drawn, on the window's own thread,
as Matplotlib's settings are those of the whole process; then its images are packed,
which takes seconds where they are large and can be done on any thread (Page.drawn).
"""

import base64
import io
import math
import re
from contextlib import contextmanager
from functools import partial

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

# Text as text: the letters embedded, or in an SVG named by their font
TEXT_AS_TEXT = {"pdf.fonttype": 42, "ps.fonttype": 42, "svg.fonttype": "none"}

# More pixels than these are not drawn: they would take gigabytes of memory
MOST_PIXELS = 100_000_000

# A preview is drawn so many times as large, the first of these at which all its letters can be drawn
FINER = 1, 2, 4, 8, 16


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


def _drawn(figure, kind, scale, dpi, transparent=False, title=""):
    """What gives the bytes of a file of ``kind`` with ``figure``, once that is drawn
    for it here (see Page.drawn). In one that is not of pixels ``dpi`` is of what
    cannot be kept as it is. A PNG, a PDF and an SVG have the ``title`` among their
    own properties, if there is one.

    In memory, since Pillow and Matplotlib, when they write to a disk that is
    full, end in errors of their own that do not say so."""
    if kind in OF_PIXELS:
        columns, rows = size_in_pixels(*(figure.get_size_inches() * scale), dpi)
        if columns * rows > MOST_PIXELS:  # (of a name typed: the window had another kind chosen)
            raise ValueError(
                f"{columns:,} × {rows:,} pixels are too many for a file. Choose a lower resolution (there is one "
                "with PNG and TIFF), or save it as PDF or SVG, which needs none."
            )
        transparent = transparent and kind != "JPEG"  # (which has no such thing)
        return partial(_of_pixels, pixels(figure, scale, dpi, transparent), kind, dpi, transparent, title)
    draw = {"PDF": _pdf, "SVG": _svg, "EPS": _eps}[kind]
    with _drawn_with(figure, dpi * scale, transparent):
        return draw(figure, scale, {"Title": title} if title else None)


def _of_pixels(rgba, kind, dpi, transparent, title):
    file, image, said = io.BytesIO(), Image.fromarray(rgba), {}
    image = image if transparent else image.convert("RGB")
    if title and kind == "PNG":
        said["pnginfo"] = PngInfo()
        said["pnginfo"].add_text("Title", title)
    image.save(file, format=kind, dpi=(dpi, dpi), **OF_PIXELS[kind], **said)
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
        """The same as a generator, which draws a bit of it each time, for a preview
        of any size. To be run in its look. Where a letter would be less than a pixel
        tall, which FreeType refuses to draw, the page is drawn larger and made as small
        as was asked."""
        for times in FINER:
            try:
                rgba = yield from pixels_in_steps(self.figure, self._scale, times * dpi, transparent)
                break
            except RuntimeError:
                if times == FINER[-1]:
                    raise
        if times > 1:
            columns, rows = self.size_in_pixels(dpi)
            rgba = np.array(Image.fromarray(rgba).reduce(times, (0, 0, times * columns, times * rows)))
        return rgba

    def clear(self):
        """Give the memory of its images back: it is not shown any more."""
        for part in self.figure.subfigs or [self.figure]:
            clear_figure(part)

    def drawn(self, kind, dpi, transparent=False):
        """The page drawn for a file of ``kind``: a function that gives the bytes of
        the file. It needs the figure no more, and any thread can run it."""
        with look(self._dark), matplotlib.rc_context(TEXT_AS_TEXT):
            return _drawn(self.figure, kind, self._scale, dpi, transparent, self._title)

    def as_file(self, kind, dpi, transparent=False):
        """The bytes of a file of ``kind`` with the page."""
        return self.drawn(kind, dpi, transparent)()

    def write(self, path, kind, dpi, transparent=False):
        data = self.as_file(kind, dpi, transparent)
        with open(path, "wb") as file:
            file.write(data)


# (Matplotlib's writers of these three load what cuts fonts to size, 60 ms: with the
# first file and not with the window)
def _pdf(figure, scale, says):
    """As FigureCanvasPdf.print_pdf, but on a page ``scale`` times as large."""
    from matplotlib.backends.backend_mixed import MixedModeRenderer
    from matplotlib.backends.backend_pdf import Op, PdfFile, RendererPdf

    dpi, figure.dpi = figure.dpi, 72  # (the points of a PDF)
    width, height = figure.get_size_inches()
    file = io.BytesIO()
    pdf = PdfFile(file, metadata=says)
    try:
        pdf.newPage(width * scale, height * scale)
        pdf.output(scale, 0, 0, scale, 0, 0, Op.concat_matrix)
        # (what lies beyond these is left out: in the units it is drawn in)
        pdf.width, pdf.height = width, height
        renderer = MixedModeRenderer(figure, width, height, dpi, RendererPdf(pdf, dpi, height, width))
        figure.draw(renderer)
        renderer.finalize()
        # What becomes of the fonts is one of Matplotlib's settings, too: they go in now, where
        # finalize has them, which then does not write them again
        pdf.endStream()
        for part in ("_write_annotations", "writeFonts"):
            if hasattr(pdf, part):
                getattr(pdf, part)()
                setattr(pdf, part, lambda: None)
    except BaseException:
        pdf.close()
        raise

    def packed():
        try:
            pdf.finalize()  # (the images)
        finally:
            pdf.close()
        return file.getvalue()

    return packed


def _svg(figure, scale, says):
    """As FigureCanvasSVG.print_svg, but the images are packed later, and the picture is
    ``scale`` times as large as the units it is drawn in (its viewBox)."""
    from matplotlib.backends.backend_mixed import MixedModeRenderer
    from matplotlib.backends.backend_svg import RendererSVG

    images = []

    class Renderer(RendererSVG):
        def draw_image(self, gc, x, y, im, transform=None):
            if im.size:
                images.append(im)
                # (one of a single colour is packed in no time; each has its own, as its name comes from it)
                im = np.broadcast_to(np.array([*len(images).to_bytes(3, "big"), 255], im.dtype), im.shape)
            super().draw_image(gc, x, y, im, transform)

    dpi, figure.dpi = figure.dpi, 72
    width, height = figure.get_size_inches()
    text = io.StringIO()
    renderer = Renderer(width * 72, height * 72, text, image_dpi=dpi, metadata=says)
    renderer = MixedModeRenderer(figure, width, height, dpi, renderer)
    figure.draw(renderer)
    renderer.finalize()
    text = text.getvalue()
    for name, side in (("width", width), ("height", height)):
        text = re.sub(rf'(<svg\b[^>]*\b{name}=")[^"]*', rf"\g<1>{side * 72 * scale:g}pt", text, count=1)

    def packed():
        first, *rest = re.split(r'(?<=;base64,\n)[^"]*', text)
        parts = [first]
        for image, after in zip(images, rest, strict=True):
            file = io.BytesIO()
            Image.fromarray(image).save(file, format="png")
            parts += base64.b64encode(file.getvalue()).decode("ascii"), after
        return "".join(parts).encode()

    return packed


def _eps(figure, scale, _says):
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
    return lambda: prolog + end + page
