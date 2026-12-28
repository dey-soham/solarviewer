"""
The Combine card: the one door to every way of looking at more than one image.

At its head it asks how: in one picture, side by side, or one minus the other.
Under it are the rows of what can be made now of the image on screen
(ui/combine_rows.py, processing/composite_choices.py and combine_choices.py);
what cannot be made is not there, and one grey line says why. The first row has
the keys, so that Enter makes it; the arrows go up and down the rows, and left
and right from one way to the next.
"""

from PyQt5 import sip
from PyQt5.QtCore import QEvent, Qt, pyqtSignal
from PyQt5.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from ..processing.combine_choices import BESIDE, COMPOSITE, LESS, PARTS
from .card import Popover
from .combine_rows import ChoiceRow
from .controls import SplitButton
from .styles import SPACE_M, SPACE_S, SPACE_XS
from .tab_order import ReadingOrder
from .widgets import link_button, rule, segmented

WIDTH = 504
WORDS = {COMPOSITE: "Composite", BESIDE: "Side by side", LESS: "Difference"}
WHAT = {
    COMPOSITE: "Several images in one picture, one on top of the other",
    BESIDE: "Each image in a picture of its own, all moved and zoomed together",
    LESS: "What has changed: the image minus another one, or divided by it",
}


class _Rows(QFrame):
    """The rows of one part of the card, and under them why there are not more."""

    def __init__(self, card):
        super().__init__(card)
        self.rows, self.card = [], card
        self.filled = False  # with what is known now
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        self._list = QVBoxLayout()
        self._list.setSpacing(2)
        layout.addLayout(self._list)
        foot = QHBoxLayout()
        foot.setContentsMargins(SPACE_S, SPACE_XS, SPACE_S, 0)
        foot.setSpacing(SPACE_S)
        self.why = QLabel()
        self.why.setObjectName("Hint")
        self.why.setWordWrap(True)
        foot.addWidget(self.why, 1)
        self.folder_button = link_button("Other folder…", lambda: card.leave_for(card.elsewhere), flush=True)
        self.folder_button.setToolTip("Look for the images of the other frequencies in a folder you choose")
        foot.addWidget(self.folder_button, 0, Qt.AlignTop)
        layout.addLayout(foot)

    def show_offer(self, offer, there):
        """The rows of an ``offer`` (combine_choices.Offer); ticked those whose kind is
        ``there``, on screen now."""
        if [row.kind for row in self.rows] != [choice.kind for choice in offer.rows]:
            old = {row.kind: row for row in self.rows}
            for row in self.rows:
                self._list.removeWidget(row)
            self.rows = []
            for choice in offer.rows:  # (one that is there already keeps the keys)
                row = old.pop(choice.kind, None)
                if row is None:
                    row = ChoiceRow(self)
                    row.asked.connect(self.card.asked)
                self.rows.append(row)
                self._list.addWidget(row)
            for row in old.values():
                row.hide()
                row.deleteLater()
        for row, choice in zip(self.rows, offer.rows):
            row.show_choice(choice, choice.kind in there)
        self.why.setText(offer.why)
        self.why.setToolTip(offer.whole)
        self.why.setVisible(bool(offer.why))
        self.folder_button.setVisible(offer.elsewhere)

    def step_part(self, step):
        self.card.step_part(step)

    def can_have_keys(self):
        """What of it the keys can be on, those that are on screen already last."""
        rows = [row for row in self.rows if row.focusPolicy() != Qt.NoFocus]
        rows.sort(key=lambda row: row.there)
        return rows + ([] if self.folder_button.isHidden() else [self.folder_button])


class CombineCard(ReadingOrder, Popover):
    """The card. ``show_offers`` fills it, again when more is known of the images
    there are."""

    chosen = pyqtSignal(object)  # the composite_choices.Choice of a row, with what is picked in it
    elsewhere = pyqtSignal()  # the images are to be looked for in another folder
    files_wanted = pyqtSignal(str)  # images are to be chosen by hand, for this part
    measured = pyqtSignal()  # (passed on: more is known of the curve in the strip)
    closed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAccessibleName("Combine images")
        self.setFixedWidth(WIDTH)
        self._wanted = None  # the kind of row that Enter was pressed on before it was known
        self._button = None  # it stands under
        self._offers, self._there = {}, ()  # as show_offers has them
        self.part = COMPOSITE
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE_S, SPACE_M, SPACE_S, SPACE_S)
        layout.setSpacing(0)
        head = QHBoxLayout()
        head.setContentsMargins(SPACE_S, 0, SPACE_S, 0)
        heading = QLabel("Combine")
        heading.setObjectName("Heading")
        self.subject = QLabel()
        self.subject.setObjectName("Caption")
        head.addWidget(heading)
        head.addStretch()
        head.addWidget(self.subject)
        layout.addLayout(head)
        layout.addSpacing(SPACE_S)
        ways = QHBoxLayout()
        ways.setContentsMargins(SPACE_S, 0, SPACE_S, 0)
        self.ways = segmented([WORDS[part] for part in PARTS], stretch=True)
        self.ways.setAccessibleName("How")
        for button, part in zip(self.ways.findChildren(QPushButton), PARTS):
            button.setToolTip(WHAT[part])
        self.ways.chosen.connect(lambda number: self.show_part(PARTS[number]))
        ways.addWidget(self.ways)
        layout.addLayout(ways)
        layout.addSpacing(SPACE_XS)
        self.what = QLabel()
        self.what.setObjectName("Hint")
        self.what.setContentsMargins(SPACE_S, 0, SPACE_S, 0)
        layout.addWidget(self.what)
        layout.addSpacing(SPACE_S)
        self.parts = {part: _Rows(self) for part in PARTS}
        for rows in self.parts.values():
            layout.addWidget(rows)
        self._foot = QFrame()
        foot = QVBoxLayout(self._foot)
        foot.setContentsMargins(0, SPACE_S, 0, 0)
        foot.setSpacing(SPACE_XS)
        foot.addWidget(rule())
        link = QHBoxLayout()
        link.setContentsMargins(SPACE_S, 0, SPACE_S, 0)
        self.files_button = link_button("Choose images…", self._choose_images, flush=True)
        link.addWidget(self.files_button)
        link.addStretch()
        foot.addLayout(link)
        layout.addWidget(self._foot)
        self._show_part()

    # ------------------------------------------------------------ what is in it
    @property
    def rows(self):
        """The rows of the part that is shown."""
        return self.parts[self.part].rows

    @property
    def folder_button(self):
        """What looks for the images in another folder."""
        return self.parts[self.part].folder_button

    def show_offers(self, subject, offers, there=()):
        """The rows of each part of ``offers`` (combine_choices.Offer), of the image
        called ``subject``; ticked those of the kinds that are ``there``, on screen
        now."""
        room = WIDTH - 140  # (beside the heading)
        self.subject.setText(self.subject.fontMetrics().elidedText(subject, Qt.ElideMiddle, room))
        self._offers, self._there = offers, there
        focused = self.focusWidget()
        for rows in self.parts.values():
            rows.filled = False
        self._fill()
        self._show_files_button()
        if not self.isVisible():
            return
        self._place()
        wanted = next((row for row in self.rows if row.kind == self._wanted and not row.choice.looking), None)
        if wanted is not None:
            self._wanted = None
            if wanted.choice.possible:
                self.asked(wanted.choice)
                return
        if focused is None or focused not in self.findChildren(type(focused)) or not focused.isVisibleTo(self):
            self._focus_first()

    def _fill(self):
        """The rows of the part that is shown; those of the others come with them."""
        rows = self.parts[self.part]
        if self.part in self._offers and not rows.filled:
            rows.filled = True
            rows.show_offer(self._offers[self.part], self._there)

    def _show_files_button(self):
        note = self._offers[self.part].no_files if self.part in self._offers else ""
        self.files_button.setEnabled(not note)
        self.files_button.setToolTip(note or {
            COMPOSITE: "Several files with this image, put together by what their headers say",
            BESIDE: "Several files beside this image",
        }.get(self.part, ""))
        self._foot.setVisible(self.part != LESS)  # (where a row asks for one)

    # ------------------------------------------------------------ its parts
    def show_part(self, part):
        """The rows of another way to combine."""
        self.part = part
        self._show_part()
        if self.isVisible():
            self._place()
            self._focus_first()

    def step_part(self, step):
        """The way ``step`` further on, if there is one."""
        number = PARTS.index(self.part) + step
        if 0 <= number < len(PARTS):
            self.ways.choose(number)

    def _show_part(self):
        if self.ways.index() != PARTS.index(self.part):
            self.ways.choose(PARTS.index(self.part))  # (which comes back here)
            return
        self.what.setText(WHAT[self.part])
        self._fill()
        for part, rows in self.parts.items():
            rows.setVisible(part == self.part)
        self._show_files_button()

    # ------------------------------------------------------------ what is done
    def asked(self, choice):
        """Enter or a click on the row of ``choice``: it is made, once what it is made
        of has been found."""
        if choice.looking:
            self._wanted = choice.kind
        else:
            self.close()
            self.chosen.emit(choice)

    def _choose_images(self):
        self.close()
        self.files_wanted.emit(self.part)

    def leave_for(self, wanted):
        """Something is ``wanted`` that opens a dialog: the card makes way for it."""
        self.close()
        wanted.emit()

    def closeEvent(self, event):
        super().closeEvent(event)
        self.closed.emit()

    # ------------------------------------------------------------ where it stands
    def open_at(self, widget, kind=""):
        """Under the header's button (a controls.SplitButton), their right edges in line,
        or under another ``widget``, the left ones; over it where there is no room.
        ``kind``: the row that is asked for has the keys."""
        self._button, self._wanted = widget, None
        self._place()
        self.show()
        self._focus_first()
        asked = next((row for row in self.rows if row.kind == kind and row.focusPolicy() != Qt.NoFocus), None)
        if asked is not None:
            asked.take_keys()
        self._mark(True)  # (a button that had the keys has come up as they left it)

    def event(self, event):
        done = super().event(event)
        if event.type() == QEvent.LayoutRequest and self.isVisible():  # (a sentence takes two lines now, or one)
            self._place()
        return done

    def _place(self):
        """As high as its rows need, at its button."""
        layout = self.layout()
        layout.activate()
        self.setFixedHeight(layout.heightForWidth(WIDTH) if layout.hasHeightForWidth() else layout.sizeHint().height())
        if self._button is None or sip.isdeleted(self._button):
            return
        if isinstance(self._button, SplitButton):
            self.place_over(self._button, self.height(), right=True)
        else:
            self.place_at(self._button, "below")

    def _halves(self):
        """The buttons that have opened it."""
        if not isinstance(self._button, SplitButton) or sip.isdeleted(self._button):
            return ()
        return self._button.button, self._button.arrow

    def _mark(self, open_):
        for half in self._halves():
            half.setDown(open_)

    def _goes_on_to(self, under):
        return under not in self._halves() and super()._goes_on_to(under)

    def _focus_first(self):
        """The keys go to the first row, one that is not on screen yet; with none to
        where its images may be."""
        there = self.parts[self.part].can_have_keys()
        first = (there or [self.files_button if self._foot.isVisibleTo(self) and self.files_button.isEnabled() else self.ways])[0]
        first.setFocus(Qt.TabFocusReason)
