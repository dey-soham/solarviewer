"""
Plot appearance shared by the main window and videos: the default styles of
the overlays (solar disk, beam, coordinate grid, solar grid, scale bar), and the
plot customization settings (labels, fonts, colours, ticks, borders) with the
code applying them.

No Qt here, so video frames rendered in worker processes look like the
main window's plot.
"""

import copy
import functools
import inspect
import math
import os
import re
import threading

FONT_FAMILY = ["Inter", "DejaVu Sans"]  # (the second for the signs Inter has not: ☉)
_ASSETS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets")
_FONT_FILES = ("Inter-Regular.ttf", "Inter-Medium.ttf", "Inter-SemiBold.ttf", "Inter-Bold.ttf")
_font_params = None
_settings_are_ours = False
_reading_tex = threading.RLock()  # (Matplotlib has one reader for all threads)
KEPT_OF_TEXT = 4000  # letters drawn, and texts laid out (a plot has two hundred and twenty; about 3 MB)


def reset_settings():
    """Matplotlib's settings as it comes, and times in UTC. What a user has put
    into their matplotlibrc is for their own plots: LaTeX for every text,
    markers on every line or the time of their country would come into ours."""
    import matplotlib

    matplotlib.rcdefaults()
    matplotlib.rcParams["timezone"] = "UTC"  # (which rcdefaults leaves as it was)


def leave_users_settings():
    """:func:`reset_settings`, once in each process that draws, before it has
    settings of its own (the theme's)."""
    global _settings_are_ours
    if not _settings_are_ours:
        _settings_are_ours = True
        reset_settings()


def drawable(text):
    """``text`` as Matplotlib by itself can draw it: with its dollar signs as
    signs where what is between them is no TeX that it reads ("$10^$ K")."""
    from matplotlib.cbook import is_math_text
    from matplotlib.mathtext import MathTextParser

    read = inspect.unwrap(MathTextParser.parse)
    try:
        for line in text.split("\n"):
            if is_math_text(line):
                with _reading_tex:
                    read(MathTextParser("path"), line)
    except ValueError:
        return _as_typed(text)
    return text


def _as_typed(text):
    return re.sub(r"(?<!\\)\$", r"\\$", text)


def _draw_slips_as_typed():
    """Matplotlib raises over TeX that it cannot read, whenever the figure is
    drawn: a slip in a note, or two dollar signs in a unit or in the name of a
    file, would cost the image. From here on it draws such a text as typed."""
    from matplotlib.mathtext import MathTextParser

    read = MathTextParser.parse

    @functools.wraps(read)
    def parse(parser, text, *args, **kwargs):
        with _reading_tex:
            try:
                return read(parser, text, *args, **kwargs)
            except ValueError:
                return read(parser, _as_typed(text), *args, **kwargs)

    MathTextParser.parse = parse


def _draw_text_once():
    """Matplotlib 3.11 lays out a text and draws it letter by letter, each from its font
    again, whenever the figure is drawn: a third of the time that a plot takes. From here
    on it takes both from the last time: a text as it was laid out in the same font and
    size, a letter if it was turned alike too, and as far into a pixel. The pixels are
    the same."""
    import matplotlib

    if matplotlib.__version_info__[:2] != (3, 11):  # (3.10 draws a text as a whole, and faster)
        return
    try:
        from matplotlib.backends.backend_agg import RendererAgg, get_hinting_flag
        from matplotlib.ft2font import FT2Font

        draw_letters, _others = RendererAgg._draw_text_glyphs_and_boxes, (FT2Font._layout, FT2Font._render_glyph, FT2Font._set_transform)
    except (ImportError, AttributeError):  # (it promises none of these: without them it draws as it does by itself)
        return
    laid_out, drawn = {}, {}

    def kept(store, key, make, *args):
        found = store.get(key)
        if found is None:
            if len(store) >= KEPT_OF_TEXT:
                store.clear()
            found = store[key] = make(*args)
        return found

    @functools.wraps(RendererAgg.draw_text)
    def draw_text(renderer, gc, x, y, s, prop, angle, ismath=False, mtext=None):
        if ismath:  # (which Matplotlib itself keeps laid out)
            renderer.draw_mathtext(gc, x, y, s, prop, angle)
            return
        font, size, hinting = renderer._prepare_font(prop), prop.get_size_in_points(), get_hinting_flag()
        features, language = (None, None) if mtext is None else (mtext.get_fontfeatures(), mtext.get_language())
        # (the font itself: it is of the thread that opened it, and with others for the signs that it has not)
        key = s, font, size, renderer.dpi, hinting, str(features), str(language)
        letters = kept(laid_out, key, _letters, font, s, size, hinting, features, language)
        renderer._draw_text_glyphs_and_boxes(gc, x, y, angle, letters, ())

    @functools.wraps(draw_letters)
    def draw_letters_once(renderer, gc, x, y, angle, glyphs, boxes):
        cos, sin = math.cos(math.radians(angle)), math.sin(math.radians(angle))
        look = renderer.dpi, angle, bool(gc.get_antialiased()), get_hinting_flag()
        height = int(renderer.height)
        for font, size, glyph, slant, extend, dx, dy in glyphs:
            # As Matplotlib has them: in 64ths of a pixel, upwards
            right, up = round(64 * (x + dx * cos - dy * sin)), round(64 * (renderer.height - y + dx * sin + dy * cos))
            how = size, glyph, slant, extend, right % 64, up % 64, *look
            pixels, left, top = kept(drawn, (font.fname, font.face_index, *how), _letter, font, *how)
            renderer._renderer.draw_text_image(pixels, left + right // 64, height - top - up // 64 + len(pixels), 0, gc)
        if boxes:
            draw_letters(renderer, gc, x, y, angle, (), boxes)

    RendererAgg.draw_text, RendererAgg._draw_text_glyphs_and_boxes = draw_text, draw_letters_once


def _letters(font, text, size, hinting, features, language):
    """The letters of a ``text`` and where each is in it, as RendererAgg._draw_text_glyphs_and_boxes takes them."""
    laid = font._layout(text, flags=hinting, features=features, language=language)
    return [(one.ft_object, size, one.glyph_index, 0, 1, one.x, one.y) for one in laid]


def _letter(font, size, glyph, slant, extend, right, up, dpi, angle, smooth, hinting):
    """The ``glyph`` of a ``font``, 64ths of a pixel to the ``right`` and ``up``: its
    pixels (0 to 255), and where the left and the top one are."""
    import numpy as np
    from matplotlib.ft2font import RenderMode

    cos, sin = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    turned = 0x10000 * np.array([[cos, -sin], [sin, cos]]) @ [[extend, extend * slant], [0, 1]]
    font.set_size(size, dpi)
    font._set_transform(turned.round().astype(int), [right, up])
    made = font._render_glyph(glyph, hinting, RenderMode.NORMAL if smooth else RenderMode.MONO)
    return made.buffer * (1 if smooth else 0xFF), made.left, made.top


def font_params():
    """Matplotlib rcParams that set a figure's text, the superscripts of its
    hours, minutes and seconds too, in the application's own font. {} where
    the font files are missing."""
    global _font_params
    if _font_params is None:
        from matplotlib import font_manager

        _draw_slips_as_typed()
        _draw_text_once()
        try:
            for name in _FONT_FILES:
                font_manager.fontManager.addfont(os.path.join(_ASSETS, name))
        except (OSError, RuntimeError):
            _font_params = {}
        else:
            _font_params = {
                "font.family": FONT_FAMILY,
                "mathtext.fontset": "custom",
                "mathtext.rm": "Inter",
                "mathtext.it": "Inter",
                "mathtext.bf": "Inter:bold",
                "mathtext.cal": "DejaVu Sans",  # (it looks for a cursive font else, and warns where there is none)
                "mathtext.fallback": "stixsans",
            }
    return dict(_font_params)


class _FewFonts(list):
    """All the ``fonts`` there are, of which the thread that makes this goes through a ``few``."""

    def __init__(self, fonts, few):
        super().__init__(fonts)
        self._few, self._thread = few, threading.get_ident()

    def __iter__(self):
        return iter(self._few) if threading.get_ident() == self._thread else super().__iter__()


def find_fonts(sizes):
    """Have Matplotlib find the fonts of text of those ``sizes`` (points), TeX too, and
    make its reader of it, on another thread before the first plot needs them. It would go
    through all fonts of the computer three dozen times, 0.2 s: here through those that are
    called as one of its own or ours is, among which it finds the same."""
    from matplotlib import get_data_path
    from matplotlib.backends.backend_agg import RendererAgg
    from matplotlib.font_manager import FontProperties, fontManager
    from matplotlib.ticker import ScalarFormatter

    fonts = fontManager.ttflist
    names = {font.name for font in fonts if font.fname.startswith((get_data_path(), _ASSETS))}
    fontManager.ttflist = _FewFonts(fonts, [font for font in fonts if font.name in names])
    try:
        ScalarFormatter()  # (that of an axis asks for them in a way of its own)
        renderer = RendererAgg(1, 1, 72)
        for size in sizes:
            for text, is_tex in (("0", False), (r"$0^\mathrm{h}$", True)):
                renderer.get_text_width_height_descent(text, FontProperties(size=size), is_tex)
    finally:
        fontManager.ttflist = fonts


USUAL_DIAMETER = 32.0  # arcmin, the Sun's for an image without a date
SUN_RADII = 1.15  # from the Sun's middle to the edge of the view "The Sun"
# A radio image shows more of the Sun than its disk: this far, in arcminutes, and
# this far from the middle of an image that does not say where the Sun is
RADIO_SUN = 30

DEFAULT_SOLAR_DISK_STYLE = {
    "color": "white",
    "linestyle": "--",
    "linewidth": 1.8,
    "alpha": 0.6,
    "show_center": False,
    # Circles where the plasma frequency is the image's frequency (1) and
    # half of it (2), in one of plasma.MODELS, so many times as dense
    "plasma_levels": [],
    "density_model": "Newkirk",
    "density_times": 1.0,
}

DEFAULT_BEAM_STYLE = {
    "edgecolor": "black",
    "facecolor": "white",
    "linewidth": 1.5,
    "alpha": 0.4,
}

DEFAULT_GRID_STYLE = {
    "color": "white",
    "linestyle": "--",
    "alpha": 0.5,
}

# The lines of heliographic longitude ("frame": Stonyhurst's or Carrington's)
# and latitude on the Sun's disk, "spacing" degrees apart ("auto": by how
# large the disk is on screen)
DEFAULT_SUN_GRID_STYLE = {
    "frame": "stonyhurst",
    "spacing": "auto",
    "color": "white",
    "linewidth": 0.8,
    "alpha": 0.5,
    "labels": True,
    "limb": True,
}

# "unit": "auto", or one of sun_artists.ARC, RADII and MEGAMETRES; "color":
# "auto" for black or white, by what it stands on
DEFAULT_SCALE_BAR_STYLE = {
    "unit": "auto",
    "corner": "lower right",
    "color": "auto",
    "compass": True,
}

DEFAULT_PLOT_SETTINGS = {
    "xlabel": "",
    "ylabel": "",
    "title": "",
    "colorbar_label": "",
    "axis_label_fontsize": 12,
    "axis_tick_fontsize": 10,
    "title_fontsize": 12,
    "colorbar_label_fontsize": 10,
    "colorbar_tick_fontsize": 10,
    "plot_bg_color": "auto",
    "figure_bg_color": "auto",
    "text_color": "auto",
    "tick_color": "auto",
    "border_color": "auto",
    "border_width": 1.0,
    "tick_direction": "out",
    "tick_length": 4,
    "tick_width": 1.0,
    # Margins, made for the fonts and the figure's size unless
    # use_tight_layout is off: then those here, as fractions of the figure
    "use_tight_layout": True,
    "pad_left": 0.135,
    "pad_right": 1.0,
    "pad_top": 0.95,
    "pad_bottom": 0.08,
}


def default_style(defaults):
    """A fresh copy of one of the DEFAULT_* dicts."""
    return copy.deepcopy(defaults)


def title_pad(ps):
    """How far above the image its title stands, in points, with the plot
    settings ``ps``: clear of ticks that stand out, also with the letters that
    reach below the line, by a quarter of their size."""
    out = {"out": 1.0, "inout": 0.5}.get(ps.get("tick_direction", "in"), 0.0) * ps.get("tick_length", 4)
    return max(6.0, out + 0.25 * ps.get("title_fontsize", 12) + 1.0)


def title_height(ps, lines=1):
    """The room that a title of so many ``lines`` takes above the image, in
    points: with the ticks under it."""
    return 1.5 * ps.get("title_fontsize", 12) * lines + max(0.0, title_pad(ps) - 8.0)


def ground_is_dark(ps, dark):
    """Whether what is written round an image has the light colours of a
    ``dark`` look or the dark ones of a light look: those of the look, unless
    they could not be read on the ground that the user has chosen in ``ps``."""
    from matplotlib.colors import to_rgb

    from .colour_mixing import contrast

    try:
        ground = to_rgb(ps.get("figure_bg_color", "auto"))
    except ValueError:  # ("auto", or no colour)
        return dark
    return dark if contrast(ground, (0.9,) * 3 if dark else (0, 0, 0)) >= 2 else not dark


def apply_plot_settings(ax, cb, ps, figure, dark=False, bunit=None, on_error=None):
    """Apply plot customization settings ``ps`` (see DEFAULT_PLOT_SETTINGS)
    to ``ax`` and its colorbar ``cb`` (or None) in ``figure``.

    "auto" colours follow a dark or light theme (``dark``: see
    ``ground_is_dark``); ``bunit`` labels the colorbar unless ``ps`` gives a
    label. ``on_error(message)`` hears of settings that could not be applied.
    ``ps`` may have a "name_color" of the axes' names, a "title_color" and a
    "tick_pad" as well (core/screen_plot.py).
    """
    dark = ground_is_dark(ps, dark)
    # (in the dark theme the frame stands back: white lines round an image
    # outshine its faint parts)
    theme_text = "#e9e9ed" if dark else "#000000"
    theme_tick = "#9397ab" if dark else "#333333"
    theme_border = "#7d8198" if dark else "#000000"

    # Get text color for labels and title
    text_color = ps.get("text_color", "auto")
    if text_color == "auto":
        text_color = theme_text  # Explicitly set based on theme

    # Get tick color for tick marks and tick labels (separate from text_color)
    tick_color = ps.get("tick_color", "auto")
    if tick_color == "auto":
        tick_color = theme_tick  # Explicitly set based on theme

    # Build label kwargs with color if specified
    name_color, title_color = (ps.get(name, text_color) for name in ("name_color", "title_color"))
    label_kwargs = {"fontsize": ps.get("axis_label_fontsize", 12)}
    title_kwargs = {"fontsize": ps.get("title_fontsize", 12), "pad": title_pad(ps)}
    if text_color:
        label_kwargs["color"] = name_color
        title_kwargs["color"] = title_color

    # Apply custom labels and fontsizes
    # For WCS axes, we need to re-set the label to apply fontsize
    if hasattr(ax, "coords"):
        # (by the axis: for set_xlabel and get_xlabel a WCSAxes works all its
        # ticks out anew, each time)
        for coord in (ax.coords[0], ax.coords[1]):
            coord.set_axislabel(coord.get_axislabel(), **label_kwargs)
    else:
        ax.set_xlabel(ax.get_xlabel(), **label_kwargs)
        ax.set_ylabel(ax.get_ylabel(), **label_kwargs)
    if ps.get("xlabel"):
        ax.set_xlabel(ps["xlabel"], **label_kwargs)
    if ps.get("ylabel"):
        ax.set_ylabel(ps["ylabel"], **label_kwargs)

    if ps.get("title"):
        ax.set_title(ps["title"], **title_kwargs)
    else:
        ax.set_title(ax.get_title(), **title_kwargs)

    # Apply tick settings with separate tick color (tick marks only)
    tick_params = {
        "axis": "both",
        "which": "major",
        "labelsize": ps.get("axis_tick_fontsize", 10),
        "direction": ps.get("tick_direction", "in"),
        "length": ps.get("tick_length", 4),
        "width": ps.get("tick_width", 1.0),
    }
    pad = {"pad": ps["tick_pad"]} if "tick_pad" in ps else {}
    tick_params.update(pad)
    if tick_color:
        tick_params["color"] = tick_color  # Only tick marks, not labels
    if text_color:
        tick_params["labelcolor"] = text_color  # Tick labels use text color
    ax.tick_params(**tick_params)

    # For WCSAxes, also apply tick mark colors via coords (not tick labels)
    if hasattr(ax, "coords"):
        try:
            for coord in ax.coords:
                if tick_color:
                    coord.set_ticks(color=tick_color)
                if text_color:
                    coord.set_ticklabel(color=text_color)
        except Exception as e:
            if on_error:
                on_error(f"Colours of the ticks not set: {e}")

    if cb is not None:
        # Apply colorbar settings with separate tick color
        cb_tick_params = {
            "labelsize": ps.get("colorbar_tick_fontsize", 10),
            "direction": ps.get("tick_direction", "in"),
            "length": ps.get("tick_length", 4),
            "width": ps.get("tick_width", 1.0),
            **pad,
        }
        if tick_color:
            cb_tick_params["color"] = tick_color  # Only tick marks
        if text_color:
            cb_tick_params["labelcolor"] = text_color  # Tick labels use text color
        cb.ax.tick_params(**cb_tick_params)

        # Set colorbar label - use custom label or BUNIT from image
        # (none for a quantity without a unit: a ratio's colorbar is bare)
        colorbar_label = ps.get("colorbar_label", "") or scaled_unit(cb, bunit or "")
        cb_label_kwargs = {"fontsize": ps.get("colorbar_label_fontsize", 10)}
        if text_color:
            cb_label_kwargs["color"] = name_color
        cb.set_label(colorbar_label, **cb_label_kwargs)

    # Apply text color to labels and title
    if text_color:
        ax.xaxis.label.set_color(name_color)
        ax.yaxis.label.set_color(name_color)
        ax.title.set_color(title_color)

    # Apply background colors
    plot_bg = ps.get("plot_bg_color", "auto")
    figure_bg = ps.get("figure_bg_color", "auto")

    # Resolve defaults from current theme (stored in rcParams)
    from matplotlib import rcParams

    if plot_bg == "auto":
        plot_bg = rcParams.get("axes.facecolor", "white")
    if figure_bg == "auto":
        figure_bg = rcParams.get("figure.facecolor", "white")

    if plot_bg:
        try:
            ax.set_facecolor(plot_bg)
        except ValueError:
            pass  # Invalid color, ignore

    if figure_bg:
        try:
            figure.patch.set_facecolor(figure_bg)
            figure.set_facecolor(figure_bg)
        except ValueError:
            pass  # Invalid color, ignore

    # Apply border (spine) color and width
    border_color = ps.get("border_color", "auto")
    border_width = ps.get("border_width", 1.0)

    if border_color == "auto":
        border_color = theme_border

    cb_spines = list(cb.ax.spines.values()) if cb is not None else []
    if border_color:
        for spine in ax.spines.values():
            spine.set_color(border_color)
        # For WCSAxes, also set frame color
        if hasattr(ax, "coords") and hasattr(ax.coords, "frame"):
            try:
                ax.coords.frame.set_color(border_color)
            except Exception:
                pass
        # Apply to colorbar borders
        for spine in cb_spines:
            spine.set_color(border_color)

    # Apply border width to main axes
    for spine in ax.spines.values():
        spine.set_linewidth(border_width)
    # For WCSAxes frame width
    if hasattr(ax, "coords") and hasattr(ax.coords, "frame"):
        try:
            ax.coords.frame.set_linewidth(border_width)
        except Exception:
            pass
    # Apply border width to colorbar
    for spine in cb_spines:
        spine.set_linewidth(border_width)


def scaled_unit(cb, unit):
    """The colorbar's label for values in ``unit``: "10⁶ K" for values in the
    millions (or thousandths), its ticks then counted in that power, instead
    of a "1e6" standing on its own over the bar."""
    largest = max((abs(v) for v in (cb.norm.vmin, cb.norm.vmax) if v is not None), default=0)
    return scaled_unit_of(cb.ax.xaxis if cb.orientation == "horizontal" else cb.ax.yaxis, largest, unit)


def scaled_unit_of(axis, largest, unit):
    """:func:`scaled_unit` for the ``axis`` of a plot, of values up to
    ``largest``."""
    from matplotlib.ticker import ScalarFormatter

    formatter = axis.get_major_formatter()
    axis.get_offset_text().set_visible(True)  # (of other values, it was put away below)
    if not isinstance(formatter, ScalarFormatter) or not (math.isfinite(largest) and largest > 0):
        return unit
    power = 3 * math.floor(math.log10(largest) / 3)
    if not unit or -3 < power < 6:
        return unit
    formatter.set_powerlimits((power, power))
    formatter.set_useOffset(False)  # (nor is anything taken off the ticks of a narrow range)
    axis.get_offset_text().set_visible(False)
    return f"$10^{{{power}}}$ {unit}"


def plain_numbers(cb):
    """The numbers beside the logarithmic colorbar ``cb`` as those of a ratio
    are said, "0.8", "1" and "1.2", not "8 × 10⁻¹" and "10⁰", and as many
    above 1 as below it, where a range within a decade has none but tenths."""
    from matplotlib.ticker import FuncFormatter, LogFormatter, LogLocator, MaxNLocator, NullLocator

    if not isinstance(cb.formatter, LogFormatter):
        return
    factor = cb.norm.vmax / cb.norm.vmin
    if factor < 10:
        cb.locator = MaxNLocator(8, steps=[1, 2, 5, 10])
    else:
        cb.locator = LogLocator(subs=(1, 2, 5) if factor < 1000 else (1,))
    cb.minorlocator = NullLocator()
    cb.formatter = FuncFormatter(lambda value, _place: f"{value:g}")


def strip_beside(ax, gap_pt, width_pt, along=()):
    """An axes locator: a strip ``width_pt`` wide and as tall as ``ax`` is
    drawn (the box its image settles into, once its aspect is applied),
    ``gap_pt`` to its right, both in points: right on screen, and in a file
    of another resolution. Of one along several axes it is as tall as all of
    ``along``."""
    from matplotlib.transforms import Bbox

    def locate(axes, _renderer):
        for beside in (ax, *along):
            beside.apply_aspect()
        figure = axes.figure  # (or the part of one that has the strip)
        boxes, scale = [beside.bbox for beside in along or (ax,)], figure.dpi / 72.0
        left = ax.bbox.x1 + gap_pt * scale
        low, high = min(box.y0 for box in boxes), max(box.y1 for box in boxes)
        strip = Bbox.from_extents(left, low, left + width_pt * scale, high)
        return figure.transSubfigure.inverted().transform_bbox(strip)

    return locate


def beam_ellipse(ax, major, minor, angle, style):
    """A beam of this size (pixels), its long axis at ``angle`` (degrees from
    the image's +x), in the lower left corner of the view: all of it, whichever
    way it is turned."""
    from matplotlib.patches import Ellipse

    (x0, x1), (y0, y1) = ax.get_xlim(), ax.get_ylim()
    along, up = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    wide, tall = math.hypot(major * along, minor * up) / 2, math.hypot(major * up, minor * along) / 2
    style = {**DEFAULT_BEAM_STYLE, **style}
    return Ellipse(
        # (an axis may run backwards)
        (x0 + 0.05 * (x1 - x0) + math.copysign(wide, x1 - x0), y0 + 0.05 * (y1 - y0) + math.copysign(tall, y1 - y0)),
        width=major, height=minor, angle=angle, fill=True,
        edgecolor=style["edgecolor"], facecolor=style["facecolor"],
        linewidth=style["linewidth"], alpha=style["alpha"],
    )


def clear_figure(figure):
    """``figure.clear()`` in a fraction of its time: Matplotlib first makes
    each of the axes anew, with all their ticks, and then throws them away."""
    for ax in list(figure.axes):
        for image in list(ax.images):
            # The axes, and what is on them, are in memory till Python looks for
            # cycles. An image goes at once, where nothing it has refers to it
            image.remove()
            for name in ("make_image", "seen_instead"):  # (see display_resolution.py, composite_look.draw_as)
                image.__dict__.pop(name, None)
            if image.colorbar is not None:
                image.colorbar.mappable = image.colorbar = None
        figure.delaxes(ax)
    figure.clear()


def recolour(image, norm, cmap=None):
    """Give the ``image`` drawn another ``norm``, and another colormap. Its
    colorbar is told of neither: it would lay itself out anew for each. Whoever
    shows it calls its ``update_normal(image)`` once both are there."""
    with image.callbacks.blocked(signal="changed"):
        if cmap is not None:
            image.set_cmap(cmap)
        image.set_norm(norm)


def drop_outside_ticks(cbar, vmin, vmax):
    """Keep only the colorbar ticks within [vmin, vmax]. A non-linear norm
    clips values outside its range to the ends, so Matplotlib would draw
    those ticks' labels squeezed at the ends of the colorbar. A histogram
    equalized colorbar gets its ticks at even steps along it instead: its
    round values bunch at one end, one label over the other."""
    axis = cbar.ax.xaxis if cbar.orientation == "horizontal" else cbar.ax.yaxis
    even = getattr(cbar.norm, "even_ticks", None)
    low, high = min(vmin, vmax), max(vmin, vmax)
    # (a logarithmic scale starts above a range that reaches below zero)
    low, high = max(low, cbar.norm.vmin), min(high, cbar.norm.vmax)
    axis.set_major_locator(_ticks_apart(axis.get_major_locator(), low, high, even() if callable(even) else None))


def _ticks_apart(usual, low, high, even=None):
    """A locator for the ticks from ``low`` to ``high``, those of the locator
    ``usual`` or else the ``even`` ones, whose labels have room beside each
    other on an upright colorbar, as tall as it is and with letters as large
    as they are when it is drawn: a stretch brings some of them close
    together, and so does a flat view of an image."""
    import numpy as np
    from matplotlib.ticker import Locator

    class Apart(Locator):
        own = getattr(usual, "own", usual)  # (``usual`` may be one of these)

        def __call__(self):
            axes, found = self.axis.axes, self.own()
            ticks = np.sort([tick for tick in (even or found) if low <= tick <= high])
            if len(ticks) < 2:
                return found
            if self.axis.axis_name == "x":
                return ticks
            places = axes.transData.transform(np.column_stack([np.zeros(len(ticks)), ticks]))[:, 1]
            size = self.axis.majorTicks[0].label1.get_fontsize() * axes.figure.dpi / 72
            for apart in (1.3 * size, 0.9 * size):  # (closer together rather than a single one)
                kept = []
                for at in range(len(ticks))[::-1]:
                    if not kept or places[kept[-1]] - places[at] > apart:
                        kept.append(at)
                if len(kept) > 1:
                    break
            return ticks[kept[::-1]]

    return Apart()
