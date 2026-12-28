"""
The card over the strip in which one finds an image among those a pane goes
through, by its time, its number, its frequency or a part of its name: moving along
the list shows each. Its other side, "Which files", says which of the folder's
files those are, by a pattern for their names.
"""

import os

from PyQt5 import sip
from PyQt5.QtCore import QEvent, QPoint, Qt, QTimer
from PyQt5.QtWidgets import QHBoxLayout, QLineEdit, QPushButton, QStackedWidget

from ..core.finding import OR, find, how_chosen, is_pattern, let_through
from ..core.playback import pictures
from ..core.timeline import in_small
from ..ui.card import Card
from ..ui.icons import as_search_field
from ..ui.row_list import PICTURE, WITH_PICTURE, Row, RowList
from ..ui.styles import CONTROL_HEIGHT, SPACE_L, SPACE_S
from ..ui.widgets import ElidedLabel, empty_note, link_button

WIDTH = 420
IN_SIGHT = 7  # rows with pictures, if there are as many images; the rows without go into the same height
LEAST = 3  # ... and of fewer images there is the room for these
KEPT = 500  # small pictures: more than are in sight, for the way back
REST_MS = 250  # so long on a row, and its image itself is read
TYPED_MS = 400  # ... or after the last letter of a time or a number
MADE_MS = 40  # the pictures come one after the other: they are drawn together
NEAR = 3  # frequencies in the list, those nearest to the one typed
FILES = "Which files"
ONLY_THESE = "Step only through these"
HOW = "A part of the names, or a pattern such as *-image.fits"
TIP_FIND = "One of the images that are stepped through, by its time, its number or its name"
TIP_FILES = "Step through a part of the folder only: the files with a certain name"
ROWS_KEYS = Qt.Key_Down, Qt.Key_Up, Qt.Key_PageDown, Qt.Key_PageUp


def several(count, what):
    """``59 images``"""
    return f"{count:,} {what}{'' if count == 1 else 's'}"


class StripCard(Card):
    """A card of ``pane`` over ``of``, a button of its strip."""

    def __init__(self, title, pane, **how):
        super().__init__(title, pane, **how)
        self._pane = pane

    def _stand(self):
        """Over what opened it, their right edges in line, or, where the strip is not
        there (for a single image), at the foot of the picture."""
        if self.of.isVisible():
            self.place_over(self.of, self.height(), right=True)
            return
        picture = self.of = self._pane.canvas
        corner = picture.mapToGlobal(picture.rect().bottomRight())
        self._move_to(corner - QPoint(self.width() + SPACE_S, self.height() + SPACE_S), self.height())

    def showEvent(self, event):
        super().showEvent(event)
        self._pane.timeline.strip.track.look_away()  # (the picture of the image under the pointer would stay)

    def hideEvent(self, event):
        super().hideEvent(event)
        self._pane.canvas.setFocus()  # (its keys are the picture's again)


class FindImageCard(StripCard):
    """The card of ``pane``. ``open_over(button)`` opens it to find an image, with
    ``files`` to say which files to go through."""

    def __init__(self, pane):
        super().__init__(FILES, pane, reset=self._turn_round, width=WIDTH)
        self._which = False  # it is asked which files, not for an image
        self._names = None  # of all the images of the folder, once it is listed: to choose the files from
        self._steps = ()  # along the strip
        self._listed = ()  # what the rows are of: places along the strip, names, or which of the frequencies
        self._of_frequencies = False
        self._found = None
        self._pictures = {}  # step -> its picture in small
        self._going = None  # the image gone to, while it is only a picture

        self.search = QLineEdit()
        as_search_field(self.search)
        self.search.textChanged.connect(self._typed)
        self.search.returnPressed.connect(self._enter)
        self.search.installEventFilter(self)
        self.body.addWidget(self.search)
        self.how = self.add_note(HOW)

        self.images, self.lines, self.nothing = RowList(pictures=True), RowList(), empty_note("")
        self._pages = QStackedWidget()
        for page in (self.images, self.lines, self.nothing):
            self._pages.addWidget(page)
        for rows in (self.images, self.lines):
            rows.setFocusPolicy(Qt.NoFocus)  # (one types on; the arrow keys come from there)
            rows.moved.connect(self._go)
            rows.taken.connect(self._take)
        self.images.in_sight.connect(self._show_pictures)
        self.body.addWidget(self._pages)

        foot = QHBoxLayout()
        foot.setSpacing(SPACE_S)
        foot.addStrut(CONTROL_HEIGHT)
        self.said = ElidedLabel(role="Caption", mode=Qt.ElideRight)
        self.all_button = link_button("All files", lambda: self._step_through("*"))
        self.all_button.setToolTip("Go through all the images of the folder again")
        self.only_button = QPushButton(ONLY_THESE)
        self.only_button.clicked.connect(self._only_these)
        foot.addWidget(self.said, 1)
        foot.addWidget(self.all_button)
        foot.addWidget(self.only_button)
        self.body.addLayout(foot)

        self._rests = QTimer(self, singleShot=True, interval=REST_MS)
        self._rests.timeout.connect(self._arrive)
        self._typing = QTimer(self, singleShot=True, interval=TYPED_MS)
        self._typing.timeout.connect(self._go_to_typed)
        self._made = QTimer(self, singleShot=True, interval=MADE_MS)
        self._made.timeout.connect(self._show_pictures)
        pictures.made.connect(self._picture_made)
        pane.timeline.changed.connect(self._follow)

    # --------------------------------------------------------- coming and going
    def open_over(self, button, files=False):
        """Open over ``button``."""
        self.of = button
        self._pictures.clear()
        self._turn_to(files)

    def _turn_round(self):
        self._turn_to(not self._which)

    def _turn_to(self, files):
        """Show the side that finds an image, or that for the ``files``."""
        self._which, self._names = files, None
        kind = self._pane.timeline.kind
        find_one = f"Find {'an' if kind == 'image' else 'a'} {kind}"
        self.set_title(FILES if files else find_one)
        self.reset_button.setText(f"{find_one if files else FILES}…")
        self.reset_button.setAccessibleName(self.reset_button.text())
        self.reset_button.setToolTip(TIP_FIND if files else TIP_FILES)
        self.reset_button.setVisible(files or not self._pane.timeline.along_planes)
        self.how.setVisible(files)
        over = self.how.heightForWidth(WIDTH - 2 * SPACE_L) + SPACE_S if files else 0
        self._pages.setFixedHeight(self._rows_in_sight() * WITH_PICTURE - over)  # (both sides are as high)
        self.lines.set_still(files)

        self._typing.stop()
        pattern = self._pane.file_filter if files else ""
        self.search.textChanged.disconnect(self._typed)  # (not blocked: the "×" at its end goes by that signal, too)
        self.search.setText("" if pattern == "*" or OR in pattern else pattern)
        self.search.textChanged.connect(self._typed)
        self.search.setPlaceholderText("All files" if files else self._ways())
        self.search.setToolTip(HOW if files else "Up and Down go along the list, Enter takes the one they are at")
        self.search.setAccessibleName(self.heading.text())
        if files:
            self._pane.list_folder_names(self._take_names)
        self._list()

        self._reset_comes_last()
        self._fit()
        self._stand()
        self.show()
        self.search.setFocus(Qt.PopupFocusReason)
        self.search.selectAll()

    def _rows_in_sight(self):
        """As many as there are images, of those to find and of those to choose from."""
        pane = self._pane
        if pane.files_chosen():
            return IN_SIGHT  # (how many more there are is not known yet)
        return min(max(len(pane.timeline.steps), len(pane._file_list), LEAST), IN_SIGHT)

    def hideEvent(self, event):
        super().hideEvent(event)
        self._typing.stop()
        self._pane.page.player.expect(self._pane, [])
        self._arrive()

    # --------------------------------------------------------- what there is to find
    def _ways(self):
        """What can be typed, in words."""
        line = self._pane.timeline
        ways = ["time"] * line.strip.timed + ["number"]
        if line.several_frequencies or line.along_planes and self._pane.planes()[0].frequency:
            ways.append("frequency")
        if not line.along_planes:
            ways.append("part of a name")
        said = " or ".join(filter(None, (", ".join(ways[:-1]), ways[-1])))
        return said[0].upper() + said[1:]

    def _name(self, step):
        """What an image is searched by: the name of its file, or all that is said
        of a plane."""
        if isinstance(step, int):
            plane = self._pane.planes()[step]
            return " ".join(filter(None, (plane.value, plane.name)))
        return os.path.basename(step.rstrip("/"))

    @property
    def _live(self):
        """Whether an image is there as soon as one goes to it: those of a server
        are fetched, one at a time, once one is chosen for good."""
        return not self._which and not self._pane.timeline.on_server

    # --------------------------------------------------------------- what is listed
    def _typed(self):
        self._list()
        self._typing.stop()
        if self._live and self._found.kind in ("number", "time", "frequency") and self._found.place >= 0:
            self._typing.start()

    def _list(self):
        """List what was typed, and say what that is."""
        self._of_frequencies = False
        if self._which:
            self._found = None
            self._listed = let_through(self.search.text(), self._names or ())[1]
            self._show_rows(self.lines, lambda at: Row(self._listed[at]), -1)
        else:
            self._list_images()
        self._say()

    def _list_images(self):
        line, text = self._pane.timeline, self.search.text()
        self._steps, here = line.steps, line.place_on_screen()
        times = line.strip.track.times if line.strip.timed else None
        found = find(text, len(self._steps), times, here, map(self._name, self._steps) if text.strip() else ())
        if found.kind == "frequency":
            found = self._at_frequency(found)
        self._found = found
        if self._of_frequencies:
            self._show_rows(self.lines, self._frequency_row, 0)
        elif found.places is None:
            self._listed = range(len(self._steps))
            self._show_rows(self.images if self._live else self.lines, self._image_row, found.place)
        else:
            self._listed = found.places
            at = found.places.index(found.place) if found.place >= 0 else -1
            self._show_rows(self.images if self._live else self.lines, self._image_row, at)

    def _show_rows(self, rows, row, current):
        rows.show_rows(len(self._listed), row, current)
        self._pages.setCurrentWidget(rows if self._listed else self.nothing)

    def _at_frequency(self, found):
        """Of a cube the channel nearest to the frequency typed. Images are gone
        through at one frequency: what is listed then are the nearest of these."""
        line = self._pane.timeline
        if line.along_planes:
            hertz = [self._pane.planes()[step].frequency for step in self._steps]
            if None in hertz:
                return found
            return found._replace(place=min(range(len(hertz)), key=lambda place: abs(hertz[place] / 1e6 - found.mhz)))
        there = line.frequency_choices()[0]
        if len(there) > 1:
            self._listed = sorted(range(len(there)), key=lambda which: abs(there[which] - found.mhz))[:NEAR]
            self._of_frequencies = True
        return found

    def _frequency_row(self, at):
        line, which = self._pane.timeline, self._listed[at]
        return Row(line.frequency_names()[which], there=which == line.frequency_choices()[1])

    def _image_row(self, at):
        place, line = self._listed[at], self._pane.timeline
        step, strip = self._steps[place], line.strip
        there, number = place == line.place_on_screen(), f"{place + 1:,}"
        if isinstance(step, int):
            plane = self._pane.planes()[step]
            title, beside, name = plane.value or plane.name, "", plane.name if plane.value else ""
        else:
            title, beside, name = strip.when_text(place), line.frequency_name(), self._name(step)
            if not strip.named:  # (its name is all that is known of it)
                title, beside, name = name, "", ""
        if not self._live:
            return Row(title, name, end=number, there=there)
        if place == strip.track.base:
            beside = " · ".join(filter(None, (beside, "base")))
        return Row(title, beside, name, number, self._pictures.get(step), there=there)

    def _take_names(self, names):
        if not sip.isdeleted(self) and self._which:
            self._names = names
            self._list()

    def _follow(self):
        """Another image is on screen, or there are others along the strip."""
        if not self.isVisible() or self._which or self._going is not None:
            return
        if self._pane.timeline.steps is not self._steps:
            self._list()
            return
        rows, here = self._pages.currentWidget(), self._pane.timeline.place_on_screen()
        if rows is not self.nothing and not self._of_frequencies and here in self._listed:
            rows.go_to(self._listed.index(here))
            rows.renew()

    # ----------------------------------------------------------------- what is said
    def _say(self):
        pane, count, total = self._pane, len(self._listed), len(self._steps)
        narrowed = False
        if self._which:
            total, narrowed = len(self._names or ()), count > 0
            said = "" if self._names is None else f"{count:,} of {several(total, 'file')}"
            nothing = f"Listing {pane._folder_name()}…" if self._names is None else self._no_such("file")
        else:
            said, nothing = self._what_is_found(), self._no_such(pane.timeline.kind)
            narrowed = self._found.kind == "name" and 0 < count < total and not pane.timeline.along_planes
        self.nothing.setText("" if count else nothing)
        self.said.setFullText(said)
        self.all_button.setVisible(not self._which and not self._found.kind and self._chosen_files())
        button = self.only_button
        button.setVisible(self._which or narrowed)
        button.setEnabled(narrowed)
        button.setText("Step through all" if self._which and 0 < count == total else ONLY_THESE)
        button.setToolTip(
            "The strip, its keys and Play go through these images of the folder alone" + " (Enter)" * self._which
        )
        button.setObjectName("PrimaryButton" if self._which else "")
        button.style().unpolish(button)
        button.style().polish(button)

    def _chosen_files(self):
        return bool(self._pane.files_chosen()) and not self._pane.timeline.along_planes

    def _no_such(self, what):
        text = self.search.text().strip()
        return f"No {what} is named {text}" if is_pattern(text) else f"No {what} has “{text}” in its name"

    def _what_is_found(self):
        found, line, total = self._found, self._pane.timeline, len(self._steps)
        if self._of_frequencies:
            return "Enter goes to the image of the same time there"
        if found.kind == "number":
            return line.strip.number_text(found.place)
        if found.kind == "time":
            return "The nearest in time" if found.place >= 0 else "The times of these images are not known"
        if found.kind == "frequency":
            if found.place >= 0:
                return "The nearest in frequency"
            name = line.frequency_name()
            return f"These images are all at {name}" if name else "The frequency of these images is not known"
        if found.kind == "name":
            return f"{len(found.places):,} of {total:,}" if found.places else ""
        chosen = self._pane.files_chosen() if self._chosen_files() else ""
        said = several(total, line.kind) + (f" {how_chosen(chosen)}" if chosen else "")
        return said if self._live else f"{said} · Enter fetches one"

    # -------------------------------------------------------------- the small pictures
    def _show_pictures(self):
        """Those of the rows in sight; the ones that are not there are asked for,
        that of the current row first."""
        if self._pages.currentWidget() is not self.images or not self.isVisible():
            return
        first, last = self.images.rows_in_sight()
        at = min(max(self.images.current(), first), last)
        steps = [self._steps[self._listed[row]] for row in sorted(range(first, last + 1), key=lambda row: abs(row - at))]
        side = round(PICTURE * self.devicePixelRatioF())
        for step, picture in zip(steps, self._pane.page.player.expect(self._pane, steps)):
            if picture is not None and not picture.error:
                self._pictures.pop(step, None)
                self._pictures[step] = in_small(picture, side)
        while len(self._pictures) > KEPT:
            del self._pictures[next(iter(self._pictures))]
        self.images.renew()

    def _picture_made(self, _job):
        if self.isVisible() and not self._which:
            self._made.start()

    # ------------------------------------------------------------------ going there
    def _go(self, row):
        """The user went to a ``row``: its image is on screen as a picture, and
        once he stays there it is the image."""
        self._typing.stop()
        if self._live and not self._of_frequencies:
            self._going = self._steps[self._listed[row]]
            self._pane.page.player.scrub(self._pane, self._going)
            self._rests.start()
            self._show_pictures()

    def _go_to_typed(self):
        if self._found.place != self._pane.timeline.place_on_screen():
            self._going = self._steps[self._found.place]
            self._arrive()

    def _arrive(self):
        self._rests.stop()
        step, self._going = self._going, None
        if step is not None and not self._pane.closed:
            self._pane.page.player.let_go(self._pane, step)

    def _take(self, row):
        """The ``row`` is what was looked for: the card makes way."""
        listed, of_frequencies = self._listed[row], self._of_frequencies
        if not of_frequencies and listed != self._pane.timeline.place_on_screen():
            self._going = self._steps[listed]
        self.close()  # (and there it goes)
        if of_frequencies:
            self._pane.timeline.go_to_frequency(listed)

    def _enter(self):
        rows = self._pages.currentWidget()
        if self._which:
            if self.only_button.isEnabled():
                self._only_these()
        elif rows is not self.nothing and rows.current() >= 0:
            self._take(rows.current())

    def eventFilter(self, watched, event):
        # The arrows move in the list while one types
        if watched is self.search and event.type() == QEvent.KeyPress and event.key() in ROWS_KEYS:
            rows = self._pages.currentWidget()
            if rows is not self.nothing:
                rows.step(event.key())
            return True
        return super().eventFilter(watched, event)

    # ------------------------------------------------------------- which of the files
    def _only_these(self):
        names = self._listed if self._which else [self._name(self._steps[place]) for place in self._listed]
        pattern, _names = let_through(self.search.text(), names)
        self.close()
        self._pane.set_file_filter(pattern)

    def _step_through(self, pattern):
        self._pane.set_file_filter(pattern)
        self._list()
