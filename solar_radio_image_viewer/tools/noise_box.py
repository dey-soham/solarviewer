"""
The section Noise of the page Measure: how strong the noise of the image is, and
the box it is measured in, which is dragged on the picture, typed, or taken from
a region.
"""

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QPushButton

from ..dialogs.form import box_spins, readable_number
from ..processing.image_data import default_rms_box
from ..processing.regions import statistics
from ..processing.rms import MIN_BOX_PIXELS
from ..ui.controls import Section
from ..ui.messages import toast
from ..ui.styles import SPACE_S, SPACE_XS, set_tone
from ..ui.value_rows import ValueRows
from ..ui.widgets import link_button
from ..utils.words import counted
from .image_stats import IN_THE_BOX, names_of, tips_of
from .roi_stats import HANDLE_GRAB_PX, nearest_handle, resized

# Where the noise is measured when the box has too little for it: the bands along
# the edges of processing.rms.noise_box, in words
BANDS = {"bottom band": "at the foot", "top band": "along the top", "left band": "along the left edge",
         "right band": "along the right edge"}
WHAT_FOLLOWS = (
    "Drag the box to a part without a source, or make it larger. The dynamic range, contours in σ and the threshold "
    "of ratios and angles follow. The next image opens with the usual box."
)
WHAT_TO_DO = "Drag the box, or its corners. Esc when it is where you want it"


class _InNumbers(Section):
    """The box in numbers: ``make`` puts them into it when it is opened first,
    which it is in few of the panes."""

    def __init__(self, make):
        self._make = make
        super().__init__("The box in numbers", fold="noise_box")
        self.heading.setProperty("small", "true")
        self.heading.setToolTip("Where the box is, in pixels of the image, and what else is found in it")

    def _show_body(self, opened, remember=True):
        if opened and self._make is not None:
            make, self._make = self._make, None
            make(self.body)
        super()._show_body(opened, remember)


class NoiseBox(Section):
    """What the noise of the image of ``pane`` is and where it is measured. Its
    values and fields begin ``values_at`` pixels from the left."""

    fields = region_link = table = None  # (until the box is wanted in numbers)

    def __init__(self, pane, values_at):
        super().__init__("Noise")
        self._pane, self._values_at = pane, values_at
        self.moving = False  # whether the box is on the picture, to be dragged
        self._held = None  # (what the mouse has of it, where it took it, the box then) while it is dragged
        self.said = QLabel()
        self.said.setWordWrap(True)
        self.body.addWidget(self.said)
        self.advice = QLabel(WHAT_FOLLOWS)
        self.advice.setObjectName("Hint")
        self.advice.setWordWrap(True)
        self.advice.hide()
        self.body.addWidget(self.advice)
        row = QHBoxLayout()
        row.setSpacing(SPACE_S)
        self.move_button = QPushButton("Move the box…")
        self.move_button.setAutoDefault(False)
        self.move_button.setToolTip("The box is then on the picture: drag it, or its corners, to where there is no source")
        self.move_button.clicked.connect(lambda: self.stop_moving() if self.moving else self.start_moving())
        row.addWidget(self.move_button)
        self.usual_link = link_button("Back to the usual place", self.take_usual)
        self.usual_link.setToolTip("The box an image opens with: a band along its foot")
        row.addWidget(self.usual_link)
        row.addStretch()
        self.body.addLayout(row)

        self.numbers = _InNumbers(self._make_numbers)
        self.body.addWidget(self.numbers)
        self.hide()

    def _make_numbers(self, body):
        """The edges of the box, to be typed, and what else is found in it."""
        self.fields = box_spins(self._typed)
        for name, (low, high) in (("X", self.fields[:2]), ("Y", self.fields[2:])):
            line, label, between = QHBoxLayout(), QLabel(name), QLabel("to")
            line.setSpacing(SPACE_XS)
            for one in (label, between):
                one.setObjectName("Label")
            label.setFixedWidth(self._values_at - SPACE_XS)
            line.addWidget(label)
            line.addWidget(low, 1)
            line.addWidget(between)
            line.addWidget(high, 1)
            body.addLayout(line)
        self.region_link = link_button("", self.take_region, flush=True)
        self.region_link.setAccessibleName("Measure the noise in the region")
        self.region_link.setToolTip("The noise is then measured in the box round the pixels of this region")
        body.addWidget(self.region_link, 0, Qt.AlignLeft)
        self.table = ValueRows(names_of(IN_THE_BOX), tips_of(IN_THE_BOX), values_at=self._values_at)
        body.addWidget(self.table)
        if self._pane.current_image_data is not None:
            self._fill_numbers()

    def _fill_numbers(self):
        """(The numbers of the image are known: tools/image_stats.py.)"""
        if self.fields is None:
            return
        box, shape = self._pane.current_rms_box, self._pane.current_image_data.shape
        for index, field in enumerate(self.fields):
            field.blockSignals(True)
            field.setRange(index % 2, shape[index // 2] - 1 + index % 2)
            field.setValue(box[index])
            field.blockSignals(False)
        self._pane.say_numbers(self.table)
        self.show_region()

    # -------------------------------------------------------- what it says
    def show_found(self, box, noise, note=""):
        """The ``noise`` of the image is that in ``box``: the one set, or with
        the ``note`` of noise_box another, or None."""
        pane = self._pane
        shape = pane.current_image_data.shape
        usual = list(pane.current_rms_box) == default_rms_box(shape)
        set_tone(self.said, None)
        if box is None:
            self.said.setText("The image has no values near its edges, so its noise is not known.")
        else:
            where = next((words for band, words in BANDS.items() if note.endswith(band)), "")
            place = (
                f"{where} of the image: the box has too few pixels with a value" if where
                else "in the box you have placed" if not usual
                else "in the box at the foot of the turned image, which holds another part of the sky"
                if pane.is_turned() else "in the box at the foot of the image"
            )
            self.said.setText(f"{readable_number(noise, 6)} {pane.value_unit()}".rstrip() + f", measured {place}")
        self.usual_link.setVisible(not usual)
        self._fill_numbers()
        if self.moving and self._held is None:
            self._draw(pane.current_rms_box)

    def show_region(self):
        """Whether there is a region to take the box from, now."""
        if self.region_link is None:
            return
        region = self._pane.selected_region
        there = region is not None and self._pane.current_roi is not None
        self.region_link.setVisible(there)
        if there:
            self.region_link.setText(f"Measure it in {region.name}")

    # ----------------------------------------------------- moved on the picture
    @property
    def hint(self):
        """What to do with the box, while it is on the picture."""
        return WHAT_TO_DO if self.moving else ""

    def start_moving(self):
        """The box is on the picture, with handles."""
        self._pane.close_overview()  # (All images would lie over the box)
        self._pane.end_tool()  # (with another tool the mouse does something else)
        self.moving = True
        self.move_button.setText("Done")
        self.advice.show()
        self._pane._go_to_block(self)  # (the button goes down with the advice)
        self._draw(self._pane.current_rms_box)
        panel = self._pane.profile_panel
        if panel is not None:
            panel.make_way(panel.noise_on_picture())
        self._pane.cursor_readout.refresh()  # (which says the hint)

    def stop_moving(self):
        if not self.moving:
            return
        self.moving, self._held = False, None
        self.move_button.setText("Move the box…")
        self.advice.hide()
        self._draw(None)
        self._pane.cursor_readout.refresh()

    def hideEvent(self, event):
        super().hideEvent(event)
        if not event.spontaneous():
            self.stop_moving()  # (nothing would say what the box on the picture is)

    def _draw(self, box):
        layer = self._pane._region_layer
        layer.rms_box = box and list(box)
        layer.refresh()

    @staticmethod
    def corners(box):
        """The box round the pixels of ``box``, as the corners of a region."""
        x1, x2, y1, y2 = box
        return x1 - 0.5, y1 - 0.5, x2 - 0.5, y2 - 0.5

    def grab_at(self, mouse, x, y):
        """What of the box the mouse would take at the point ``mouse`` of the
        canvas, (``x``, ``y``) of the image: a handle's number, "move", or None."""
        if not self.moving:
            return None
        x1, y1, x2, y2 = corners = self.corners(self._pane.current_rms_box)
        handle = nearest_handle(self._pane._region_layer.shown_handles(corners), mouse, HANDLE_GRAB_PX)
        if handle is not None:
            return handle
        return "move" if x is not None and x1 <= x <= x2 and y1 <= y <= y2 else None

    def drag(self, grab, start, now):
        """The mouse has the box by ``grab`` since ``start`` and is at ``now``
        (pixels of the image)."""
        pane = self._pane
        box, shape = list(pane.current_rms_box), pane.current_image_data.shape
        if grab == "move":
            for axis in (0, 1):
                low, high = box[2 * axis : 2 * axis + 2]
                by = min(max(round(now[axis] - start[axis]), -low), shape[axis] - high)  # (it stays on the image)
                box[2 * axis : 2 * axis + 2] = low + by, high + by
        else:
            x1, y1, x2, y2 = resized(self.corners(box), grab, *now)
            for axis, ends in enumerate(((x1, x2), (y1, y2))):
                low, high = sorted(min(max(round(end + 0.5), 0), shape[axis]) for end in ends)
                box[2 * axis : 2 * axis + 2] = low, high
        self._held = box
        self._draw(box)
        self._say_in(box)

    def _say_in(self, box):
        """What would be found in ``box``. Whether it can be the noise box."""
        x1, x2, y1, y2 = box
        found, measured = statistics(self._pane.current_image_data[x1:x2, y1:y2])
        usable = measured >= MIN_BOX_PIXELS
        unit = self._pane.value_unit()
        self.said.setText(
            f"{readable_number(found['RMS'], 6)} {unit}".rstrip() + f" in {measured:,} pixels" if usable
            else f"{counted(measured, 'pixel')} with a value: at least {MIN_BOX_PIXELS} are needed"
        )
        set_tone(self.said, None if usable else "error")
        return usable

    def let_go(self):
        """The box is where it was dragged to."""
        box, self._held = self._held, None
        if box is not None:
            self._take(box)

    def put_back(self):
        """What is dragged goes back to where it was. Whether something was."""
        if self._held is None:
            return False
        self._held = None
        self._pane.show_image_stats()
        return True

    # ------------------------------------------------------------- and taken
    def _take(self, box):
        """The noise is measured in ``box`` from now on, if that has enough for it."""
        pane = self._pane
        if not self._say_in(box):
            toast(pane, "The noise is not measured there", self.said.text(), tone="warning")
        elif list(box) != list(pane.current_rms_box):
            pane.set_rms_box(box)
            return
        pane.show_image_stats()  # (where the box is, and what is in it)

    def _typed(self):
        """One edge of the box was typed: it goes there, and where it would pass
        the other one the box keeps its size."""
        before, box = self._pane.current_rms_box, [field.value() for field in self.fields]
        for low, high in ((0, 1), (2, 3)):
            size = before[high] - before[low]
            if box[low] >= box[high] and box[low] != before[low]:
                box[high] = min(box[low] + size, self.fields[high].maximum())
            elif box[low] >= box[high]:
                box[low] = max(box[high] - size, 0)
        self._take(box)

    def take_usual(self):
        self._take(default_rms_box(self._pane.current_image_data.shape))

    def take_region(self):
        self._take(list(self._pane.current_roi))
