"""
First steps: seven cards on the window as it is, one after the other, each beside the
thing it is about. Round that is a ring, and all else but the picture is a little darker.
The window goes on working under it, so that what a card asks for can be done at once:
then the card says, with a tick, what that changed. Next goes on, and "Skip the rest" is
on every card as well.

A few times a second the window is looked at: where the things are, and what of them
is another than when the card came. So nothing in the window needs to know of these
steps, and they hold on through another size, theme or tab, and through what a
dialog, for which they make way as for the full screen, has done.

``Step`` is what one card is about, ``STEPS`` are all of them, in their order;
``FirstSteps`` goes through them on a window.
"""

import logging

from PyQt5 import sip
from PyQt5.QtCore import QEvent, QObject, QPoint, QRect, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QKeyEvent, QPainter, QPainterPath, QPen, QPolygonF
from PyQt5.QtWidgets import (
    QAbstractButton, QApplication, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget,
)

from ..processing.example_data import is_made_up
from ..tools.image_stats import FLUX
from ..utils.words import listed
from .busy import is_busy
from .controls import Glide, Section
from .focus_ring import keys_in_use
from .icons import IconLabel
from .popups import paint_card, paint_shadow
from .product_names import product_words
from .styles import RADIUS_LG, SPACE_L, SPACE_M, SPACE_S, SPACE_XS, theme_manager
from .widgets import foot_buttons, link_button

logger = logging.getLogger(__name__)

WIDTH = 320  # of a card, in pixels
LOOK_MS = 120  # from one look at the window to the next
RING_MS = 260  # the way of ring and card from one thing to the next
DARKER = 0.6  # than under a shadow, as a part of that: how dark is what is not meant
EDGE = SPACE_M  # from a card to its ring, and to the window's edge
GHOST = 11  # from the edge of a quiet button to its words


# ------------------------------------------------------- the window as it is
class Now:
    """The window as it is at one look at it."""

    def __init__(self, window):
        self.window = window
        self.pane = window.tab_widget.currentWidget()
        self.page = self.pane.page
        self.has_image = self.pane.current_image_data is not None
        self.player = self.page.player

    @property
    def path(self):
        """The image on the screen, also while a movie runs."""
        return self.pane.image_on_screen()[0]

    def view(self):
        """What the numbers of the page Display are of: with another they change of
        themselves."""
        pane = self.pane
        return self.path, pane.stokes_combo.currentText(), pane.tb_btn.current_label(), pane.hpc_btn.current_label()

    def place(self, *widgets):
        """Where the ``widgets`` are in the window as far as they are in sight: a QRect,
        empty if nothing of them is."""
        found = QRect()
        for widget in widgets:
            if widget is not None and widget.isVisible():
                seen = widget.visibleRegion().boundingRect()
                found |= seen.translated(widget.mapTo(self.window, QPoint(0, 0)))
        return found


def _section_of(widget):
    """The block of a page that ``widget`` is in."""
    while widget is not None and not isinstance(widget, Section):
        widget = widget.parentWidget()
    return widget


def _bring_up(page, first, last):
    """Have the ScrollPage ``page`` show what is in it from ``first`` to ``last``, or the
    beginning of that."""
    if first is not None and last is not None:
        page.ensureWidgetVisible(last, 0, SPACE_S)
        page.ensureWidgetVisible(first, 0, SPACE_S)


# ------------------------------------------------------------------ the steps
class Step:
    """What one card is about. Its methods are given the window as it is (``Now``)."""

    title = ""
    side = "below"  # of the thing: where the card stands if there is room for it
    at_end = False  # of that side, and not where it begins
    apart = 6  # pixels from the thing to its ring
    main = "Next"  # the word of its main button

    def wanted(self, now):
        """Whether there is what it is about."""
        return True

    def bring_up(self, now):
        """Have what it is about in sight. Called as the card comes, and when the window
        has another size."""

    def place(self, now):
        """Where that is in the window, a QRect."""
        return QRect()

    def spare(self, now):
        """What else the card is not to hide, a QRect, empty for nothing: of what the panel
        has it is all beside the panel, where one sees on the picture what was changed."""
        if self.side != "left":
            return QRect()
        return QRect(0, 0, now.place(now.page.inspector).left(), now.window.height())

    def titled(self, now):
        return self.title

    def says(self, now):
        return ""

    def asks(self, now):
        """What to do, "" for nothing."""
        return ""

    def state(self, now):
        """What is another once that is done."""
        return None

    def did(self, now, was):
        """What that changed, for the line with the tick; ``was`` is the state before
        it. "": what the card asked for stays there."""
        return ""

    def of(self, now):
        """What the state is of: it begins anew with another."""
        return now.pane, now.view()

    def goes_on_now(self, now):
        """Whether it is being done at this moment: the tick waits for the end."""
        return False

    def made_way(self, window):
        """The card made way for a dialog of the ``window``, or for its finder."""

    def more(self, now):
        """(words, what they do) of a link under what it says, or None."""
        return None


class Begin(Step):
    """Before an image is open. It is none of the seven."""

    title = "Begin with an image"
    main = "Open the example"

    def place(self, now):
        page = now.pane.empty_canvas
        return now.place(page.start if page.start.isVisible() else page)

    def says(self, now):
        return (
            "The next cards show the main things one after the other, on the window itself. They need an image: "
            "one of yours, or the example."
        )

    def state(self, now):
        return now.has_image

    def of(self, now):
        return None


class WhatYouSee(Step):
    title = "What you see"

    def bring_up(self, now):
        if now.pane.composite is not None:
            now.page.show_page("Images")

    def place(self, now):
        return now.place(now.page.header.title, now.page.header.panes)

    def says(self, now):
        if now.pane.composite is not None:
            return (
                "Several images in one picture: what they are, and when they were taken. "
                "The page Images, at the right, has them one by one."
            )
        pane = now.pane
        if not pane.stokes_offered():
            return "When the picture was taken, by which telescope, and in which coordinates it is."
        # (what the file does not say the header does not have either)
        first = f"When the picture was taken, and {'at which frequency' if pane.image_frequency() else 'by which telescope'}"
        if now.page.header.title.has_file_name():
            first = "Which picture it is, by the name of its file"
        said = (("the unit", pane.tb_btn), ("the coordinates", pane.hpc_btn))
        shown = ["the polarization (Stokes I is all of the light)", *(what for what, control in said if control.isEnabled())]
        return f"{first}. Then what of it is shown: {listed(shown)}."

    def asks(self, now):
        pane = now.pane
        # (what the image does not say enough for is greyed)
        if pane.tb_btn.current_label() == "Jy/beam" and not pane.why_not_in("k"):
            return "Click K, beside Jy/beam: the values are temperatures then"
        if pane.hpc_btn.current_label() == "RA/Dec" and not pane.why_not_in("solar"):
            return "Click Solar XY: the Sun's middle is at 0"
        return ""

    def state(self, now):
        return now.view()[1:]

    def did(self, now, was):
        stokes, unit, coordinates = self.state(now)
        if unit != was[1]:
            return f"The bar beside the picture is in {unit} now"
        if coordinates != was[2]:
            return f"The axes of the picture are in {coordinates} now"
        return f"The picture shows {product_words(stokes)} now"

    def of(self, now):
        return now.pane, now.path


class RangeAndColours(Step):
    title = "Range and colours"
    side = "left"
    at_end = True  # (where the buttons are that it asks for)

    def wanted(self, now):
        return now.pane.composite is None  # (each of its images has a range of its own)

    def _sections(self, now):
        return _section_of(now.pane.cmap_combo), _section_of(now.pane.vmin_entry)

    def bring_up(self, now):
        now.page.show_page("Display")
        _bring_up(now.pane.display_page, *self._sections(now))

    def place(self, now):
        return now.place(*self._sections(now))

    def says(self, now):
        return (
            "The colours go from the lowest value of the range to the highest. "
            "A narrow range brings out what is faint, and leaves what is bright without its detail."
        )

    def asks(self, now):
        return "Click 1–99%, or drag an end of the bar"

    def state(self, now):
        # (the range that is shown, not one that is still being typed)
        pane = now.pane
        return pane._range_written, pane.cmap_combo.currentText(), pane.stretch_combo.currentText(), pane.gamma_slider.value()

    def did(self, now, was):
        if self.state(now)[0] != was[0]:
            return "The bar beside the picture has the new range now"
        return "The picture and the bar beside it have the new colours now"


class OnThePicture(Step):
    title = "On the picture"
    side = "left"

    def _rows(self, now):
        return [row for row in now.pane._overlay_rows if not row.isHidden()]

    def bring_up(self, now):
        now.page.show_page("Display")
        page, section = now.pane.display_page, _section_of(now.pane.show_beam_checkbox)
        page.bring(now.pane.show_solar_disk_checkbox)  # (which unfolds it, where the window is low)
        _bring_up(page, section, section)

    def place(self, now):
        return now.place(_section_of(now.pane.show_beam_checkbox))

    def says(self, now):
        pane, there = now.pane, [row.switch for row in self._rows(now)]
        grids = sum(grid in there for grid in (pane.show_sun_grid_checkbox, pane.show_grid_checkbox))
        listed = [
            words for words, is_there in (
                ("the beam (the finest detail there can be)", pane.show_beam_checkbox in there),
                ("the Sun's edge", pane.show_solar_disk_checkbox in there),
                ("a grid" if grids == 1 else "grids", grids),
                ("contours", pane.show_contours_checkbox in there),
                ("a scale", pane.show_scale_bar_checkbox in there),
            ) if is_there
        ]
        return f"What helps to read the picture, each with a switch: {', '.join(listed)}."

    def asks(self, now):
        pane = now.pane
        # (a composite has the Sun's edge without it)
        wanted = pane.show_solar_disk_checkbox if pane.composite is None else pane.show_sun_grid_checkbox
        for row in self._rows(now):
            if row.switch is wanted and wanted.isEnabled() and not wanted.isChecked():
                return f"Switch on {row.label.text()}"
        return "Switch one on or off"

    def state(self, now):
        return tuple(row.switch.isChecked() for row in self._rows(now))

    def did(self, now, was):
        for row, before in zip(self._rows(now), was):
            is_on = row.switch.isChecked()
            if is_on and not before and row.switch is now.pane.show_solar_disk_checkbox:
                return "The circle on the picture is the Sun's edge"
            if is_on != before:
                return f"{'On' if is_on else 'Off'} the picture now: {row.label.text()}"
        return ""


class RegionAndNumbers(Step):
    """Here one thing leads to the next on the same card: the tool, the picture, the
    numbers."""

    title = "A region and its numbers"
    apart = 2  # (the tools stand 4 apart)

    def _drawn(self, now):
        return bool(now.pane.regions)

    def _in_hand(self, now):
        return now.pane.tool_in_hand() == "region"

    def bring_up(self, now):
        self._measured = False

    @property
    def side(self):
        return self._side

    _side, _measured = "right", False

    def place(self, now):
        if self._drawn(now):
            if not self._measured:
                self._measured = True
                now.page.show_page("Measure")
            self._side = "left"
            return now.place(now.page.inspector)
        self._measured = False
        if self._in_hand(now):
            self._side = "inside"
            return now.place(now.pane.canvas)
        self._side = "right"
        return now.place(now.pane.region_button)

    def spare(self, now):
        if not self._drawn(now):
            return QRect()
        layer, outline = now.pane._region_layer, now.pane.regions[-1].outline()
        drawn = QPolygonF(layer.to_widget(outline)).boundingRect().toAlignedRect()
        return drawn.translated(layer.mapTo(now.window, QPoint(0, 0)))

    def says(self, now):
        if self._drawn(now):
            flux = now.pane.stats_table.shows(FLUX)  # (which not every image says enough for)
            first = "its flux density, its highest value" if flux else "its highest value, its mean"
            return (
                f"The numbers of the region: {first}, how much the values scatter. "
                "They follow as you move it or change its size."
            )
        return "Draw a box round something, and what is in it is measured."

    def asks(self, now):
        if self._drawn(now):
            # (with Keep drawing the tool is in the hand still: a drag in it draws another one)
            return "Drag the region by its edge to another place" if self._in_hand(now) else "Drag the region to another place"
        if self._in_hand(now):
            made_up = is_made_up(now.pane.current_header)
            burst = "the bright spot outside the Sun's edge" if made_up else "something bright"
            return f"Drag from corner to corner, round {burst}"
        return "Click Region"

    def state(self, now):
        return [region.corners for region in now.pane.regions]

    def did(self, now, was):
        return "The numbers have followed" if len(now.pane.regions) <= len(was) else "The numbers are of the new region now"

    def of(self, now):
        return now.pane, self._drawn(now), self._in_hand(now)


class ThroughTime(Step):
    title = "Through time"
    side = "above"
    apart = 2  # (the picture's axis has its name just over it)

    def wanted(self, now):
        return now.pane.timeline.wanted

    def place(self, now):
        return now.place(now.pane.timeline.strip)

    def titled(self, now):
        kind = now.pane.timeline.kind
        return self.title if kind == "image" else f"Through the {kind}s"

    def says(self, now):
        line = now.pane.timeline
        what = f"The {line.kind}s of this cube" if line.along_planes else "The images of the folder"
        shows = {"image": "what flares up stands out in it", "channel": "a spectrum"}
        curve = shows.get(line.kind, "the brightest stands out in it")
        return f"{what} in their order. The curve is the highest value of each: {curve}."

    def asks(self, now):
        return "Press Space again to stop" if now.player.playing else "Press Space, or click on the curve"

    def state(self, now):
        # (playing too: the first time a second or two go by before the next image comes)
        return now.path, now.pane.plane, now.player.playing

    def did(self, now, was):
        return f"The mark on the curve is at this {now.pane.timeline.kind} now"

    def of(self, now):
        return now.pane

    def goes_on_now(self, now):
        return now.player.playing


class Save(Step):
    title = "Save"

    def __init__(self):
        self._dialogs = 0  # how many came while this card was up

    def place(self, now):
        return now.place(now.page.header.save_button)

    def says(self, now):
        return (
            "Save writes the picture as a figure, for a paper or a slide. "
            "Its arrow has the rest: copy the picture, save its data, make a video."
        )

    def asks(self, now):
        return "Click Save: it shows the figure first"

    def state(self, now):
        return self._dialogs

    def made_way(self, window):
        self._dialogs += 1

    def of(self, now):
        return None


class FindACommand(Step):
    title = "Find a command"
    apart = 3  # (it stands in the menu bar)
    main = "Done"

    def __init__(self):
        self._found = False

    def place(self, now):
        return now.place(now.window.find_field)

    def says(self, now):
        return (
            "Whatever else you look for has a name: type a part of it, such as contour, noise or video. "
            "The keys and these steps are in Help."
        )

    def asks(self, now):
        return "Press Ctrl+K, and type"

    def state(self, now):
        return self._found

    def made_way(self, window):
        self._found = self._found or window.command_palette is not None

    def of(self, now):
        return None

    def more(self, now):
        if is_made_up(now.pane.current_header):
            return "The dynamic spectrum of this burst", now.pane.open_example_spectrum
        return None


STEPS = WhatYouSee, RangeAndColours, OnThePicture, RegionAndNumbers, ThroughTime, Save, FindACommand


# ------------------------------------------------------------ what is painted
class _Shade(QWidget):
    """What makes the window darker but for the picture and the thing meant, with the ring
    round that and the shadow of the ``card``, which it takes along. The mouse goes through
    it to the window."""

    def __init__(self, window, card):
        super().__init__(window)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.ring, self._card, self._picture = QRectF(), card, QRect()
        self._from = self._to = (QRectF(), QPoint())  # the ring and the card's corner
        self._glide = Glide(self, self._come, RING_MS)

    def show_there(self, ring, corner, picture, glide):
        """The ring at the QRect ``ring`` and the card with its ``corner`` there: they
        ``glide`` to it from where they are, or are there at once. ``picture`` is where
        that is, a QRect."""
        if picture != self._picture:
            self._picture = QRect(picture)
            self.update()
        there = QRectF(ring), corner
        if there == self._to:
            return
        self._from, self._to = (self.ring, self._card.pos()), there
        if glide and self.isVisible() and not self.ring.isEmpty() and not ring.isEmpty():
            self._glide.go(0, 1)
        else:
            self._glide.stop()
            self._come(1.0)

    def _come(self, there):
        (ring, corner), (next_ring, next_corner) = self._from, self._to
        ends = zip(ring.getRect(), next_ring.getRect())
        self.ring = QRectF(*(start + (end - start) * there for start, end in ends)) if there < 1 else next_ring
        self._card.move(corner + (next_corner - corner) * there)
        self.update()

    def paintEvent(self, _event):
        palette, painter = theme_manager.palette, QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        red, green, blue, strength = (float(part) for part in palette["shadow"][5:-1].split(","))
        ring, bright, around = QPainterPath(), QPainterPath(), QPainterPath()
        ring.addRoundedRect(self.ring, RADIUS_LG, RADIUS_LG)
        bright.addRect(QRectF(self._picture))
        around.addRect(QRectF(self.rect()))
        darker = QColor(int(red), int(green), int(blue), round(255 * strength * DARKER))
        painter.fillPath(around.subtracted(bright).subtracted(ring), darker)
        painter.setPen(QPen(QColor(palette["accent_text"]), 2))
        painter.drawPath(ring)
        paint_shadow(painter, self._card.geometry())
        painter.end()


class _Button(QPushButton):
    """A button of the card: with the keyboard Enter presses it, and any other key is
    meant for the window (Space plays the images). A click leaves the keys where they are."""

    def __init__(self, text, role):
        super().__init__(text)
        self.setObjectName(role)
        self.setFocusPolicy(Qt.TabFocus)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.click()
        else:
            event.ignore()


class StepCard(QFrame):
    """The card: which it is of how many, its title, what it says and what it asks for,
    and the buttons. ``key_left`` is emitted with the event of a key that is none of its."""

    key_left = pyqtSignal(QKeyEvent)

    def __init__(self, window):
        super().__init__(window)
        self.setObjectName("StepCard")
        self.setFixedWidth(WIDTH)
        self.setCursor(Qt.ArrowCursor)
        self.count = QLabel()
        self.count.setObjectName("Caption")
        self.title = QLabel()
        self.title.setObjectName("Heading")
        self.text, self.asked = QLabel(), QLabel()
        self.asked.setObjectName("Strong")
        self.mark = IconLabel()
        for label in (self.text, self.asked):
            label.setTextFormat(Qt.PlainText)
            label.setWordWrap(True)
        self.more = link_button("", self._follow, flush=True)
        self.more.setFocusPolicy(Qt.TabFocus)
        self._leads_to = None
        self._said = ()
        self.skip, self.back = _Button("Skip the rest", "GhostButton"), _Button("Back", "GhostButton")
        self.next = _Button("Next", "PrimaryButton")
        foot_buttons(self.next)

        head = QHBoxLayout()
        head.addWidget(self.title, 1)
        head.addWidget(self.count, 0, Qt.AlignRight)
        asked = QHBoxLayout()
        asked.setSpacing(SPACE_S)
        asked.addWidget(self.mark, 0, Qt.AlignTop)
        asked.addWidget(self.asked, 1)
        foot = QHBoxLayout()
        foot.setSpacing(SPACE_XS)
        foot.addWidget(self.skip)
        foot.addStretch()
        foot.addWidget(self.back)
        foot.addWidget(self.next)
        words = QVBoxLayout()
        words.setContentsMargins(GHOST, 0, 0, 0)  # (in line with those of the first button)
        words.setSpacing(SPACE_S)
        words.addLayout(head)
        words.addWidget(self.text)
        words.addLayout(asked)
        words.addWidget(self.more, 0, Qt.AlignLeft)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE_L - GHOST, SPACE_M, SPACE_L, SPACE_M)
        layout.setSpacing(SPACE_M)
        layout.addLayout(words)
        layout.addLayout(foot)

    def paintEvent(self, _event):
        painter = QPainter(self)
        paint_card(painter, self.rect())
        painter.end()

    def say(self, title, count, text, asked, done, more, main):
        """What is on it now; whether what it asks for is ``done``."""
        said = title, count, text, asked, done, more and more[0], main
        if said == self._said:
            return
        self._said = said
        for label, words in ((self.title, title), (self.count, count), (self.text, text), (self.asked, asked)):
            label.setText(words)
        self.mark.show_icon("circle-check" if done else "arrow-right", ink="success" if done else "accent_text")
        for part in (self.asked, self.mark):
            part.setVisible(bool(asked))
        words, self._leads_to = more or ("", None)
        self.more.setText(words)
        self.more.setVisible(more is not None)
        self.next.setText(main)
        self.setAccessibleName(" ".join(filter(None, (title, count))))
        self.setAccessibleDescription(" ".join(filter(None, (text, asked))))
        self.fit()

    def fit(self):
        """As high as what is on it."""
        layout = self.layout()
        for label in (self.title, self.text, self.asked):
            label.ensurePolished()  # (their fonts are the style sheet's)
        layout.invalidate()
        layout.activate()
        self.setFixedHeight(layout.totalHeightForWidth(WIDTH))

    def _follow(self):
        if self._leads_to is not None:
            self._leads_to()

    def keyPressEvent(self, event):
        """Of a key that none of its buttons takes."""
        if event.key() == Qt.Key_Escape:
            self.skip.click()
        else:
            self.key_left.emit(event)


def place_beside(ring, size, room, side, spare=None, at_end=False):
    """Where a card of ``size`` stands in ``room`` beside the QRect ``ring``: on that
    ``side`` of it if there is place, where the ring begins or ``at_end``, or on another;
    with none, in the corner of the room where it hides the least of it. Of two places as
    good it takes the one where it hides less of the QRect ``spare``."""
    left, top = room.left(), room.top()
    right, bottom = room.right() + 1 - size.width(), room.bottom() + 1 - size.height()

    def kept(x, y):
        return QPoint(max(left, min(x, right)), max(top, min(y, bottom)))

    if ring.isEmpty():  # (nothing to stand beside)
        return kept(room.center().x() - size.width() // 2, bottom)
    if side == "inside":
        return kept(ring.left() + SPACE_L, ring.bottom() + 1 - SPACE_L - size.height())
    under, over = ring.bottom() + 1 + EDGE, ring.top() - EDGE - size.height()
    after, before = ring.right() + 1 + EDGE, ring.left() - EDGE - size.width()
    # On each side at the beginning of the ring, or at its end
    ends = (ring.left(), ring.right() + 1 - size.width()), (ring.top(), ring.bottom() + 1 - size.height())
    places = {
        "below": [kept(x, under) for x in ends[0]],
        "above": [kept(x, over) for x in ends[0]],
        "right": [kept(after, y) for y in ends[1]],
        "left": [kept(before, y) for y in ends[1]],
    }
    ring, spare = ring.adjusted(-EDGE, -EDGE, EDGE, EDGE), spare or QRect()

    def hidden(corner):
        """How much it hides there, of the one and of the other."""
        common = [QRect(corner, size) & thing for thing in (ring, spare)]
        return [0 if part.isEmpty() else part.width() * part.height() for part in common]

    corners = [QPoint(x, y) for y in (bottom, top) for x in (left, right)]
    others = [corner for name in ("below", "left", "right", "above") for corner in places[name]]
    first = places[side][:: -1 if at_end else 1]
    return min([*first, *others, *corners], key=hidden)  # (the first of the best)


# ------------------------------------------------------------- one after the other
def _hand_at_work():
    """Whether something is being dragged: until it is let go nothing moves by itself."""
    return QApplication.mouseButtons() != Qt.NoButton


class FirstSteps(QObject):
    """The cards on ``window``, from the first to the last. ``ended`` is emitted once they
    are gone."""

    ended = pyqtSignal()

    def __init__(self, window):
        super().__init__(window)
        self._window = window
        self._steps = [kind() for kind in STEPS]
        self._begin = Begin()
        self.step = None  # the one whose card is up
        self._next_up = self._steps[0]  # the one that an image goes on with
        self._of = self._was = None  # what its state is of, and that state as the card came
        self._done, self._did = False, ""  # whether it is another, and what that changed
        self._ticked = False  # whether the card shows that
        self._made_way = False  # for a dialog
        self._new = False  # the card came just now
        self._resized = False  # the window was, since the last look
        self.card = StepCard(window)
        self._shade = _Shade(window, self.card)
        self.card.next.clicked.connect(self.go_on)
        self.card.back.clicked.connect(self.go_back)
        self.card.skip.clicked.connect(self.end)
        self.card.key_left.connect(self._to_the_picture)
        self._looks = QTimer(self, interval=LOOK_MS, timeout=self.look)
        window.installEventFilter(self)
        self._looks.start()
        self.look()

    # ------------------------------------------------------- going from card to card
    def _wanted(self, now):
        return [step for step in self._steps if step.wanted(now)]

    def go_on(self):
        """To the next card; from the last one, away."""
        now = Now(self._window)
        if self.step is self._begin:
            now.pane.open_example()  # (the image it opens goes on)
            return
        steps = self._wanted(now)
        after = [step for step in steps if self._steps.index(step) > self._steps.index(self.step)]
        if after:
            self._go_to(after[0], now)
        else:
            self.end()

    def go_back(self):
        now = Now(self._window)
        before = [step for step in self._wanted(now) if self._steps.index(step) < self._steps.index(self.step)]
        if before:
            self._go_to(before[-1], now)

    def _go_to(self, step, now):
        self.step, self._done, self._ticked, self._new = step, False, False, True
        if step is not self._begin:
            self._next_up = step
        step.bring_up(now)
        self._of, self._was = step.of(now), step.state(now)
        self.look()

    def _to_the_picture(self, event):
        """A key pressed on the card is the picture's, as if that had the keys."""
        canvas = self._window.tab_widget.currentWidget().canvas
        if canvas.isVisible():
            canvas.setFocus(Qt.OtherFocusReason)
            QApplication.sendEvent(canvas, QKeyEvent(event))

    def end(self):
        """Take it all away."""
        self._looks.stop()
        self._window.removeEventFilter(self)
        has_keys = self.card.isAncestorOf(QApplication.focusWidget() or self._window)
        for part in (self.card, self._shade):
            part.hide()
            part.deleteLater()
        if has_keys:
            pane = self._window.tab_widget.currentWidget()
            (pane.canvas if pane.canvas.isVisible() else pane).setFocus(Qt.OtherFocusReason)
        self.ended.emit()
        self.deleteLater()

    # ---------------------------------------------------------- looking at the window
    def look(self):
        """See where things are now and what has been done."""
        try:
            self._look()
        except Exception:  # (a part of the window that is being changed: the next look is soon)
            logger.debug("First steps: the window could not be looked at", exc_info=True)

    def _look(self):
        if not self._window.isVisible() or _hand_at_work():
            return
        alone = self._window.full_screen.on  # (the picture, without what most of the cards are about)
        if alone or self._in_a_dialog():
            if not self._made_way:
                self._made_way = True
                self.card.hide()
                self._shade.hide()
                if self.step is not None and not alone:
                    self.step.made_way(self._window)
            return
        now = Now(self._window)
        self._made_way = False
        if not now.has_image and self.step is not self._begin:
            if not is_busy() or self.step is None:  # (else an image is on its way)
                self._go_to(self._begin, now)
            return
        if now.has_image and self.step in (None, self._begin):
            if not is_busy():
                self._go_to(self._next_up, now)
            return
        if self._resized:
            self._resized = False
            self.step.bring_up(now)  # (it may have gone out of sight, or be folded away)
        self._see_what_is_done(now)
        self._show(now)

    def _in_a_dialog(self):
        """Whether the window waits for an answer, another of the program is in front, or
        a command is looked for."""
        front = QApplication.activeModalWidget() or QApplication.activeWindow()
        in_front = front is not None and front is not self._window and front.windowType() != Qt.Popup
        return in_front or self._window.command_palette is not None

    def _see_what_is_done(self, now):
        if is_busy():
            return  # (the picture does not show it yet)
        step = self.step
        of, state = step.of(now), step.state(now)
        if of != self._of:
            self._of, self._was, self._done = of, state, False
        elif state != self._was:
            self._did = step.did(now, self._was)
            self._was, self._done = state, True

    def _show(self, now):
        step, steps = self.step, self._wanted(now)
        ring, apart = step.place(now), step.apart
        if not ring.isEmpty():
            ring = ring.adjusted(-apart, -apart, apart, apart) & self._window.rect().adjusted(1, 1, -1, -1)
        numbered = step in steps
        done = self._ticked
        if self._new or not is_busy():  # (while the window is at it, the card goes on asking for it)
            done = self._done and not step.goes_on_now(now)
            self.card.say(
                step.titled(now),
                f"{steps.index(step) + 1} of {len(steps)}" if numbered else "",
                step.says(now), done and self._did or step.asks(now), done, step.more(now), step.main,
            )
        self.card.back.setVisible(numbered and step is not steps[0])
        self.card.skip.setVisible(step is not steps[-1])
        self._shade.setGeometry(self._window.rect())
        room = self._window.rect().adjusted(EDGE, EDGE, -EDGE, -EDGE)
        size = QSize(WIDTH, self.card.height())
        corner = place_beside(ring, size, room, step.side, step.spare(now), step.at_end)
        self._shade.show_there(ring, corner, now.place(now.pane.canvas), glide=self._new)
        for part in (self._shade, self.card):
            if part.isHidden():
                part.show()
                part.raise_()
        # The card has the keys as it comes, and again once what it asks for was done with
        # them: at a button, or at the picture (in a field or a list one may go on)
        had, just_done = self._window.focusWidget(), done and not self._ticked
        done_there = isinstance(had, QAbstractButton) or had is now.pane.canvas
        if (self._new or just_done and done_there) and keys_in_use():
            self._window.setAttribute(Qt.WA_KeyboardFocusChange)  # (so that the ring of the keys shows)
            self.card.next.setFocus(Qt.TabFocusReason)
        self._new, self._ticked = False, done

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Resize and not sip.isdeleted(self):
            self._resized = True
            QTimer.singleShot(0, self.look)  # (once what is in the window has its new place)
        return False
