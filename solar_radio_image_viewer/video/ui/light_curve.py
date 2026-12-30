"""
The light curve under the image: up to four curves of the image, or of contour
images, against time.
"""

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGridLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QToolButton,
    QWidget,
)

from ...processing.contour_layers import contour_layer_name
from ...ui.icons import set_icon
from ...ui.styles import CONTROL_HEIGHT, SPACE_S
from ...ui.widgets import discard, quiet_button
from ...utils.words import counted
from ..lightcurve import IMAGE_AREAS, LAYER_AREAS, MAX_CURVES, QUANTITIES, default_line_plot
from .helpers import beside, enable_with_reason, offer

# As the choices call them (the plot itself writes the words of 1.4)
AREAS = {"shown": "All that is shown", "box": "A box", "all": "Whole image", "contour": "Inside the contours"}


def _capital(text):
    return text[:1].upper() + text[1:]


class LightCurveMixin:
    """The light curve. Mixed into VideoCreationDialog."""

    _curves_shown = None  # what the rows of the curves were made of; None: they are to be made anew

    def _make_light_curve_block(self):
        block = self._curve_block = self.add_block("Light curve", "light_curve")
        self.line_plot_curves = [dict(c) for c in default_line_plot()["curves"]]
        self.curve_rows = []  # of each curve: what it is of, its quantity, its area, and what removes it
        curves = QWidget()
        self._curve_grid = QGridLayout(curves)
        self._curve_grid.setContentsMargins(0, 0, 0, 0)
        self._curve_grid.setHorizontalSpacing(SPACE_S)
        self._curve_grid.setVerticalSpacing(SPACE_S)
        self._curve_grid.setColumnStretch(0, 5)
        self._curve_grid.setColumnStretch(1, 8)
        block.body.addWidget(curves)
        self.add_curve_btn = quiet_button("Add a curve", self._add_curve)
        block.body.addWidget(self.add_curve_btn, 0, Qt.AlignLeft)

        self.line_plot_x_combo = QComboBox()
        offer(self.line_plot_x_combo, (
            ("Time", "time", "Observation time (UTC)"), ("Frame number", "frame"),
        ))
        self.line_plot_x_combo.setToolTip(
            "Time shows gaps and changes of cadence (frame numbers are used if a\n"
            "frame has no time)"
        )
        block.add_row("Along", self.line_plot_x_combo)
        self.line_plot_y_combo = QComboBox()
        offer(self.line_plot_y_combo, (
            ("In the images' unit", "shared", "Shared (in the images' unit)"),
            ("Each ÷ its highest", "normalised", "Normalized (each ÷ its largest value)"),
        ))
        self.line_plot_y_combo.setToolTip(
            "In the images' unit: all curves on one axis\n"
            "Each ÷ its highest: between 0 and 1, to compare the shapes of curves\n"
            "of different size or unit"
        )
        self.line_plot_y_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.line_plot_log_check = QCheckBox("Log")
        self.line_plot_log_check.setToolTip("The values in powers of ten (those above 0 only)")
        block.add_row("Values", beside((self.line_plot_y_combo, 1), self.line_plot_log_check))
        self.line_plot_height_spin = QSpinBox()
        self.line_plot_height_spin.setRange(8, 40)
        self.line_plot_height_spin.setValue(default_line_plot()["height"])
        self.line_plot_height_spin.setSuffix("% of the frame")
        self.line_plot_height_spin.setKeyboardTracking(False)
        self.line_plot_height_spin.setToolTip("How much of the frame's height the light curve takes")
        block.add_row("Height", self.line_plot_height_spin)

        self.curve_box = None
        self.curve_box_label = QLabel()
        self.curve_box_label.setObjectName("Label")
        self.choose_box_btn = QPushButton("Drag on the picture")
        self.choose_box_btn.setAutoDefault(False)
        self.choose_box_btn.setCheckable(True)
        self.choose_box_btn.setToolTip(
            "Drag a box on the preview, which the curves of “A box” are then worked out\n"
            "from (press again, or Esc, to leave it)"
        )
        self.choose_box_btn.toggled.connect(self._ask_for_curve_box)
        self.clear_box_btn = quiet_button("Clear", lambda: (self._set_curve_box(None), self.schedule_preview()))
        self.clear_box_btn.setToolTip("Its curves are of all that is shown then")
        block.add_row("Box", beside(self.choose_box_btn, self.clear_box_btn, stretch=True))
        self._box_words = block.add_row("", self.curve_box_label)
        self.show_curve_box_check = QCheckBox("Outline the box in the video")
        self.show_curve_box_check.setChecked(True)
        self.show_curve_box_check.setToolTip("Draw the box on the image, if a curve is of it")
        block.body.addWidget(self.show_curve_box_check)

        self.line_plot_csv_check = QCheckBox("Save the numbers too, as a CSV file")
        self.line_plot_csv_check.setToolTip(
            "VIDEO_lightcurve.csv, beside the video: frame, file, time and the value of every curve"
        )
        block.body.addWidget(self.line_plot_csv_check)

        self.line_plot_check.toggled.connect(self._follow_light_curve)
        self._set_curve_box(None)
        self._show_curves()
        self._follow_light_curve(False)

    def _follow_light_curve(self, on):
        """What it is of can be chosen while there is one."""
        self._curve_block.setVisible(on)
        if not on:
            self.choose_box_btn.setChecked(False)

    def _line_plot_settings(self):
        """The light curve's settings (see lightcurve.default_line_plot)."""
        return dict(
            default_line_plot(),
            enabled=self.line_plot_check.isChecked(),
            curves=[dict(c) for c in self.line_plot_curves],
            x=self.line_plot_x_combo.currentData(),
            y=self.line_plot_y_combo.currentData(),
            log=self.line_plot_log_check.isChecked(),
            box=tuple(self.curve_box) if self.curve_box else None,
            box_image=self._box_image if self.curve_box else "",
            show_box=self.show_curve_box_check.isChecked(),
            height=self.line_plot_height_spin.value(),
            csv=self.line_plot_csv_check.isChecked(),
        )

    # ---------- The curves ----------

    def _show_curves(self):
        """Each curve in a line: its quantity, its area and what removes it. While
        there are contours, what it is of is over these."""
        sources = [(self._name_of_image(), "image")] + [
            (contour_layer_name(layer, "Image"), layer.get("id"))
            for layer in self.contour_layers
            if layer.get("id")
        ]
        if self._curves_shown == (sources, self.line_plot_curves):  # (many ask, as the window opens)
            return
        # (rows are made anew also from one of them: the keyboard stays there)
        focused, place = self.focusWidget(), None
        for row, boxes in enumerate(self.curve_rows):
            if focused in boxes:
                place = row, boxes.index(focused)
            for box in boxes:
                discard(box)
        self.curve_rows = []
        for row, curve in enumerate(self.line_plot_curves):
            source, quantity, area = QComboBox(), QComboBox(), QComboBox()
            source.setToolTip("What the curve is of: the image, or that of a set of contours")
            quantity.setToolTip("Sum: of a Jy/beam image, the flux density in Jy (divided by the area of the beam)")
            area.setToolTip("The pixels it is worked out from: of contours, those inside the lowest one")
            for box, name in ((source, "Of"), (quantity, "Quantity"), (area, "Area")):
                box.setAccessibleName(f"{name}, curve {row + 1}")
                box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            for text, key in sources:
                source.addItem(text, key)
            source.setCurrentIndex(max(source.findData(curve.get("source", "image")), 0))
            curve["source"] = source.currentData()
            for key, text in QUANTITIES.items():
                quantity.addItem(_capital(text), key)
            quantity.setCurrentIndex(max(quantity.findData(curve.get("quantity", "max")), 0))
            curve["quantity"] = quantity.currentData()
            for key in IMAGE_AREAS if curve["source"] == "image" else LAYER_AREAS:
                area.addItem(AREAS[key], key)
            area.setCurrentIndex(max(area.findData(curve.get("area")), 0))
            curve["area"] = area.currentData()
            remove = QToolButton()
            remove.setObjectName("RowButton")
            remove.setFixedSize(CONTROL_HEIGHT, CONTROL_HEIGHT)
            set_icon(remove, "x")
            remove.setToolTip("Remove this curve")
            remove.setAccessibleName("Remove this curve")

            def changed(*_, row=row, source=source, quantity=quantity, area=area):
                self._curves_shown = None
                curve = self.line_plot_curves[row]
                new_source = source.currentData()
                if new_source != curve.get("source"):
                    curve.update(source=new_source, area=None)
                    self._show_curves()  # the other source's areas
                else:
                    curve.update(quantity=quantity.currentData(), area=area.currentData())
                    if curve["area"] == "box" and self.curve_box is None:
                        self.choose_box_btn.setChecked(True)  # which box?
                self.schedule_preview()

            for box in (source, quantity, area):
                box.currentIndexChanged.connect(changed)
            remove.clicked.connect(lambda *_, row=row: self._remove_curve(row))
            self._curve_grid.addWidget(source, 2 * row, 0, 1, 2)
            self._curve_grid.addWidget(quantity, 2 * row + 1, 0)
            self._curve_grid.addWidget(area, 2 * row + 1, 1)
            self._curve_grid.addWidget(remove, 2 * row + 1, 2)
            source.setVisible(len(sources) > 1)
            self.curve_rows.append((source, quantity, area, remove))
        if place and self.curve_rows:
            box = self.curve_rows[min(place[0], len(self.curve_rows) - 1)][place[1]]
            box.show()  # (now, not with the next event: one hidden takes no focus)
            box.setFocus()
        enable_with_reason(
            self.add_curve_btn,
            len(self.line_plot_curves) < MAX_CURVES,
            f"One more curve, up to {MAX_CURVES}",
            f"{MAX_CURVES} curves are the most a light curve takes",
        )
        self._curve_block.set_aside(counted(len(self.line_plot_curves), "curve"))
        self._curves_shown = sources, [dict(curve) for curve in self.line_plot_curves]

    def _add_curve(self, *_):
        if len(self.line_plot_curves) < MAX_CURVES:
            self.line_plot_curves.append({"source": "image", "quantity": "mean", "area": "shown"})
            self._show_curves()
            self.schedule_preview()

    def _remove_curve(self, row):
        del self.line_plot_curves[row]
        self._show_curves()
        self.schedule_preview()

    # ---------- The box ----------

    def _set_curve_box(self, box, of=""):
        """The box of the light curve (x_min, x_max, y_min, y_max) in pixels of
        the image ``of``, or None: the curves of a box are then of the region
        shown."""
        self.curve_box = tuple(int(v) for v in box) if box else None
        self._box_image = of
        if self.curve_box:
            x_min, x_max, y_min, y_max = self.curve_box
            self.curve_box_label.setText(f"x {x_min}–{x_max}, y {y_min}–{y_max} px")
        else:
            self._turn_curves("box", "shown")
        self.show_row(self._box_words, self.curve_box is not None)
        self.clear_box_btn.setVisible(self.curve_box is not None)
        self.show_curve_box_check.setVisible(self.curve_box is not None)

    def _turn_curves(self, area, other):
        """Make the image's curves that are of ``area`` of the ``other``;
        returns whether there were any."""
        turned = [
            curve for curve in self.line_plot_curves
            if curve.get("source") == "image" and curve.get("area") == area
        ]
        for curve in turned:
            curve["area"] = other
        if turned:
            self._show_curves()
        return bool(turned)

    def _ask_for_curve_box(self, choosing):
        """While ``choosing``, a drag on the preview is the light curve's box."""
        self.preview_panel.ask_for_drag(
            "Drag a box on the picture for the light curve" if choosing else ""
        )
        if not choosing and self.curve_box is None:
            self._set_curve_box(None)  # (nor are there curves of one)

    def _choose_curve_box(self, box, of=""):
        """``box`` was dragged for the light curve, over the image ``of``. Where no
        curve is of a box yet, those of the image are from now on: that is what
        it is for."""
        self._set_curve_box(box, of)
        self.choose_box_btn.setChecked(False)
        if not any(curve["area"] == "box" for curve in self.line_plot_curves):
            self._turn_curves("shown", "box")
        self.schedule_preview()
