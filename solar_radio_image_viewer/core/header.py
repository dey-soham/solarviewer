"""
What stands over the image, in one row: the way to open one, what is shown, how
it is (its Stokes parameter, its unit, its coordinates), several images in one,
and the ways to save it.

The row is the page's (:class:`PageHeader`): one for all of its panes, about the
active one. What each pane has of its own in it (:class:`HeaderMixin`) are the
controls that hold how its image is shown.
"""

import os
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
from ..ui.controls import SplitButton
from ..ui.conversion_control import ConversionControl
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
DIFFERENCES = {"running": "Running difference", "base": "Difference from the base", "ratio": "Ratio to the base"}


# ------------------------------------------------------------ what is shown
class Shown(NamedTuple):
    """What the header says of an image."""

    first: str  # "13:26:41 UTC · 110.74 MHz"
    second: str = ""  # "10 March 2023 · image 21 of 59"
    shorter: tuple = ()  # the first in ever less room: "13:26:41 UTC · 111 MHz", ... "13:26:41"
    whole: str = ""  # where it is, for the tooltip
    name: str = ""  # that of its file, where the first line has it


def day_text(time):
    """The day of ``time`` ("2023-03-10T13:26:41.2") in words, "10 March 2023"."""
    found = re.match(r"(\d{4})-(\d{2})-(\d{2})", str(time or ""))
    if not found or not 1 <= int(found[2]) <= 12:
        return ""
    return f"{int(found[3])} {MONTHS[int(found[2]) - 1]} {found[1]}"


def clock_text(time):
    """The time of the day of ``time``, "13:26:41"."""
    found = re.search(r"[T ](\d{2}:\d{2}:\d{2})", str(time or ""))
    return found[1] if found else ""


def shorter_frequency(text):
    """"110.74 MHz" in less room, "111 MHz", as in all of ``text``."""
    return re.sub(
        r"(\d+\.\d+) (MHz|GHz|kHz)",
        lambda found: f"{float(found[1]):.{1 if found[2] == 'GHz' else 0}f} {found[2]}", text,
    )


def shorter_forms(first):
    """The line ``first`` in ever less room: its frequency rounded, without
    "UTC", its times alone, the first of them."""
    rounded = shorter_frequency(first)
    forms = [rounded, rounded.replace(" UTC", "")]
    clocks = re.search(r"\d\d:\d\d:\d\d(?: [−/] \d\d:\d\d:\d\d)?", first)
    if clocks:
        forms += [clocks[0], clocks[0][:8]]
    return tuple(dict.fromkeys(form for form in forms if form != first))


def _of_cube(part):
    """"Channel 3 / 64", as a title has it, in the header's words, "channel 3 of
    64"; "" of what is not of a cube."""
    found = re.fullmatch(r"(Channel|Time|Plane) ([\d,]+) / ([\d,]+)", part)
    return f"{found[1].lower()} {found[2]} of {found[3]}" if found else ""


def without_spacecraft(words):
    """"AIA 171 Å" for "SDO/AIA 171 Å": there is only one."""
    return words.removeprefix("SDO/").removeprefix("SOHO ")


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
            return Shown(name, "Loading…", whole=str(path), name=name)
        return Shown("No image", "Open one, or drop it here")
    place, total = pane.place_on_screen(), len(pane._file_list)
    at = f"image {place + 1:,} of {total:,}" if total > 1 and place >= 0 else ""
    when = str(time).replace("T", " ", 1)
    parts = [part for part in str(title).split(" · ") if part != name and not (when and part.startswith(when))]
    cube = [_of_cube(part) for part in parts]
    of_what = [without_spacecraft(part) for part, plane in zip(parts, cube) if not plane]
    cube, day, clock = " · ".join(filter(None, cube)), day_text(time), clock_text(time)
    clock = f"{clock} UTC" if clock else ""
    kind = ""
    compared = pane.compared_on_screen()
    if pane.shown_composite() is not None:
        kind, cube = "Composite", ""
        caption = pane.composite_caption().split(" · ")
        of_what = [part for part in caption if not re.fullmatch(r"\d\d:\d\d:\d\d", part)]
        clock = next((f"{part} UTC" for part in caption if part not in of_what), clock)
        first = [*of_what, clock]
    elif compared is not None:
        kind, words = DIFFERENCES[compared.kind], in_words(compared)
        sign = f" {SIGNS[compared.kind]} "
        of_what = [part.replace(f" {WORDS[compared.kind]} ", sign) for part in of_what if part != words.times]
        first = [words.clocks or clock, *of_what]
    elif clock:
        first = [clock, *(of_what or [name])]  # (one whose header says no frequency goes by its name)
    else:
        height = " × ".join(f"{size:,}" for size in pane._full_image_shape[:2])
        second = " · ".join(filter(None, [*of_what, f"{height} pixels", cube, at]))
        return Shown(name, second, whole=str(path), name=name)
    if is_made_up(pane.current_header):
        kind = MADE_UP
    first = " · ".join(filter(None, first)) or name
    second = " · ".join(filter(None, [kind, day, cube, at]))
    return Shown(first, second, shorter_forms(first), str(path), name if first.endswith(name) else "")


def _width(text, font):
    """What ``text`` needs, with room for every number that may come in the place
    of its own while the images are gone through."""
    metrics = QFontMetricsF(font)
    return metrics.horizontalAdvance(with_widest_digits(metrics, re.sub(r"\b([\d,]+) of ([\d,]+)", r"\2 of \2", text)))


class ShownTitle(QAbstractButton):
    """What is shown, in two lines: when and what, and under that the day and
    which of the images of its folder it is. A press opens what else there is to
    know of it. Too little room for all, the name of a file is shortened, the line
    under it goes, its frequency is rounded, and last it is as short as it can be:
    the bar it is in says when."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.TabFocus)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.setFixedHeight(TITLE_HEIGHT)
        self._shown = Shown("")
        self._line = self._whole = self._uncut = True

    def show_image(self, shown):
        if shown == self._shown:
            return
        widths = self._widths()
        self._shown = shown
        self.setText(shown.first)
        self.setAccessibleName(". ".join(filter(None, shown[:2])))
        self.setToolTip(as_typed(shown.whole or shown.first) + "\nClick for all that is known of it")
        if self._widths() != widths:
            self.updateGeometry()
        self.update()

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
            lines.append((QFontMetricsF(font).elidedText(self._shown.second, Qt.ElideMiddle, room), font, "text_3"))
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
        """What the first line needs in its longest form and in its shortest,
        and what the second does."""
        forms, font = self._forms(), text_font(FONT_BODY, "medium")
        return (
            _width(forms[0], font), _width(forms[-1], font),
            _width(self._shown.second, text_font(FONT_CAPTION)) if self._line else 0,
        )

    def sizeHint(self):
        first, _shortest, second = self._widths()
        return QSize(int(max(first, second)) + 2 * SPACE_S + 1, TITLE_HEIGHT)

    def minimumSizeHint(self):
        whole, shortest = self.sizeHint().width(), int(self._widths()[1]) + 2 * SPACE_S + 1
        room = NAMED_LEAST if self._shown.name else TITLE_LEAST
        return QSize(min(whole, room) if self._uncut else min(shortest, TITLE_CUT), TITLE_HEIGHT)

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
        row.addWidget(self.title)
        self.panes = ShownOnly()
        self.panes.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        row.addWidget(self.panes)
        row.addStretch(1)
        self.combine_button = SplitButton("Combine", "combine", self.open_combine_card, QMenu(self), quiet=True)
        self.combine_button.button.setCheckable(True)
        self.combine_button.arrow.setToolTip("Side by side, differences")
        self.combine_button.arrow.menu().aboutToShow.connect(self._fill_combine_menu)
        self.alone_button = QToolButton()  # (while several images are combined)
        self.alone_button.setObjectName("AloneButton")
        self.alone_button.setAccessibleName("Show this image alone")
        self.alone_button.setProperty("on", True)
        set_icon(self.alone_button, "x", 14)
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
            [_Step(self.title.show_whole)],
            [_Step(self._name_stokes)],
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
            pane.top_bar.layout().setSpacing(SPACE_S if self._step else SPACE_L)
            alone = pane.stokes_picker.isHidden()  # (then it is all there is to say)
            pane.stokes_label.setVisible(bool(pane.stokes_offered()) and (self._stokes_named or alone))

    def _set_step(self, step):
        super()._set_step(step)
        self._arrange()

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
        button, word = self.combine_button.button, state or "Combine"
        button.setChecked(bool(state))
        if button.property("words") == word and button.property("on") == bool(state):
            return
        button.setProperty("words", word)
        button.setAccessibleName(word)
        if button.text():
            button.setText(word)
        button.setToolTip(
            f"{state} (C): other images with this one, or in another way" if state
            else "Combine (C): this image with others, in one picture, side by side or as a difference"
        )
        for part in (button, self.combine_button.arrow):  # (the three are one while it is on)
            part.setProperty("on", bool(state))
            self.style().unpolish(part)
            self.style().polish(part)
        self.alone_button.setVisible(bool(state))
        self.alone_button.setToolTip("Show this image alone")

    # ------------------------------------------------------------ its menus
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
        connection = window.remote_connection
        if connection is not None and connection.is_connected():
            menu.addAction(f"From {connection.connection_info}…").triggered.connect(window.show_remote_file_browser)
        else:
            menu.addAction("From a server…").triggered.connect(window.show_remote_connection_dialog)
        menu.addAction("Download solar images…").triggered.connect(window.launch_data_downloader_gui)
        menu.addSeparator()
        menu.addAction("Open session…").triggered.connect(window.choose_session)
        window.offer_sessions()
        again = menu.addAction("Reopen last session")
        again.setEnabled(window.reopen_session_act.isEnabled())
        again.setToolTip(window.reopen_session_act.toolTip())
        again.triggered.connect(window.reopen_last_session)

    def _save(self):
        self._window().export_data()

    def _fill_save_menu(self):
        menu, window = self.save_button.arrow.menu(), self._window()
        menu.clear()
        menu.addAction("Save figure…\tCtrl+S").triggered.connect(window.export_data)
        menu.addSeparator()
        menu.addAction("Copy picture\tCtrl+C").triggered.connect(window.copy_picture)
        menu.addAction("Copy as Python").triggered.connect(window.copy_as_python)
        menu.addSeparator()
        for text, commands in (("Save image data", window.image_data_menu), ("Save regions", window.region_data_menu)):
            inner = menu.addMenu(text)
            inner.setToolTipsVisible(True)
            inner.addActions(commands.actions())
            inner.menuAction().setEnabled(commands.menuAction().isEnabled())
        menu.addAction("Save video…").triggered.connect(window.show_create_video_dialog)

    # ----------------------------------------------- several images in one
    def open_combine_card(self, button=None):
        """The card with what can be made of this image and others, at
        ``button``."""
        self.refresh()  # (the press has turned it on)
        self._page.player.stop()
        self._page.active_pane.offer_composites()

    def _fill_combine_menu(self):
        page, menu, window = self._page, self.combine_button.arrow.menu(), self._window()
        page.player.stop()
        menu.clear()
        menu.addAction("Composite…\tC").triggered.connect(lambda: self.open_combine_card())
        menu.addSection("Side by side")
        menu.addActions(list(page._layout_actions.values()))
        menu.addSection("Difference")
        window._check_difference_action()
        menu.addActions(window.difference_menu.actions())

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
        bar = QWidget()
        row = QHBoxLayout(bar)
        row.setContentsMargins(SPACE_S, 0, 0, 0)
        row.setSpacing(SPACE_L)

        # The word before the letters there are, or all there is to say of an
        # image of one parameter
        stokes = QHBoxLayout()
        stokes.setSpacing(SPACE_S)
        self.stokes_label = QLabel("Stokes")
        self.stokes_label.setObjectName("Label")
        self.stokes_picker = StokesPicker()
        self.stokes_combo = self.stokes_picker.combo
        self.stokes_combo.currentTextChanged.connect(self.on_stokes_changed)
        stokes.addWidget(self.stokes_label)
        stokes.addWidget(self.stokes_picker)
        row.addLayout(stokes)

        # The loaders set the action these offer ("TB" / "FLUX", "HPC" /
        # "RA/DEC"), which is the other state than the one on
        self.tb_btn = ConversionControl(
            ("Jy/beam", "K"),
            {"TB": 0, "FLUX": 1},
            ("The values as flux density for each beam (Jy/beam)",
             "The values as brightness temperature (K), worked out with the size of the beam"),
            "This needs an image in Jy/beam or K, with beam information",
        )
        self.tb_btn.setEnabled(False)  # enabled when the units are Jy/beam or K
        self.tb_btn.clicked.connect(self._toggle_tb_mode)
        row.addWidget(self.tb_btn)
        self.hpc_btn = ConversionControl(
            ("RA/Dec", "Solar XY"),
            {"HPC": 0, "RA/DEC": 1},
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
        if self.current_image_data is None or self.image_kind() != "radio" or self.painted_composite() is not None:
            return ()
        return tuple(self._available_stokes)

    def show_header_context(self, time):
        """What the header says of the image shown, at ``time``."""
        loaded = self.current_image_data is not None
        if not loaded:
            self.tb_btn.clear()
            self.hpc_btn.clear()
            for button in (self.tb_btn, self.hpc_btn):
                button.setEnabled(False)  # (loading an image enables them)
        offered = self.stokes_offered()
        self.stokes_picker.setVisible(len(offered) > 1)
        self.stokes_label.setText("Stokes" if len(offered) > 1 else f"Stokes {''.join(offered)}")
        for control in (self.tb_btn, self.hpc_btn):
            control.setVisible(control.isEnabledTo(self.top_bar))
