"""
The status line at the foot of the window.

At its left what is under the pointer: the position in the words of the frame
shown, the value of the image there with its unit, and the pixel; on a page of
several images the value of each after its letter. They can be read for some
seconds after the pointer has left, and are those of the next image if one steps
on meanwhile. Else a line about the tool in the hand or, while images play or are
stepped through, the file on the screen; over the small pictures of all images the
one under the mouse. At its right what the program says, for some seconds, and the
server while there is one.

A pane says what is under the pointer through its ``cursor_readout`` (a
:class:`PointerReadout`), a page what each of its panes has there through its
``cursor_values`` (:class:`PaneValues`).
"""

from PyQt5.QtCore import QTimer

from ..ui import status_line
from ..ui.status_line import READ_ON_MS, Word
from .compare_sync import format_value

# The two parts of a position, by the frame it is in
PARTS = {"RA/Dec": ("RA", "Dec"), "Solar XY": ("X", "Y")}
NOTHING = "—"
ALL_IMAGES = "Double-click to show an image, drag to select several, type a time to find one, Esc to go back"
NO_IMAGES = "Esc to go back to the image"


def tool_line(pane):
    """What to do with the tool in the hand of ``pane``, in a line; "" without
    an image, and where a card over the picture says it. While other images
    pass on its screen: the name of the file there; with all images in the place
    of the picture: what one does with those."""
    if pane is None or pane.current_image_data is None:
        return ""
    if pane.overview_open():
        return NO_IMAGES if pane.overview_empty() else ALL_IMAGES
    if pane.passing is not None:
        return pane.shown_name(pane.passing.path)
    card = pane.page.tool_card
    if card is not None and card.says_the_line() or any(layer.says_the_hint() for layer in pane.series_layers):
        return ""
    return pane.tool_line()


def _signed(number):
    """With the minus of the positions beside it."""
    return f"−{number[1:]}" if number.startswith("-") else number


def _line_of(widget):
    """The status line of the window ``widget`` is in, None if it has none."""
    return getattr(widget.window(), "status_line", None)


class PointerReadout:
    """What is under the pointer in ``pane``, which the status line of its
    window says: ``show_cursor`` with the pixel, the position and the value
    there, ``set_state`` with why there is nothing to say ("no image", "off the
    image")."""

    def __init__(self, pane):
        self.pane = pane
        self.state = "no image"
        self.frame = ""
        self._said = {}

    def set_frame_name(self, name):
        """The position is in this frame ("RA/Dec", "Solar XY"), "" for none."""
        self.frame = name

    def set_state(self, state):
        self.state, self._said = state, {}
        self._tell(False)

    def show_cursor(self, pixel, world, value, state=""):
        """``state`` says which image of a composite the value is of."""
        self.state, self._said = state, {"Pixel": pixel, "World": world, "Value": value}
        self._tell(True)

    def pointer_left(self):
        """The pointer has gone to something else than the picture."""
        line = _line_of(self.pane)
        if line is not None:
            line.pointer_left(self)

    def forget(self):
        """What was under the pointer is not that of the next image too."""
        self.pane._no_cursor()

    def text(self, what):
        """The "Pixel", the "World" position or the "Value" as it was said
        last, "—" for nothing."""
        return self._said.get(what) or NOTHING

    def _tell(self, there):
        line = _line_of(self.pane)
        if line is not None:
            line.point_at(self, there)

    def refresh(self):
        """Something else is to be said of the pane: another image is on its
        screen, before its own, or no longer."""
        line = _line_of(self.pane)
        if line is not None:
            line.refresh()

    def follow_tools(self, actions):
        """The line about the tool in the hand is that of the one chosen."""
        for action in actions:
            action.toggled.connect(self._tell_the_tool)

    def _tell_the_tool(self, on):
        line = _line_of(self.pane)
        if on and line is not None:
            self.pane.call_later(0, line.refresh)  # (once the pane has it in the hand)

    def words(self, of_each=()):
        """The words of it. ``of_each``: the values of all the panes of the
        page, in the place of this one's."""
        world, value, pixel = (self._said.get(what) or "" for what in ("World", "Value", "Pixel"))
        names, parts = PARTS.get(self.frame), world.split(", " if ", " in world else " ", 1)
        if names and len(parts) == 2:
            said = [Word(*part) for part in zip(names, parts)]
        else:
            said = [Word("", world)] if world else []
        if of_each:
            said += of_each
        elif value:
            number, _, unit = value.partition(" ")
            page = self.pane.page
            whose = self.state or (page.letter(self.pane) if page.layout_size > 1 else "")
            said.append(Word(whose, _signed(number), unit))
        if pixel:
            said.append(Word("Pixel", pixel, spare=bool(of_each)))
        return said


class PaneValues:
    """What each pane of ``page`` has at the place under the pointer."""

    def __init__(self, page):
        self._page = page
        self._values = {}

    def show_values(self, values):
        """``values``: pane -> value, None where it does not have the place."""
        self._values = values
        if self._page.layout_size > 1:
            self.refresh()

    def refresh(self):
        """The status line says what is to be said now."""
        line = _line_of(self._page)
        if line is not None:
            line.refresh()

    def clear(self):
        self._values = {}

    def words(self):
        """"A", its value, "B"...: none on a page of one image. The unit once,
        at the end, where they have all the same."""
        page = self._page
        there = [pane for pane in page.panes if pane in self._values] if page.layout_size > 1 else []
        units = {pane.value_unit() for pane in there if self._values[pane] is not None}
        words = [Word(page.letter(pane), _signed(format_value(self._values[pane]))) for pane in there]
        if words and len(units) == 1:
            words[-1] = words[-1]._replace(unit=units.pop())
        return words


class StatusLine(status_line.StatusLine):
    """That of the main window. ``pane`` gives the pane that is worked on."""

    def __init__(self, pane, parent=None):
        super().__init__(parent)
        self._pane = pane
        self._page = None  # that of the tab in front
        self._readout = None  # that of the pane the pointer is over
        self._left = QTimer(self, singleShot=True, interval=READ_ON_MS)  # it runs once the pointer has left that
        self._left.timeout.connect(self._time_is_up)
        self.setProperty("bare", False)

    def point_at(self, readout, there):
        """The pointer is ``there``, over the image that ``readout`` is of, or
        no longer. (With the pointer gone there is another image at its place.)"""
        if there:
            gone, before = readout.pane.mouse_position() is None, self._readout
            if gone and before not in (None, readout):
                return  # (it is over the image of another pane now)
            self._readout = readout
            if self._left.isActive():
                (self._left.start if gone else self._left.stop)()
            if before not in (None, readout):
                before.forget()
        elif readout is self._readout:
            self._readout = None
            self._left.stop()
        self.refresh()

    def _time_is_up(self):
        readout, pane = self._readout, self._pane()
        if readout is not None and pane is not None and readout.pane in pane.page.panes:
            readout.forget()
        else:
            self._readout = None
            self.refresh()

    def pointer_left(self, readout):
        if readout is self._readout:
            self._left.start()
            self.refresh()

    def tab_changed(self, _index):
        """Another tab may be in front: what was said is of the one before."""
        pane = self._pane()
        page = None if pane is None else pane.page
        if page is not self._page:
            self._page = page
            self.clearMessage()
        self.refresh()

    def _show_edge(self, shown):
        """The line over it is between it and what stands round an image."""
        bare = not shown
        if self.property("bare") != bare:
            self.setProperty("bare", bare)
            self.style().unpolish(self)
            self.style().polish(self)

    def refresh(self):
        """What is there now: another image, or another tool."""
        readout, pane = self._readout, self._pane()
        self._show_edge(pane is not None and pane.page.framed())
        if readout is not None and (pane is None or readout.pane not in pane.page.panes):
            readout = self._readout = None  # (it is in a tab behind, or closed)
        looked_at = "" if pane is None else next(filter(None, (other.looked_at() for other in pane.page.panes)), "")
        if looked_at:
            self.pointed.show_line(looked_at, of_it=True)
        elif readout is None or self._left.isActive() and readout.pane.page.player.playing:
            self.pointed.show_line(tool_line(pane))
        else:
            self.pointed.show_words(readout.words(readout.pane.page.cursor_values.words()), left=self._left.isActive())
