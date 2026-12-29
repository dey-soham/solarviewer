"""
The card "What is measured" of Light curves and spectra: which images, at which
frequencies, from when to when, and what of them. They are those of the pane the
user works in; here a part of them is chosen, or those of the folders beside.
"""

from datetime import datetime

import numpy as np
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from ..pipeline.spectra_common import utc
from ..ui.card import Card
from ..ui.product_names import product_name
from ..ui.styles import CONTROL_HEIGHT, SPACE_S, SPACE_XS, set_tone
from ..ui.widgets import ElidedLabel, hint
from ..ui.work_window import Rows
from ..utils.typed_times import TYPE_A_TIME, typed_time
from .model import MJD_1970
from .page import DRAW_REGION, one_of, way

BESIDE = "beside"  # among the frequencies: those of the folders beside, too
WIDTH = 380


class RangeEdit(QLineEdit):
    """One end of the time range chosen; what is typed counts on Enter, and
    on leaving the field."""

    def __init__(self, last, chosen):
        super().__init__()
        self._last, self._shown = last, ""
        self._chosen = chosen  # called with the end typed, None if it is no time
        self.day = None  # of what is shown
        self.setAlignment(Qt.AlignCenter)
        self.setAccessibleName("To" if last else "From")
        self.editingFinished.connect(self._typed)
        self.textChanged.connect(lambda: set_tone(self, None))  # (what is wrong is what was typed before)

    def show_end(self, text, day):
        self._shown, self.day = text, day
        self.setText(text)
        set_tone(self, None)
        self.setFixedWidth(self.fontMetrics().horizontalAdvance("0" * len(text)) + 2 * SPACE_S + SPACE_XS)

    def _typed(self):
        if self.text() != self._shown:
            self._chosen(self._read(self.text().strip()))

    def _read(self, text):
        """The end ``text`` says, as the plots have it, or None. The image
        that is said to be of that time is in the range, whatever was rounded."""
        if self.day is None:
            return float(text) if text.isdigit() else None
        typed = typed_time(text)
        when = typed and typed.clock is not None and typed.on(self.day)
        if not when:
            return None
        when = (when - datetime(1970, 1, 1)).total_seconds()
        digits = len(self._shown.partition(".")[2])
        step = min(typed.named.total_seconds(), 10.0**-digits)
        # (rounded to that, but where it is a second to the one a clock shows: spectra_common.clock)
        rounded = (-0.501, 0.501) if step < 1 else (-0.0004, 0.9994)
        return when + MJD_1970 + rounded[self._last] * step


class _Said(ElidedLabel):
    """What a row says, in line with the fields of the others."""

    def __init__(self):
        super().__init__(mode=Qt.ElideRight)
        self.setMinimumHeight(CONTROL_HEIGHT)


class MeasuredCard(Card):
    """``open_image()`` has another opened in the pane, ``draw_region()`` one drawn on it."""

    def __init__(self, parent, model, open_image, draw_region):
        super().__init__("What is measured", parent, width=WIDTH)
        self.model = model
        rows = Rows()
        self.body.addLayout(rows)
        self.images_label, self.frequency_label, self.region_label, self.shown_label = (_Said() for _ in range(4))
        rows.add("Images", self.images_label, note=way("Open another image…", lambda: self._leave_for(open_image)))

        self.frequency_box = one_of((), "Which images are measured and shown: those of one frequency, or all")
        self.frequency_box.setAccessibleName("Frequency")
        self.frequency_box.activated.connect(lambda _index: self._frequency_chosen())
        self.beside_note, self.beside_button = hint(), QPushButton("Measure")
        self.beside_button.setAutoDefault(False)
        self.beside_button.setToolTip("Measure the images of all these frequencies. What is measured already is kept")
        self.beside_button.clicked.connect(self._take_beside)
        which, self._beside = QWidget(), QWidget()
        for widget, layout, parts in (
            (which, QVBoxLayout, (self.frequency_label, self.frequency_box)),
            (self._beside, QHBoxLayout, (self.beside_note, self.beside_button)),
        ):
            layout = layout(widget)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(SPACE_S)
            for part in parts:
                layout.addWidget(part)
        rows.add("Frequency", which, note=self._beside)

        self.from_edit = RangeEdit(False, lambda end: self._end_typed(self.from_edit, end))
        self.to_edit = RangeEdit(True, lambda end: self._end_typed(self.to_edit, end))
        self.unit_label = QLabel("UTC")
        self.whole_button = way(
            "All times", lambda: model.choose_part(None),
            "Measure and show the images of all times again (R does it, too)",
        )
        ends = self._ends = QWidget()
        row = QHBoxLayout(ends)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SPACE_S)
        for widget in (self.from_edit, QLabel("to"), self.to_edit, self.unit_label):
            row.addWidget(widget)
        row.addStretch()
        self.refused = hint()  # what was typed cannot be taken, and why
        set_tone(self.refused, "error")
        for edit in (self.from_edit, self.to_edit):
            edit.textChanged.connect(self._typed_anew)
        self.time_label = _Said()  # in their place where there is one time
        times = QWidget()
        column = QVBoxLayout(times)
        column.setContentsMargins(0, 0, 0, 0)
        for widget in (ends, self.refused, self.time_label):
            column.addWidget(widget)
        self.times_name = rows.add("Times", times, note=self.whole_button)

        rows.add("Regions", self.region_label, note=way(DRAW_REGION, lambda: self._leave_for(draw_region)))
        self.shown_label.setToolTip("What is measured is what the picture shows: change it there")
        rows.add("Stokes", self.shown_label)

    # ------------------------------------------------------- what it says
    def renew(self, page):
        """Other images may be chosen: ``page``, the one on screen, says their times."""
        model = self.model
        if model.series is None:
            self.close()
            return
        self.images_label.setFullText(f"{model.count:,} in {model.title}")
        regions = [region.name for region in model.subject.regions]
        self.region_label.setFullText(", ".join([*regions, "the whole image"]) if regions else "None yet: the whole image")
        settings = model.subject.settings
        self.shown_label.setFullText(f"{product_name(settings.stokes)}, as on the picture")
        self._show_times(page)
        self._show_frequencies(page)

    def _show_times(self, page):
        model = self.model
        low, high = model.part or model.whole
        several = bool(model.whole[0] < model.whole[1])
        self.refused.hide()
        self._ends.setVisible(several)
        self.time_label.setVisible(not several)
        self.time_label.setFullText(f"{page.time_text(low)} UTC" if model.timed else "The image does not say when it was taken")
        self.whole_button.setVisible(model.part is not None)
        self.unit_label.setVisible(model.timed)
        self.times_name.setText("Numbers" if several and not model.timed else "Times" if several else "Time")
        if not model.timed:
            for edit, end in ((self.from_edit, np.ceil(low)), (self.to_edit, np.floor(high))):
                edit.show_end(f"{end:.0f}", None)
                edit.setToolTip("The images have no times: their numbers in the folder, or drag over the plot")
            return
        days = [f"{utc(end):%Y-%m-%d}" for end in model.whole]
        for edit, end in ((self.from_edit, low), (self.to_edit, high)):
            day = utc(end).replace(hour=0, minute=0, second=0, microsecond=0)
            edit.show_end(page.time_text(end, dated=days[0] != days[1]), day)
            edit.setToolTip(f"Where the time range {'ends' if edit is self.to_edit else 'begins'}: type a time, or drag over the plot")

    def _show_frequencies(self, page):
        model, box, plane = self.model, self.frequency_box, self.model.subject.plane
        names = [(track.name, track.frequency) for track in model.tracks]
        if len(names) > 1:
            known = [name for name in names if name[1] is not None]
            names = [(f"All {len(known)} frequencies" if len(known) == len(names) else "All images", None), *known]
        if model.beside is not None and not model.with_beside:
            names.append((f"All {len(model.beside.folders)} frequencies", BESIDE))
        box.setVisible(len(names) > 1)
        self.frequency_label.setVisible(len(names) == 1)
        if page.channel_names:
            said, tip = page.said_channels(), "The channels of the cube"
        elif plane and plane.label:
            said, tip = plane.label, "The one on the picture: go to another there"
        else:
            said, tip = names[0][0], "The folders of other frequencies are found where they lie beside this one"
        self.frequency_label.setFullText(said)
        self.frequency_label.setToolTip(tip)
        if [(box.itemText(at), box.itemData(at)) for at in range(box.count())] != names:
            box.clear()
            for name, frequency in names:
                box.addItem(name, frequency)
        chosen = model.frequency if len(model.tracks) > 1 else model.tracks[0].frequency
        box.setCurrentIndex([frequency for _name, frequency in names].index(chosen))
        self._beside.hide()

    # ------------------------------------------------------- what is chosen
    def _frequency_chosen(self):
        frequency = self.frequency_box.currentData()
        beside = frequency == BESIDE
        self._beside.setVisible(beside)
        if beside:  # (that may be thousands of images: first it is said what it takes)
            self.beside_note.setText(self.model.said_beside())
            self.beside_button.setFocus()
        elif len(self.model.tracks) > 1:
            self.model.choose_frequency(frequency)

    def _take_beside(self):
        self.close()
        self.model.take_beside()

    def _typed_anew(self):
        """An end that was refused is told so until it has another text."""
        if not any(edit.property("tone") for edit in (self.from_edit, self.to_edit)):
            self.refused.hide()

    def _end_typed(self, edit, end):
        """One end of the time range was typed (None: it is no time)."""
        low, high = self.model.part or self.model.whole
        if end is not None:
            low, high = (low, end) if edit is self.to_edit else (end, high)
            if low <= high and self.model.choose_part((low, high)):
                return
        set_tone(edit, "error")
        how = TYPE_A_TIME if self.model.timed else "Type the number of an image"
        self.refused.setText(how if end is None else "None of the images is in this range")
        self.refused.show()
