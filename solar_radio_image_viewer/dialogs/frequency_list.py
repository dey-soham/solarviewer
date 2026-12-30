"""
The frequencies there are images at, or the channels of a cube (core/spectrum.py),
in a list that goes to them, with a bar for what the strip's curve shows of each at
the moment on screen: on the page Time, and in a card over the strip. The highest is
at the top, so that the arrow that goes up in frequency goes up in the list.
"""

import math

import numpy as np
from PyQt5 import sip
from PyQt5.QtCore import QEvent, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QFontMetricsF
from PyQt5.QtWidgets import QLineEdit, QSizePolicy

from ..core.spectrum import heights
from ..ui.icons import as_search_field
from ..ui.row_list import ONE_LINE, Row, RowList
from ..ui.styles import FONT_BODY, FONT_CAPTION, SPACE_M, SPACE_S, set_tone, text_font
from ..ui.widgets import FIELDS_AT, ElidedLabel
from ..utils.words import counted
from .find_image import ROWS_KEYS, StripCard
from .form import readable_number

WIDTH = 340
IN_SIGHT = 10  # rows of the card
SEARCHED = 12  # of so many or more one is found by typing, too
REST_MS = 250  # so long on a row by the keys, and it is gone to
SAMPLED = 100  # values whose width in the list is measured


def in_a_column(values):
    """The ``values`` in words, "" where none is known: to four digits and with as
    many decimals as the greatest has, for they stand one under the other."""
    known = np.abs(values[np.isfinite(values)])
    most = known.max() if len(known) else 0.0
    if not most:
        return ["" if np.isnan(value) else "0" for value in values]
    powers, decimals = not 1e-3 <= most < 1e7, max(0, 3 - math.floor(math.log10(most)))

    def words(value):
        if not np.isfinite(value):
            return ""
        if powers or 0 < abs(value) < 10 * 10**-decimals:  # (of a far smaller one nothing would be left)
            return readable_number(value, digits=4 if powers else 2, powers=powers)
        return f"{float(f'{value:.4g}'):,.{decimals}f}"

    return [words(value).replace("-", "−") for value in values]


class SpectrumList(RowList):
    """``spectrum`` as a list, at most ``most`` rows of it in sight. A press on a row
    goes there, and so do the arrow keys; or neither does, on a ``card``, which has
    what else there is to say of each: its number, or how many images it has."""

    told = pyqtSignal()  # the values are others, and what they are

    def __init__(self, spectrum, most, card=False):
        super().__init__()
        self._spectrum, self._most, self._card = spectrum, most, card
        self._names, self._beside, self._ends, self._bars = [], [], [], []
        self._here = -1  # the one on screen
        self._going = False
        self.when, self.unit, self.in_powers = "", "", False  # what the values are of
        self.setAccessibleName(spectrum.kind)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)  # (its section took what room was left on the page)
        self._rests = QTimer(self, singleShot=True, interval=REST_MS)
        self._rests.timeout.connect(self._go_to_chosen)
        if not card:
            self.moved.connect(lambda _row: self._rests.start())
            self.pressed.connect(lambda _index: self._go_to_chosen())
        spectrum.changed.connect(self._renew)

    # ------------------------------------------------------------ rows and names
    def _row_of(self, which):
        """The highest is the first."""
        return len(self._names) - 1 - which if which >= 0 else -1

    def chosen(self):
        """Which of the names the current row is, -1 for none."""
        return self._row_of(self.current())

    def choose(self, which):
        """Make it the current row."""
        self.go_to(self._row_of(which))

    def _row(self, row):
        which = self._row_of(row)
        return Row(
            self._names[which], self._beside[which], end=self._ends[which], bar=self._bars[which], there=which == self._here
        )

    # --------------------------------------------------------------- what it shows
    def showEvent(self, event):
        self._spectrum.watch(self, True)
        self._renew()
        super().showEvent(event)

    def hideEvent(self, event):
        super().hideEvent(event)
        self._rests.stop()
        self._spectrum.watch(self, False)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place_bars()

    def _renew(self):
        if not self.isVisible():
            return
        spectrum, before = self._spectrum, self._names
        self._names, self._here = spectrum.names(), spectrum.current()
        values, self.unit, self.when = spectrum.values()
        bars, self.in_powers = heights(values, spectrum.scaling)
        self._bars = [None if np.isnan(bar) else float(bar) for bar in bars]
        missing = spectrum.missing()
        self._ends = ["no image" if which in missing else end for which, end in enumerate(in_a_column(values))]
        self._beside = spectrum.beside() if self._card else [""] * len(self._names)
        self._place_bars()
        if self._names != before:
            self.setFixedHeight(min(len(self._names), self._most) * ONE_LINE)
            self.show_rows(len(self._names), self._row, self._row_of(self._here))
        elif not (self._card or self._going or self._rests.isActive()) and self.chosen() != self._here:
            self.choose(self._here)
        self.renew()
        self.told.emit()

    def _place_bars(self):
        """Between the longest name and the longest number."""
        if not self._names:
            return
        body, small = QFontMetricsF(text_font(FONT_BODY, "medium")), QFontMetricsF(text_font(FONT_CAPTION))
        some = set(np.linspace(0, len(self._names) - 1, SAMPLED).round().astype(int).tolist())
        name, beside, end = (
            max(metrics.horizontalAdvance(words[which]) for which in some)
            for metrics, words in ((body, self._names), (small, self._beside), (small, self._ends))
        )
        first = SPACE_S + name + SPACE_M + (beside + SPACE_S if beside else 0)
        last = self.viewport().width() - SPACE_S - (end + SPACE_S if end else 0)
        self.set_bars(max(FIELDS_AT, round(first)), max(round(first), round(last)))

    # ----------------------------------------------------------------- going there
    def _go_to_chosen(self):
        self._go(self.chosen())

    def _go(self, which):
        self._rests.stop()
        if which < 0 or which == self._spectrum.current():
            return
        self._going = True  # (it takes a moment, and more may be told of the values meanwhile)
        try:
            self._spectrum.go_to(which)
        finally:
            self._going = False
        if not sip.isdeleted(self):  # (the window may be closed by now)
            self._renew()


class FrequencyCard(StripCard):
    """The card over the strip with the ``spectrum`` of ``pane``: like a menu, a
    press or Enter goes to one, and it closes. Of many one is found by typing."""

    def __init__(self, pane, spectrum):
        super().__init__(spectrum.kind, pane, width=WIDTH)
        self._spectrum = spectrum
        self.search = QLineEdit()
        as_search_field(self.search)
        self.search.textChanged.connect(self._typed)
        self.search.returnPressed.connect(self._enter)
        self.search.installEventFilter(self)
        self.body.addWidget(self.search)

        self.rows = SpectrumList(spectrum, IN_SIGHT, card=True)
        self.rows.setFocusPolicy(Qt.NoFocus)  # (one types on; the arrow keys come from there)
        self.rows.pressed.connect(lambda _index: self._take())
        self.rows.told.connect(self._say)
        self.body.addWidget(self.rows)
        self.said, self.counted = ElidedLabel(role="Caption", mode=Qt.ElideRight), ElidedLabel(role="Caption", mode=Qt.ElideRight)
        for label in (self.said, self.counted):
            self.body.addWidget(label)

    def open_over(self, button):
        """Open over ``button``."""
        self.of, count = button, len(self._spectrum.names())
        self.set_title(self._spectrum.kind)
        self.search.setVisible(count >= SEARCHED)
        self.search.clear()
        self.search.setPlaceholderText(self._spectrum.asked_for())
        self.search.setAccessibleName(f"Find a {self._spectrum.kind.lower()}")
        self.rows.setFixedHeight(min(count, IN_SIGHT) * ONE_LINE)
        self._say()
        self._fit()
        self._stand()
        self.show()
        (self.search if count >= SEARCHED else self).setFocus(Qt.PopupFocusReason)

    def _say(self, wrong=""):
        """What the values are, and how many images there are: or what is ``wrong``."""
        rows, counts = self.rows, set(self._spectrum.counts)
        set_tone(self.search, "error" if wrong else None)
        self.said.setFullText(wrong or self._spectrum.words(rows.when, rows.unit, rows.in_powers))
        self.counted.setFullText(f"{counted(counts.pop(), 'image')} at each" if len(counts) == 1 else "")
        self.counted.setVisible(bool(self.counted.fullText()))

    def _typed(self, text):
        self._say()
        if text.strip():
            try:
                self.rows.choose(self._spectrum.find(text))
            except ValueError:  # (it is said once Enter is pressed: more is to come)
                pass

    def _enter(self):
        text = self.search.text()
        try:
            if text.strip():
                self.rows.choose(self._spectrum.find(text))
        except ValueError as e:
            self._say(str(e))
            return
        self._take()

    def _take(self):
        which = self.rows.chosen()
        self.close()
        if which >= 0 and which != self._spectrum.current():
            self._spectrum.go_to(which)

    def keyPressEvent(self, event):
        if event.key() in ROWS_KEYS:
            self.rows.step(event.key())
        elif event.key() in (Qt.Key_Return, Qt.Key_Enter) and not self.search.isVisible():  # (that takes its own)
            self._take()
        else:
            super().keyPressEvent(event)

    def eventFilter(self, watched, event):
        # The arrows move in the list while one types
        if watched is self.search and event.type() == QEvent.KeyPress and event.key() in ROWS_KEYS:
            self.rows.step(event.key())
            return True
        return super().eventFilter(watched, event)
