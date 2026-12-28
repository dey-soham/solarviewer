"""
What is written on the figure of a plot, made to fit its page: the title, and the names of
the lines over it. Matplotlib breaks a title between its words, and one of them, the name of
a file, may be longer than a column of a paper is wide; a row of names is as long as it is.

No Qt here.
"""

import re

BREAKS = re.compile(r"(?<=[_\-])(?![_\-])|(?<=\.)(?![.\d])")  # in the name of a file, and in none of its numbers
EDGE = 3  # points, between what is written and the edge of the page
LOW = 24  # lines of text: less is a low figure


def _broken(word, fits):
    """The ``word`` on as many lines as it takes for each to be one that ``fits``."""
    lines = [""]
    for part in BREAKS.split(word):
        if lines[-1] and not fits(lines[-1] + part):
            lines.append("")
        while len(part) > 1 and not fits(part):  # (then anywhere)
            some = next((many for many in range(len(part) - 1, 1, -1) if fits(part[:many])), 1)
            lines[-1:], part = [part[:some], ""], part[some:]
        lines[-1] += part
    return "\n".join(lines)


def _in_lines(name, fits):
    """The ``name`` of a line on as many lines as it takes: broken between its words, if that is enough."""
    lines = [""]
    for word in name.split(" "):
        longer = f"{lines[-1]} {word}".lstrip()
        if fits(longer):
            lines[-1] = longer
        else:
            lines += _broken(word, fits).split("\n")
    return "\n".join(filter(None, lines))


def _width(text, renderer):
    """How wide, in pixels, words are as the Matplotlib ``text`` is written."""
    return lambda words: renderer.get_text_width_height_descent(words, text.get_fontproperties(), False)[0]


def break_titles(figure):
    """Break those words of its titles that are longer than the page is wide, once the plots
    have their places. Returns whether there were any."""
    renderer, found = figure.canvas.get_renderer(), False
    for title in (ax.title for ax in figure.axes if ax.title.get_wrap() and ax.get_title()):
        box, width = title.get_window_extent(renderer), _width(title, renderer)
        middle = (box.x0 + box.x1) / 2
        room = 2 * (min(middle, figure.bbox.width - middle) - EDGE * figure.dpi / 72)
        words = re.split(r"([ \n])", title.get_text())
        lines = [word if width(word) <= room else _broken(word, lambda part: width(part) <= room) for word in words]
        if lines != words:
            title.set_text("".join(lines))
            found = True
    return found


def is_low(figure, text):
    """Whether the names of its lines, in letters of ``text`` points, would cover much of the
    plot that fills the ``figure``."""
    return 72 * figure.get_figheight() < LOW * text


def names_over(figure, columns=5, **how):
    """Name the lines over the plots of the ``figure``, where they cover nothing: in so many
    ``columns``, or as many as the page is wide enough for. ``how`` is for Matplotlib's legend."""
    renderer, wide = figure.canvas.get_renderer(), figure.bbox.width
    for many in range(columns, 0, -1):
        legend = figure.legend(loc="outside upper center", ncols=many, frameon=False, **how)
        most = legend.get_window_extent(renderer).width
        if most <= wide:
            return
        if many > 1:
            legend.remove()
    names = legend.get_texts()
    room = max(_width(name, renderer)(name.get_text()) for name in names) - (most - wide) - EDGE * figure.dpi / 72
    for name in names:
        width = _width(name, renderer)
        name.set_text(_in_lines(name.get_text(), lambda part: width(part) <= room))
