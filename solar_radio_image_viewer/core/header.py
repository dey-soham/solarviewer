"""
What stands over the image, in one row: the way to open one, what is shown, how
it is (its Stokes parameter, its unit, its coordinates), several images in one,
and the ways to save it.

The row is the page's (:class:`PageHeader`): one for all of its panes, about the
active one. What each pane has of its own in it (:class:`HeaderMixin`) are the
controls that hold how its image is shown.
"""

import os
import posixpath
import re
from typing import NamedTuple

from PyQt5.QtCore import QRectF, QSize, Qt
from PyQt5.QtGui import QColor, QFontMetricsF, QPainter
from PyQt5.QtWidgets import (
    QAbstractButton,
    QHBoxLayout,
    QLabel,
    QMenu,
    QSizePolicy,
    QStackedWidget,
    QToolButton,
    QWidget,
)

from ..processing.dependencies import CASA_AVAILABLE, NO_CASA
from ..processing.differences import SIGNS, WORDS, in_words
from ..processing.example_data import MADE_UP, is_made_up
from ..ui.controls import CardButton, SplitButton
from ..ui.conversion_control import ConversionControl
from ..ui.document_tabs import shorter_frequency
from ..ui.icons import set_icon
from ..ui.recent_files import recent_images
from ..ui.stokes_picker import StokesPicker
from ..ui.styles import (
    FONT_BODY,
    FONT_CAPTION,
    RADIUS,
    SPACE_L,
    SPACE_M,
    SPACE_S,
    text_font,
    theme_manager,
)
from ..ui.timeline import time_text
from ..ui.widgets import as_typed, with_widest_digits
from .figure_toolbar import _CanvasBar

HEADER_HEIGHT = 48
TITLE_HEIGHT = 40
# Pixels that what is shown has, if it needs them, where that has the name of a file
# in it, which can be shortened, and once nothing else can give way
TITLE_LEAST, NAMED_LEAST, TITLE_CUT = 320, 240, 104
NAME_LETTERS = 12  # of a name in less than that nothing is left to read
RECENT = 8  # files at the arrow of Open
MONTHS = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)  # fmt: skip
# What a difference is called under its times
DIFFERENCES = {"running": "Running difference", "base": "Difference from", "ratio": "Ratio to"}


# ------------------------------------------------------------ what is shown
class Shown(NamedTuple):
    """What the header says of an image."""

    first: str  # "13:26:41 UTC · 110.74 MHz"
    second: str = ""  # "10 March 2023 · image 21 of 59"
    shorter: tuple = ()  # the first in ever less room: "13:26:41 UTC · 111 MHz", ... "13:26:41"
    whole: str = ""  # where it is, for the tooltip, and the day if the second line has no room for that
    name: str = ""  # that of its file, where the first line has it
    own: str = ""  # what that has of its own, of several of one time: "…uniform.fits"
    briefer: tuple = ()  # the second in ever less room: without the day, without the number
    keeps: tuple = ()  # (first lines, second lines) that there is always room for: those of the image and of a difference


def day_text(time):
    """The day of ``time`` ("2023-03-10T13:26:41.2") in words, "10 March 2023"."""
    found = re.match(r"(\d{4})-(\d{2})-(\d{2})", str(time or ""))
    if not found or not 1 <= int(found[2]) <= 12:
        return ""
    return f"{int(found[3])} {MONTHS[int(found[2]) - 1]} {found[1]}"


def clock_text(time, decimals=0):
    """The time of the day of ``time``, "13:26:41", or with so many ``decimals``
    of a second "13:26:41.50", as the strip has it."""
    found = re.search(r"[T ](\d{2}:\d{2}:\d{2})(?:\.(\d+))?", str(time or ""))
    if not found:
        return ""
    return found[1] + (f".{(found[2] or '')[:decimals]:0<{decimals}}" if decimals else "")


def _clock_in_strip(time, strip, place):
    """The time of the day of ``time`` with the digits that tell the images of the
    ``strip`` apart, which has that image at ``place``. ``time`` is that of a title,
    cut to a tenth of a second: what comes after that only the strip knows, once it
    has read when each was taken."""
    track = strip.track
    if not strip.decimals or not 0 <= place < track.count:
        return clock_text(time)
    clock, whole = clock_text(time, 1), time_text(track.times[place], strip.decimals)
    return whole if clock and whole.startswith(clock) else clock


def clock_on_screen(pane):
    """The time of the day of the image on the screen of ``pane``, with the digits of its strip."""
    line = pane.timeline
    return _clock_in_strip(pane.image_on_screen()[2], line.strip, line.place_on_screen())


def shorter_forms(first):
    """The line ``first`` in ever less room: its frequency rounded, without
    "UTC", its times alone, the first of them."""
    rounded = shorter_frequency(first)
    forms = [rounded, rounded.replace(" UTC", "")]
    clocks = re.search(r"\d\d:\d\d:\d\d(?:\.\d+)?(?: [−/] \d\d:\d\d:\d\d(?:\.\d+)?)?", first)
    if clocks:
        forms += [clocks[0], clocks[0][:8]]
    return tuple(dict.fromkeys(form for form in forms if form != first))


def of_cube(part):
    """"Channel 3 / 64", as a title has it, in the header's words, "channel 3 of
    64"; "" of what is not of a cube."""
    found = re.fullmatch(r"(Channel|Time|Plane) ([\d,]+) / ([\d,]+)", part)
    return f"{found[1].lower()} {found[2]} of {found[3]}" if found else ""


def without_spacecraft(words):
    """"AIA 171 Å" for "SDO/AIA 171 Å": there is only one."""
    return words.removeprefix("SDO/").removeprefix("SOHO ")


def _place_of(pane, path):
    """Where the image at ``path`` is, as one can type it: an image from a server
    is there, not where its copy is."""
    there = pane._server_image
    if there is None or not path:
        return str(path)
    return f"{there.account}:{posixpath.join(posixpath.dirname(there.path), os.path.basename(str(path).rstrip('/')))}"


def what_is_shown(pane):
    """The :class:`Shown` of the image on the screen of ``pane``."""
    path, title, time = (what or "" for what in pane.image_on_screen())
    name = os.path.basename(str(path).rstrip("/"))
    if pane.current_image_data is None:
        waiting = pane.session_waiting
        if waiting is not None:  # (an image of a session, on a server)
            place = waiting["file"]
            its = os.path.basename(place["path"])
            return Shown(its, f"Waits for {place['server']}", whole=place["path"], name=its)
        if name:
            return Shown(name, "Loading…", whole=_place_of(pane, path), name=name)
        return Shown("No image", "Open one, or drop it here")
    line = pane.timeline  # (its places are those of the strip, at one frequency of several)
    place, total, of_times = line.place_on_screen(), len(line.steps), line.along_planes and line.kind == "image"
    if line.along_planes and not of_times:
        place, total = pane.place_on_screen(), len(pane._file_list)
    at = f"image {place + 1:,} of {total:,}" if total > 1 and place >= 0 else ""
    when = str(time).replace("T", " ", 1)
    if pane.shown_composite() is not None:
        title = pane.own_name()  # (what it is itself: how much room that needs)
    parts = [part for part in str(title).split(" · ") if part != name and not (when and part.startswith(when))]
    cube = [of_cube(part) for part in parts]
    of_what = [without_spacecraft(part) for part, plane in zip(parts, cube) if not plane]
    cube = "" if of_times else " · ".join(filter(None, cube))
    day, clock = day_text(time), _clock_in_strip(time, line.strip, place)
    own = line.own_part(path) if clock and path else ""
    made_up = MADE_UP if is_made_up(pane.current_header) else ""
    compared = pane.compared_on_screen()
    if compared is not None:
        sign, times = f" {SIGNS[compared.kind]} ", in_words(compared).times  # (as the title has them)
        of_what = [part.replace(f" {WORDS[compared.kind]} ", sign) for part in of_what if part != times]
    keeps = ()
    if clock and at:
        its = [" · ".join([when, *(of_what or [name])]) for when in (f"{clock} UTC", f"{clock} − {clock}")]
        under = made_up or DIFFERENCES["running"]
        keeps = its, [" · ".join(filter(None, said)) for said in ([made_up, own or day, cube, at], [under, cube, at])]
    clock = f"{clock} UTC" if clock else ""
    kind = ""
    if pane.shown_composite() is not None:
        kind, cube = "Composite", ""
        caption = pane.composite_caption(whole=True).split(" · ")
        of_what = [part for part in caption if not re.fullmatch(r"\d\d:\d\d:\d\d", part)]
        second = next((part for part in caption if part not in of_what), "")  # (its time to that)
        clock = clock if clock.startswith(second) else f"{second} UTC"
        first = [*of_what, clock]
    elif compared is not None:
        kind, words = DIFFERENCES[compared.kind], in_words(compared, line.strip.decimals)
        if compared.kind != "running":
            from_first = pane.difference is not None and not pane.difference.base
            which = words.clocks.rpartition(" ")[2] or "another image"  # (its time, as it stands behind the other)
            kind = f"{kind} {'the first image' if from_first else which}"
        first = [words.clocks or clock, *of_what]
    elif clock:
        first = [clock, *(of_what or [name])]  # (one whose header says no frequency goes by its name)
    else:
        height = " × ".join(f"{size:,}" for size in pane._full_image_shape[:2])
        second = " · ".join(filter(None, [*of_what, f"{height} pixels", cube, at]))
        return Shown(name, second, whole=_place_of(pane, path), name=name)
    kind = made_up or kind
    first = re.sub("^an image ", "An image ", " · ".join(filter(None, first))) or name  # (at three times, say)
    second = " · ".join(filter(None, [kind, own or day, cube, at]))
    briefer = tuple(" · ".join(filter(None, [kind, *more])) for more in ((cube, at), (cube,), ())) if kind else ()
    whole = "\n".join(filter(None, [_place_of(pane, path), (own or kind) and day]))
    return Shown(first, second, shorter_forms(first), whole, name if first.endswith(name) else "", own, briefer, keeps)


_known = {}  # (a font, a text with 0 for each of its digits): how wide it is


def _width(text, font):
    """What ``text`` needs, with room for every number that may come in the place
    of its own while the images are gone through. (So it is measured for the first alone.)"""
    text = re.sub(r"[0-9]", "0", re.sub(r"\b([\d,]+) of ([\d,]+)", r"\2 of \2", text))
    known = font.key(), text
    if known not in _known:
        if len(_known) > 500:
            _known.clear()
        metrics = QFontMetricsF(font)
        _known[known] = metrics.horizontalAdvance(with_widest_digits(metrics, text))
    return _known[known]


class ShownTitle(QAbstractButton):
    """What is shown, in two lines: when and what, and under that the day and
    which of the images of its folder it is. A press opens what else there is to
    know of it. Too little room for all, the name of a file is shortened, the line
    under it goes, its frequency is rounded, and last it is as short as it can be:
    the bar it is in says when.

    Where a difference can be made of the image it is as wide as that needs, too,
    and the line under one says no more than there is room for: what is beside it
    stands still."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.TabFocus)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.setFixedHeight(TITLE_HEIGHT)
        self._shown = Shown("")
        self._line = self._whole = self._uncut = True
        self._more = 0  # pixels, the room of what stood beside it

    def show_image(self, shown):
        if shown == self._shown:
            return
        widths = self._widths()
        self._shown = shown
        self.setAccessibleName(". ".join(filter(None, shown[:2])))
        self.setToolTip(as_typed(shown.whole or shown.first) + "\nClick for all that is known of it")
        if self._widths() != widths:
            self.updateGeometry()
        self.update()

    def text(self):
        """(Qt would lay the window out anew each time it is given another one.)"""
        return self._shown.first

    def has_file_name(self):
        """Whether it names the file: that does not say when it was taken, or at which frequency."""
        return bool(self._shown.name)

    def keeps_room(self):
        """Whether it is as wide as a difference of the image needs."""
        return bool(self._shown.keeps and self._line)

    def take_room(self, more):
        """It is so much wider: what stood beside it is not there now, and what comes
        after that stays where it is."""
        if more != self._more:
            self._more = more
            self._changed()

    def show_line(self, shown):
        self._line = shown
        self._changed()

    def show_whole(self, shown):
        self._whole = shown
        self._changed()

    def show_uncut(self, shown):
        self._uncut = shown
        self._changed()

    def _changed(self):
        self.updateGeometry()
        self.update()

    def _forms(self):
        """The first line, longest first, as short as it may be now."""
        forms = (self._shown.first, *self._shown.shorter)
        if not self._uncut:
            return forms
        return forms[:1] if self._whole else forms[1:2] or forms[:1]

    def _lines(self):
        """(text, its font, its colour) of what there is room for."""
        room, font = self.width() - 2 * SPACE_S, text_font(FONT_BODY, "medium")
        lines = [(self._first(room, font), font, "text")]
        if self._shown.second and self._line:
            font = text_font(FONT_CAPTION)
            forms = self._shown.second, *self._shown.briefer
            second = next((form for form in forms if _width(form, font) <= room), forms[-1])
            lines.append((QFontMetricsF(font).elidedText(second, Qt.ElideMiddle, room), font, "text_3"))
        return lines

    def _first(self, room, font):
        """The first line in its longest form for ``room``, the name of a file
        without its middle where that is enough."""
        metrics, forms, name = QFontMetricsF(font), self._forms(), self._shown.name
        for form in forms:
            if _width(form, font) <= room:
                return form
            if name and name in form:
                left = metrics.elidedText(name, Qt.ElideMiddle, room - _width(form.replace(name, ""), font))
                if len(left) >= NAME_LETTERS:
                    return form.replace(name, left)
        return metrics.elidedText(forms[-1], Qt.ElideMiddle, room)

    def _widths(self):
        """What the first line needs in its longest form and in its shortest, what
        the second does, in its shortest where it has others, and what there is
        always room for."""
        forms, font, small = self._forms(), text_font(FONT_BODY, "medium"), text_font(FONT_CAPTION)
        firsts, seconds = self._shown.keeps or ((), ())
        kept = [_width(line, font) for line in firsts] + [_width(line, small) for line in seconds] if self._line else []
        second = _width((self._shown.second, *self._shown.briefer)[-1 if firsts else 0], small) if self._line else 0
        return _width(forms[0], font), _width(forms[-1], font), second, max(kept, default=0)

    def sizeHint(self):
        first, _shortest, second, kept = self._widths()
        return QSize(int(max(first, second, kept + self._more)) + 2 * SPACE_S + 1, TITLE_HEIGHT)

    def minimumSizeHint(self):
        first, shortest, second, _kept = (int(width) + 2 * SPACE_S + 1 for width in self._widths())
        room = NAMED_LEAST if self._shown.name else TITLE_LEAST
        return QSize(min(max(first, second), room) if self._uncut else min(shortest, TITLE_CUT), TITLE_HEIGHT)

    def enterEvent(self, event):
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        palette = theme_manager.palette
        if self.underMouse() or self.isDown():
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(palette["fill_hover" if self.isDown() else "fill"]))
            painter.drawRoundedRect(QRectF(self.rect()), RADIUS, RADIUS)
        lines = self._lines()
        heights = [QFontMetricsF(font).height() for _text, font, _ink in lines]
        y = (self.height() - sum(heights)) / 2
        for (text, font, ink), height in zip(lines, heights):
            painter.setFont(font)
            painter.setPen(QColor(palette[ink]))
            painter.drawText(QRectF(SPACE_S, y, self.width() - SPACE_S, height), Qt.AlignVCenter | Qt.AlignLeft, text)
            y += height
        painter.end()


# ---------------------------------------------------------------- the row
class ShownOnly(QStackedWidget):
    """Several widgets in one place, which is as large as the one shown."""

    def sizeHint(self):
        shown = self.currentWidget()
        return shown.sizeHint() if shown is not None else QSize(0, 0)

    def minimumSizeHint(self):
        shown = self.currentWidget()
        return shown.minimumSizeHint() if shown is not None else QSize(0, 0)


class _Step:
    """A part of the header that gives way: ``show(bool)`` has it whole, or not."""

    def __init__(self, show):
        self.setVisible = show


class PageHeader(_CanvasBar):
    """The header of ``page`` (core.compare.ImagePage). ``panes`` is the place for
    what each pane has of its own in it."""

    def __init__(self, page):
        super().__init__()
        self.setObjectName("TopBar")
        self.setFixedHeight(HEADER_HEIGHT)
        self._page = page
        row = QHBoxLayout(self)
        row.setContentsMargins(SPACE_M, 0, SPACE_M, 0)
        row.setSpacing(SPACE_S)
        self.open_button = SplitButton("Open…", "folder-open", self._open, QMenu(self))
        self.open_button.button.setToolTip("Open (Ctrl+O): images, CASA images and dynamic spectra")
        self.open_button.arrow.setToolTip("Recent files, a server, downloads, sessions")
        self.open_button.arrow.menu().aboutToShow.connect(self._fill_open_menu)
        row.addWidget(self.open_button)
        self.title = ShownTitle()
        self.title.clicked.connect(lambda: page.show_page("Info"))
        self.title.setContextMenuPolicy(Qt.CustomContextMenu)
        self.title.customContextMenuRequested.connect(self._open_name_menu)
        row.addWidget(self.title)
        self.panes = ShownOnly()
        self.panes.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        row.addWidget(self.panes)
        row.addStretch(1)
        self.combine_button = CardButton("Combine", "combine", self.open_combine_card)
        self.combine_button.setCheckable(True)
        self.alone_button = QToolButton()  # (while several images are combined)
        self.alone_button.setObjectName("AloneButton")
        self.alone_button.setAccessibleName("Show this image alone")
        self.alone_button.setProperty("on", True)
        set_icon(self.alone_button, "x")
        self.alone_button.clicked.connect(self._show_alone)
        self.alone_button.hide()
        combine = QHBoxLayout()
        combine.setSpacing(0)
        combine.addWidget(self.combine_button)
        combine.addWidget(self.alone_button)
        row.addLayout(combine)
        self.save_button = SplitButton("Save", "save", self._save, QMenu(self))
        self.save_button.button.setToolTip("Save figure (Ctrl+S): for a paper, a slide or as it looks here")
        self.save_button.arrow.setToolTip("Copy the picture, save the data, the regions, a video")
        self.save_button.arrow.menu().aboutToShow.connect(self._fill_save_menu)
        row.addWidget(self.save_button)
        self.inspector_button = QToolButton()
        self.inspector_button.setObjectName("AloneButton")
        self.inspector_button.setAccessibleName("The panel at the right")
        set_icon(self.inspector_button, "panel-right", 16)
        self.inspector_button.clicked.connect(lambda: page.unfold_inspector(not page.inspector_unfolded()))
        row.addWidget(self.inspector_button)
        self.optional = [
            [_Step(self.combine_button.set_words_shown)],
            [_Step(self.title.show_line)],
            [_Step(self._name_stokes)],  # (nothing is lost with it, as with the figures of a frequency)
            [_Step(self.title.show_whole)],
            [_Step(self.save_button.set_words_shown)],
            [_Step(self.open_button.set_words_shown)],
            [_Step(self.title.show_uncut)],
        ]
        self._stokes_named = True
        self.refresh()

    def _name_stokes(self, named):
        """The word before the letters I, Q, U and V, which are known without it."""
        self._stokes_named = named
        self._arrange()

    def _arrange(self):
        """What the active pane has in the row follows the room there is."""
        pane = self._page.active_pane
        if pane is not None:
            row, spacing = pane.top_bar.layout(), SPACE_S if self._step else SPACE_L
            if row.spacing() != spacing:  # (Qt lays the row out anew even if it has it already)
                row.setSpacing(spacing)
            alone = pane.stokes_picker.isHidden()  # (then it is all there is to say)
            pane.stokes_label.setVisible(bool(pane.stokes_offered()) and (self._stokes_named or alone))
            gone = pane.width_of_stokes(self._stokes_named)
            self.title.take_room(gone and gone + spacing)

    def _set_step(self, step):
        super()._set_step(step)
        self._arrange()
        self._needs[step] = self._need()  # (its parts stand closer by now: else fit() finds another each time, without end)

    def _need(self):
        """Whole, it needs what it does with a difference or a composite, too: where
        that has its parts stand closer they do before, and nothing moves."""
        need, combine, title = super()._need(), self.combine_button, self.title
        if self._step:
            return need
        width = combine.fontMetrics().horizontalAdvance
        need += max(0, max(map(width, ("Difference", "Composite"))) - width(combine.text()))
        if self.alone_button.isHidden():
            need += self.alone_button.sizeHint().width()
        return need + (title.sizeHint().width() - title.minimumSizeHint().width() if title.keeps_room() else 0)

    # --------------------------------------------------------- its state
    def refresh(self):
        """What is shown is another image, or it is shown in another way."""
        page = self._page
        pane = page.active_pane
        if pane is None:
            return
        self.title.show_image(what_is_shown(pane))
        self._arrange()
        self._say_combined(page.combined())
        self.inspector_button.setToolTip(
            "Hide the panel (I): the picture has its room" if page.inspector_unfolded() else "Show the panel (I)"
        )

    def _say_combined(self, state):
        """Combine says as what several images are shown now ("Composite"), is
        on, and has beside it the way back; ``state`` is "" for one image."""
        button, word = self.combine_button, state or "Combine"
        button.setChecked(bool(state))
        if button.property("words") == word and button.property("on") == bool(state):
            return
        button.setProperty("words", word)
        self._needs = {}  # (the word may be out of sight now: how much room it takes is another)
        button.setAccessibleName(word)
        if button.text():
            button.setText(word)
        button.setToolTip(
            f"{state} (C): other images with this one, or in another way" if state
            else "Combine (C): this image with others, in one picture, side by side or as a difference"
        )
        button.setProperty("on", bool(state))  # (it and the way back are one then)
        self.style().unpolish(button)
        self.style().polish(button)
        self.alone_button.setVisible(bool(state))
        self.alone_button.setToolTip("Show this image alone")

    # ------------------------------------------------------------ its menus
    def _open_name_menu(self, at):
        """What one wants with the file of the image, at its name."""
        self._page.player.stop()  # (it is of the image on screen)
        self._page.active_pane.name_menu(self.title).popup(self.title.mapToGlobal(at))

    def _window(self):
        return self._page.window()

    def _open(self):
        self._page.active_pane.select_file_or_directory()

    def _fill_open_menu(self):
        menu, window = self.open_button.arrow.menu(), self._window()
        menu.clear()
        menu.setToolTipsVisible(True)
        paths = recent_images()[:RECENT]
        window.add_recent(menu, paths)
        if paths:
            menu.addSeparator()
        window.look_up_commands()
        window.offer_in(menu, "connect", "open from server", "download images", "download spectra")
        menu.addSeparator()
        window.offer_in(menu, "open session", "reopen session")

    def _save(self):
        self._window().export_data()

    def _fill_save_menu(self):
        menu, window = self.save_button.arrow.menu(), self._window()
        menu.clear()
        window.look_up_commands()
        window.offer_in(menu, "save figure")
        menu.addSeparator()
        window.offer_in(menu, "copy picture", "copy as python")
        menu.addSeparator()
        window.offer_in(menu, "save image data", "save region files", "save video")

    # ----------------------------------------------- several images in one
    def open_combine_card(self, button=None):
        """The card with what can be made of this image and others, at
        ``button``."""
        self.refresh()  # (the press has turned it on)
        self._page.player.stop()
        self._page.active_pane.open_combine_card()

    def _show_alone(self):
        self._page.player.stop()
        self._page.show_alone()


class HeaderMixin:
    """Builds what a pane has of its own in the header of its page: which Stokes
    parameter, which unit and which coordinates its image is shown in.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.
    """

    def create_top_bar(self):
        """Returns the widget."""
        bar = QWidget(self.place_of_page("header"))  # (in its place from the first: see _blank_page)
        row = QHBoxLayout(bar)
        row.setContentsMargins(SPACE_S, 0, 0, 0)
        row.setSpacing(SPACE_L)

        # The word before the letters there are, or all there is to say of an
        # image of one parameter
        stokes = QHBoxLayout()
        stokes.setSpacing(SPACE_S)
        self.stokes_label = QLabel("Stokes")
        self.stokes_label.setObjectName("Label")
        self.stokes_picker = StokesPicker(bar)
        self.stokes_combo = self.stokes_picker.combo
        self.stokes_combo.currentTextChanged.connect(self.on_stokes_changed)
        stokes.addWidget(self.stokes_label)
        stokes.addWidget(self.stokes_picker)
        row.addLayout(stokes)

        self.tb_btn = ConversionControl(
            ("Jy/beam", "K"),
            ("The values as flux density for each beam (Jy/beam)",
             "The values as brightness temperature (K), worked out with the size of the beam"),
            "This needs an image in Jy/beam or K, with beam information",
        )
        self.tb_btn.setEnabled(False)  # enabled when the units are Jy/beam or K
        self.tb_btn.clicked.connect(self._toggle_tb_mode)
        row.addWidget(self.tb_btn)
        self.hpc_btn = ConversionControl(
            ("RA/Dec", "Solar XY"),
            ("As on the sky, in right ascension and declination",
             "As on the Sun, in arcseconds from the middle of its disk, solar north up (helioprojective)"),
            "This needs an image with sky coordinates" if CASA_AVAILABLE else f"This needs CASA, which {NO_CASA}",
        )
        self.hpc_btn.setEnabled(False)  # enabled with an image (loading)
        self.hpc_btn.clicked.connect(self.launch_helioprojective_viewer)
        row.addWidget(self.hpc_btn)
        return bar

    def stokes_offered(self):
        """The Stokes parameters and correlations of the file, () of an image
        that has none (a picture of the Sun's disk or corona), and of a
        composite, each of whose images has its own."""
        return self._stokes_of_image() if self.painted_composite() is None else ()

    def _stokes_of_image(self):
        there = self.current_image_data is not None and self.image_kind() == "radio"
        return tuple(self._available_stokes) if there else ()

    def width_of_stokes(self, named):
        """How wide they would be here, with the word before the letters if ``named``,
        while a composite is in the way of them; else 0."""
        its = () if self.stokes_offered() else self._stokes_of_image()
        parts = [self.stokes_picker] if len(its) > 1 else []
        if its and (named or not parts):
            parts.append(self.stokes_label)
        return sum(part.sizeHint().width() for part in parts) + SPACE_S * max(0, len(parts) - 1)

    def show_header_context(self):
        """What the header says of the image shown."""
        loaded = self.current_image_data is not None
        if not loaded:
            self.tb_btn.clear()
            self.hpc_btn.clear()
            for button in (self.tb_btn, self.hpc_btn):
                button.setEnabled(False)  # (loading an image enables them)
        its = self._stokes_of_image()
        self.stokes_picker.setVisible(len(self.stokes_offered()) > 1)
        self.stokes_label.setText("Stokes" if len(its) > 1 else f"Stokes {''.join(its)}")
        for control in (self.tb_btn, self.hpc_btn):
            control.setVisible(control.isEnabledTo(self.top_bar))
