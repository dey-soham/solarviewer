"""
Which plane of a cube a pane shows (processing/planes.py), and its control in
the bar under the image, which is there for cubes only.
"""

import os
import re
from contextlib import contextmanager
from types import SimpleNamespace

from PyQt5.QtCore import QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtWidgets import QHBoxLayout, QLineEdit, QSizePolicy, QStackedWidget, QToolButton, QWidget

from ..processing.contour_layers import forget_loaded
from ..processing.image_parts import write_plane
from ..processing.planes import Planes
from ..processing.temp_files import session_folder
from ..tools.converted_view import CONVERTING, FAILED
from ..ui.background import Cancelled, run_in_background
from ..ui.busy import busy
from ..ui.styles import SPACE_S, set_tone
from ..ui.widgets import vrule
from .session import pane_entry


def _ever_shorter(label):
    """What may stand for the ``label`` of a plane where there is less and
    less room: "3 / 64 · 102.30 MHz", then "Channel 3 / 64", then "3 / 64"."""
    facts = label.split(" · ")
    for count in range(len(facts), 0, -1):
        text = " · ".join(facts[:count])
        yield text
        yield text.partition(" ")[2]  # (without the word before the number)


class _PlaneText(QToolButton):
    """The plane shown, "Channel 3 / 64 · 102.30 MHz", or as much of that as
    the bar has room for (the image's title has the rest)."""

    def __init__(self):
        super().__init__()
        self.setAutoRaise(True)
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        self._texts = [""]  # the whole, then ever less of it
        self._ends = [("", "")]  # the name and the whole of it, of the first plane and the last ones
        self._named = True

    def show_plane(self, planes, plane):
        self._texts = list(_ever_shorter(planes[plane].label))
        self._ends = [(planes[at].name, planes[at].label) for at in (0, len(planes) // 2, -1)]
        self.updateGeometry()
        self._fit()

    def set_named(self, named):
        """Whether it asks for room for "Channel 3 / 64" at least, or in the
        narrowest bar only for "3 / 64"."""
        self._named = named
        self.updateGeometry()

    def _width_of(self, text):
        return self.fontMetrics().horizontalAdvance(text) + 12

    def _room_for(self, texts):
        """The room for the longest of ``texts`` whatever its digits are: the
        button beside it would move as one steps if it were less."""
        widest = max("0123456789", key=self.fontMetrics().horizontalAdvance)
        return max(self._width_of(re.sub(r"\d", widest, text)) for text in texts)

    def _fit(self):
        fitting = (text for text in self._texts if self._width_of(text) <= self.width())
        self.setText(next(fitting, self._texts[-1]))

    def sizeHint(self):
        return QSize(self._room_for(whole for _least, whole in self._ends), super().sizeHint().height())

    def minimumSizeHint(self):
        least = (name if self._named else name.partition(" ")[2] for name, _whole in self._ends)
        return QSize(self._room_for(least), super().sizeHint().height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()


class _PlaneField(QLineEdit):
    """Where the plane to go to is typed. It takes Enter and Esc itself: the
    window has uses of its own for them."""

    entered = pyqtSignal(str)
    left = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setAlignment(Qt.AlignCenter)
        self.setAccessibleName("Plane to go to")
        self.textEdited.connect(lambda _text: set_tone(self, None))

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.entered.emit(self.text())
        elif event.key() == Qt.Key_Escape:
            self.left.emit()
        else:
            super().keyPressEvent(event)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        if event.reason() != Qt.PopupFocusReason:  # (its own menu)
            self.left.emit()


class PlaneStepper(QWidget):
    """The planes of a cube, beside the file buttons: back, the plane shown,
    on. The plane pressed gives way to a field for the one to go to."""

    def __init__(self, back, on, pane):
        super().__init__()
        self._pane = pane
        self._back, self._on = back, on
        self._text, self._field = _PlaneText(), _PlaneField()
        self._text.clicked.connect(self.ask)
        self._field.entered.connect(self._go)
        self._field.left.connect(self._leave)
        self._pages = QStackedWidget()
        self._pages.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        for page in (self._text, self._field):
            self._pages.addWidget(page)
        buttons = QHBoxLayout()
        buttons.setSpacing(0)
        for widget in (back, self._pages, on):
            buttons.addWidget(widget)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE_S)
        layout.addWidget(vrule(16))
        layout.addLayout(buttons)
        # The word before the number, for the bar to put away as its buttons
        self.word = SimpleNamespace(setVisible=self._text.set_named)
        self.hide()

    def show_planes(self, planes, plane):
        """``plane`` of ``planes`` is shown; the control goes with a cube."""
        self.setVisible(len(planes) > 1)
        if len(planes) < 2:
            return
        self._text.show_plane(planes, plane)
        self._text.setToolTip(f"{planes[plane].label}\nPress to go to another: {planes.asked_for}")
        self._text.setAccessibleName(f"{planes[plane].label}: go to another")
        self._field.setToolTip(f"{planes.asked_for[0].upper()}{planes.asked_for[1:]}. Enter goes there, Esc does not")
        kind = planes.kind.lower()
        for button, way, key, there, end in (
            (self._back, "Previous", ",", plane > 0, "first"),
            (self._on, "Next", ".", plane < len(planes) - 1, "last"),
        ):
            button.setEnabled(there)
            button.setAccessibleName(f"{way} {kind}")
            button.setToolTip(f"{way} {kind} ({key})" + ("" if there else f": this is the {end}"))

    def ask(self):
        """The field, in the place of the plane shown."""
        self._field.setText(str(self._pane.plane_on_screen() + 1))
        set_tone(self._field, None)
        self._pages.setCurrentWidget(self._field)
        self._field.selectAll()
        self._field.setFocus(Qt.OtherFocusReason)

    def _go(self, text):
        pane = self._pane
        try:
            plane = pane.planes().find(text, pane.plane_on_screen())
        except ValueError as e:
            set_tone(self._field, "error")
            pane.show_status_message(str(e))
            return
        self._leave()
        pane.go_to_plane(plane)

    def _leave(self):
        """The plane shown is back in the place of the field. The keys go to
        the image, unless another widget has them by now: one just clicked."""
        if self._pages.currentWidget() is self._field:
            typing = self._field.hasFocus()
            self._pages.setCurrentWidget(self._text)
            if typing:
                self._pane.canvas.setFocus()


class PlanesMixin:
    """The plane of a cube a pane shows: ``planes()`` lists them,
    ``show_plane`` shows one.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``compared``, ``contour_layers``, ``_conversion_failed``,
    ``converted_to``, ``_copy_in``, ``current_image_data``,
    ``difference_suffix``, ``difference_words``, ``_drop_copies``,
    ``end_passing``, ``image_file``, ``imagename``, ``_marks_carried``,
    ``on_visualization_changed``, ``page``, ``passing``, ``_prefetch_neighbour_files``,
    ``range_locked``, ``range_rule``, ``show_own``, ``show_range``, ``show_range_preset``,
    ``show_status_message``, ``_shown_display``, ``shown_name``,
    ``source_path``, ``step_by_key``, ``_step_view``, ``_taken_range``,
    ``_view_kind``, ``_view_shown``
    """

    plane = 0  # the number of the one shown, from 0
    _planes = Planes()  # those of the file opened
    # The one to be read, while that is another: (its number, of how many), and
    # the range it is to be shown in, if that is kept (the boxes round it)
    _plane_asked = _plane_range = None
    # The planes of the file read, and which was: a view converted to Solar XY
    # is a file of the one plane
    _plane_read = Planes(), 0
    plane_stepper = None

    def planes(self):
        """The planes of the image shown, a sequence of
        :class:`processing.planes.Plane` with each one's name, value,
        frequency and time: a single one of an image that is no cube."""
        return self._planes

    @property
    def plane_count(self):
        return len(self._planes)

    def plane_shown(self):
        """The Plane shown."""
        return self._planes[self.plane]

    def plane_on_screen(self):
        """The number of the plane on screen: that of a picture that passes
        before the pane's own image, while steps or a movie go on."""
        return self.plane if self.passing is None else self.passing.picture.plane

    def shown_title(self):
        """What the pane shows, for the heading of a window of it:
        "sun.fits, Channel 3 / 64 minus 13:25:00.3 UTC"."""
        image = ", ".join(filter(None, [self.shown_name(), self.plane_shown().name]))
        return f"{image} {self.difference_words()}".rstrip()

    def shown_suffix(self):
        """What the name of a file of what is shown gets after the image's
        own: "_channel3" of a cube, "_running_difference"."""
        plane = f"_{self._planes.kind.lower()}{self.plane + 1}" if self.plane_count > 1 else ""
        return plane + self.difference_suffix()

    @contextmanager
    def shown_as_file(self):
        """What the pane shows for what works on a file (imfit): the image's
        own, or one of the difference or of the plane shown, gone afterwards."""
        planes, plane = self._plane_read
        if len(planes) < 2 or self.compared is not None:
            with self.image_file() as path:
                yield path
            return
        with session_folder("export") as folder:
            path = os.path.join(folder, "plane.fits")
            run_in_background(self, f"Reading {planes[plane].name}…", write_plane, self.imagename, path, plane)
            yield path

    def _plane_to_read(self):
        """The number of the plane to be read, and of how many: an image with
        another number of planes shows its first."""
        return (self.plane, self.plane_count) if self._plane_asked is None else self._plane_asked

    def _note_planes(self, planes):
        """The file opened has these ``planes``; it is converted before the
        pane reads any of them."""
        plane, of = self._plane_to_read()
        self._planes = planes
        self._plane_asked = plane if of == len(planes) else 0, len(planes)

    def _take_plane(self, imagename, read):
        """``read``, an ImageRead of ``imagename``, is what the pane shows
        from now on."""
        own = self.source_path(imagename) == imagename
        plane = read.plane if own else self._plane_to_read()[0]
        if plane != self.plane:
            self.end_passing()  # (of another image are the numbers that waited until a movie stops)
            for layer in self.contour_layers:  # (those of the image itself are of its plane)
                if layer["source"] == "same":
                    forget_loaded(layer)
        self.plane = plane
        self._plane_read = read.planes, read.plane
        if own:
            self._planes = read.planes
        if self.plane_stepper is not None:
            self.plane_stepper.show_planes(self._planes, self.plane)
        self.timeline.take_planes(read.signature if own else None)

    def show_plane(self, index, display=None):
        """Show the plane of the image with the number ``index`` (from 0), as
        the image is looked at now: its view, marks and display stay, and a
        range that was found from the pixels is found anew, unless ``display``
        (a _shown_display) is the one to keep. Returns whether it is shown:
        if it cannot be read, or the user cancels (None), the plane stays."""
        if self.current_image_data is None or not 0 <= index < self.plane_count:
            return False
        if index == self.plane and display in (None, self._shown_display()):
            return True
        # The range a linked pane hands over, or the one to be kept, is no
        # longer one found from the pixels
        rule, shown = self.range_rule, display or (self._shown_display() if self.range_locked else None)
        held = self._taken_range() or (shown and shown[1:])
        if held is not None:
            self.show_range(*held)
            self.show_range_preset(None)
        self._plane_asked, self._plane_range = (index, self.plane_count), held
        try:
            done = self._show_plane_asked()
        finally:
            self._plane_asked = self._plane_range = None
        if done:
            self.show_status_message(self.plane_shown().label)
            QTimer.singleShot(0, self._prefetch_neighbour_files)
        elif held is not None:
            self.show_range_preset(rule)
        return done

    def _show_plane_asked(self):
        """Read the plane asked for; what on_visualization_changed returns.
        In another sky frame than the file's, that is turned first: to where the
        Sun was at its own time, so that the view, and what is marked, go on to it
        as to another file."""
        view, before = self._view_kind(), self.imagename
        if self.converted_to()[0] is None:
            return self.on_visualization_changed()
        shown = self._view_shown(turned=True)
        with busy(CONVERTING[view[0]], self):
            self._step_view = shown and shown._replace(another=True)
            try:
                self.imagename = self._copy_in(view, self.source_path())
                done = self.on_visualization_changed()
            except Cancelled:
                self.show_status_message("Cancelled")
                done = None
            except Exception as e:
                self._conversion_failed(FAILED[view[0]], e, quiet=False)
                done = False
            finally:
                self._step_view = self._marks_carried = None
            if not done:
                self.imagename = before
            self._drop_copies(view)
        return done

    def go_to_plane(self, index):
        """The user goes to a plane of the image on screen: the panes that
        step with this one move as far through theirs."""
        passing = self.passing
        if self.page is not None and (self.page.player.playing or passing and passing.path != self.source_path()):
            self.page.player.hold()
        by = index - self.plane
        shown = self.show_plane(index)
        if shown and self.passing is not None:
            self.show_own()  # (it was the pane's own, behind the picture of another)
        if shown is not None and by and self.page is not None:
            self.page.sync.plane_stepped(self, by)
        return shown

    def step_plane(self, by):
        """Go ``by`` planes on (back if negative), as the keys , and . do."""
        planes, plane = self.planes(), self.plane_on_screen() + by
        if not 0 <= plane < len(planes):
            kind = planes.kind.lower()
            self.show_status_message(
                f"This is the {'last' if by > 0 else 'first'} {kind}" if len(planes) > 1
                else "This image is no cube: it has one plane"
            )
            return False
        return self.go_to_plane(plane)

    def step_plane_by_key(self, by):
        """As the keys , and . step: not on and on after a held one is let
        go (see step_by_key)."""
        return self.step_by_key("next" if by > 0 else "prev", "plane")

    def _on_prev_plane(self):
        return self.step_plane(-1)

    def _on_next_plane(self):
        return self.step_plane(1)


# ------------------------------------------------------------- in a session
def _save_plane(pane, _files):
    return {"number": pane.plane_on_screen(), "of": pane.plane_count} if pane.plane_count > 1 else None


def _restore_plane(pane, saved, _files):
    pane._plane_asked = int(saved["number"]), int(saved["of"])


def _say_other_planes(pane, saved, files):
    """The file was written anew since the session was saved, with other
    planes: which of them is the one it had cannot be told."""
    now, before = pane.plane_count, int(saved["of"])
    if now != before:
        files.notes.append(
            f"{pane.shown_name()} has {now} plane{'' if now == 1 else 's'} now, not {before}: its first is shown."
        )


pane_entry("plane", _save_plane, _restore_plane, _say_other_planes)
