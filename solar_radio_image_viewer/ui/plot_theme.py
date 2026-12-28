"""
The plots of the windows in the theme's colours, those of Matplotlib and those
of pyqtgraph alike: a card in a line, small numbers in the colour of labels,
the names of the axes a step quieter, a grid of the same line. What a plot
shows (colormaps, curves) is its own business: ``curve`` and ``curve_colors``
of the palette are for that, and the accent never is.

Matplotlib's rcParams only reach figures made after they are set, so a figure
that lives through a theme change calls ``follow_theme``.
"""

from PyQt5.QtGui import QColor, QPalette

from .icons import set_icon
from .styles import FONT_BODY, FONT_CAPTION, text_font, theme_manager, themed


def style_plot(plot, palette, sides=("left", "bottom")):
    """A plot of pyqtgraph (its PlotWidget): its ground and frame, and its axes
    at ``sides``, whose names keep their words."""
    plot.setBackground(palette["window"])
    frame = plot.getViewBox()
    frame.setBackgroundColor(palette["surface"])
    frame.setBorder(palette["line"], width=1)
    frame.border = None  # (with it the frame is drawn twice, and two of its sides are twice as wide on a scaled screen)
    for side in sides:
        axis = plot.getAxis(side)
        style_axis(axis, palette)
        axis.setLabel(axis.labelText, **name_style(palette))


def style_axis(axis, palette):
    """An axis of pyqtgraph: its values, and no line of its own."""
    axis.setPen(None)
    axis.setTextPen(palette["text_2"])
    axis.setTickFont(text_font(FONT_CAPTION))
    axis.setStyle(tickLength=0, tickAlpha=0, tickTextOffset=8)  # (a tick of no length is a dot)


def name_style(palette):
    """What the ``setLabel`` of such an axis takes for its name."""
    return {"color": palette["text_3"], "font-size": f"{FONT_CAPTION}pt"}


def style_axes(ax, palette=None, font_size=FONT_CAPTION):
    """The frame, ticks, labels, title, grid and legend of Matplotlib's ``ax``."""
    p = palette or theme_manager.palette
    ax.set_facecolor(p["surface"])
    ax.title.set_color(p["text"])
    ax.title.set_fontsize(font_size + FONT_BODY - FONT_CAPTION)
    for axis in (ax.xaxis, ax.yaxis):
        axis.label.set_color(p["text_3"])
        axis.label.set_fontsize(font_size)
    ax.tick_params(which="both", colors=p["text_2"], labelsize=font_size, width=0.6)
    for spine in ax.spines.values():
        spine.set_color(p["line"])
        spine.set_linewidth(0.8)
    for line in ax.get_xgridlines() + ax.get_ygridlines():
        line.set_color(p["line"])
    legend = ax.get_legend()
    if legend is not None:
        legend.get_frame().set_facecolor(p["surface"])
        legend.get_frame().set_edgecolor(p["line"])
        for text in legend.get_texts():
            text.set_color(p["text_2"])


def style_figure(figure, palette=None, font_size=FONT_CAPTION):
    """``figure`` and all its axes (colorbars too) in the theme."""
    p = palette or theme_manager.palette
    figure.patch.set_facecolor(p["window"])
    for ax in figure.axes:
        style_axes(ax, p, font_size)
    if figure._suptitle is not None:
        figure._suptitle.set_color(p["text"])
        figure._suptitle.set_fontsize(font_size + FONT_BODY - FONT_CAPTION)


def follow_theme(widget, figure, canvas, font_size=FONT_CAPTION):
    """Style ``figure`` now and on every theme change while ``widget`` exists.
    Call it again after drawing into new axes, or call ``style_figure``."""

    def restyle(palette):
        style_figure(figure, palette, font_size)
        # (on a screen of 125 % the figure may end a pixel before its widget, which
        # Matplotlib has white)
        canvas.setPalette(QPalette(QColor(palette["window"])))
        canvas.draw_idle()

    if "draw" not in vars(canvas):
        canvas.draw = _letters_as_drawn_by_qt(canvas.draw)
    themed(widget, restyle)


def _letters_as_drawn_by_qt(draw):
    """``draw`` of a canvas with letters as wide as in the rest of the window: by
    itself Matplotlib fits their height alone to whole pixels, which makes small ones
    tall. (Files are saved by another way, and stay as they were.)"""
    from matplotlib import rc_context

    def drawn():
        with rc_context({"text.hinting": "none"}):
            draw()

    return drawn


# What the toolbar's buttons call, and the application's icon for each
# (Matplotlib's own are much heavier)
_TOOLBAR_ICONS = {
    "home": "maximize",
    "back": "undo-2",
    "forward": "redo-2",
    "pan": "hand",
    "zoom": "zoom-in",
    "configure_subplots": "frame",
    "edit_parameters": "settings-2",
    "save_figure": "save",
}


def figure_toolbar(canvas, parent=None, coordinates=True):
    """Matplotlib's navigation toolbar with the application's icons, which
    follow the theme. ``coordinates``: whether it shows where the cursor is,
    at its right end. What it saves has the colours of files."""
    from matplotlib.backends.backend_qt5agg import NavigationToolbar2QT
    from PyQt5.QtCore import QSize

    from ..processing.figure_colours import figure_palette

    class Toolbar(NavigationToolbar2QT):
        def save_figure(self, *args):
            style_figure(canvas.figure, figure_palette(theme_manager.is_dark))
            try:
                return super().save_figure(*args)
            finally:
                style_figure(canvas.figure)
                canvas.draw_idle()

    toolbar = Toolbar(canvas, parent, coordinates)
    toolbar.setIconSize(QSize(16, 16))

    for called, name in _TOOLBAR_ICONS.items():
        set_icon(toolbar._actions[called], name)
    return toolbar
