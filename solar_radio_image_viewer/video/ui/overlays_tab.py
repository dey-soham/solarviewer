"""
Overlays tab: text, solar disk, beam, grids, scale bar, annotations, plot appearance and the line plot.
"""

from PyQt5.QtCore import QSize, Qt
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QGridLayout,
    QGroupBox,
    QLabel,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ...processing.contour_layers import contour_layer_name
from ...ui.styles import themed
from ...ui.widgets import discard
from ..lightcurve import (
    IMAGE_AREAS,
    LAYER_AREAS,
    MAX_CURVES,
    QUANTITIES,
    default_line_plot,
)
from .helpers import (
    controls_row,
    enable_with_reason,
    form_group,
    hint,
    tab_page,
    viewer_tab,
)


class OverlaysTabMixin:
    """Overlays tab: text, solar disk, beam, grids, scale bar, annotations, plot appearance and the line plot. Mixed into VideoCreationDialog."""

    def _create_overlay_tab(self):
        """Overlays tab: what is drawn over the image, and under it. Returns the tab's scroll area."""
        scroll, layout = tab_page()
        layout.addWidget(self._create_text_group())
        layout.addWidget(self._create_plot_elements_group())
        self._create_appearance_group(layout)
        self._create_line_plot_group(layout)
        layout.addStretch()
        return scroll

    def _create_text_group(self):
        """What is written over the image."""
        group = QGroupBox("Text over the image")
        layout = QVBoxLayout(group)
        layout.setContentsMargins(12, 4, 12, 8)
        layout.setSpacing(8)
        for name, text, tip in (
            (
                "timestamp_check",
                "Time and frequency",
                "When each image was observed, and at which frequency or by which\n"
                "instrument, as the title of an image in the main window",
            ),
            ("frame_number_check", "Frame number", "Which frame it is, of how many: Frame 1 of 100"),
            ("filename_check", "File name", "The name of the image's file"),
        ):
            check = QCheckBox(text)
            check.setToolTip(tip)
            setattr(self, name, check)
            layout.addWidget(check)
        self.timestamp_check.setChecked(True)
        return group

    def _create_plot_elements_group(self):
        """The main window's overlays, each with its style dialog there."""
        group = QGroupBox("Solar disk, beam, grids, scale bar and annotations")
        grid = QGridLayout(group)
        grid.setContentsMargins(12, 4, 12, 8)
        grid.setSpacing(8)
        rows = (
            (
                "show_solar_disk_check",
                "Solar disk",
                self._edit_solar_disk_style,
                "Circle of the Sun's apparent size at each frame's time, centred\n"
                "where the Sun is in that frame (from its FITS header)",
            ),
            (
                "show_beam_check",
                "Beam",
                self._edit_beam_style,
                "Restoring beam (BMAJ, BMIN, BPA in the header) in the lower left corner",
            ),
            (
                "show_grid_check",
                "Coordinate grid",
                self._edit_grid_style,
                "Lines of equal coordinates over the image",
            ),
            (
                "show_sun_grid_check",
                "Sun grid",
                self._edit_sun_grid_style,
                "Lines of heliographic longitude and latitude on the Sun's disk,\n"
                "for each frame's time and observer",
            ),
            (
                "show_scale_bar_check",
                "Scale bar",
                self._edit_scale_bar_style,
                "A bar of a round length, and which way north and east are",
            ),
        )
        for row, (name, text, edit, tip) in enumerate(rows):
            check = QCheckBox(text)
            check.setToolTip(tip)
            setattr(self, name, check)
            grid.addWidget(check, row, 0)
            button = QPushButton("Style…")
            button.setAccessibleName(f"{text} style")
            button.clicked.connect(edit)
            grid.addWidget(button, row, 1, Qt.AlignRight)

            what = text if text.startswith("Sun") else text.lower()

            def follow(on, button=button, what=what):
                enable_with_reason(
                    button, on, f"How the {what} is drawn, as in the main window",
                    f"The {what} is not drawn: tick it first",
                )

            check.toggled.connect(follow)
            follow(check.isChecked())
        self._grid_tip = rows[2][3]
        # The main window's shapes, text and arrows, tied to the sky
        self.annotations = None
        self.show_annotations_check = QCheckBox("Main window annotations")
        grid.addWidget(self.show_annotations_check, len(rows), 0)
        self.annotations_label = QLabel()
        self.annotations_label.setObjectName("SecondaryText")
        grid.addWidget(self.annotations_label, len(rows), 1, Qt.AlignRight)
        self._set_annotations(None)

        grid.setColumnStretch(0, 1)
        self.wcs_coords_check.toggled.connect(self._update_grid_check)
        self._update_grid_check()
        return group

    def _set_annotations(self, annotations):
        """The main window's annotations (see video.annotations), or None."""
        from ..annotations import annotation_counts, has_annotations

        self.annotations = annotations if has_annotations(annotations) else None
        enable_with_reason(
            self.show_annotations_check,
            self.annotations is not None,
            "Shapes, text and arrows drawn in the main window, at the same\n"
            "sky positions (and sizes in arcsec) in every frame, or at the same\n"
            "pixels in cut-outs that follow the Sun's rotation",
            "Draw shapes, text or arrows in the main window, then press\n"
            "Copy from main window (Plot style)",
        )
        self.show_annotations_check.setChecked(self.annotations is not None)
        self.annotations_label.setText(
            annotation_counts(self.annotations) if self.annotations else "None copied"
        )

    def _create_appearance_group(self, layout):
        """Plot appearance (main window's Plot Customization) and copying
        the look of the main window."""
        group, form = form_group("Plot style", layout)

        self.appearance_label = QLabel()
        customize = QPushButton("Customize…")
        customize.setToolTip(
            "Labels, title, fonts, colours, ticks, borders and padding"
        )
        customize.clicked.connect(self._edit_plot_settings)
        self.reset_look_btn = QPushButton("Reset")
        self.reset_look_btn.clicked.connect(lambda: self._set_plot_settings(None, "video default"))
        form.addRow(
            hint("Look"), controls_row((self.appearance_label, 1), customize, self.reset_look_btn)
        )

        copy_btn = QPushButton("Copy from main window")
        enable_with_reason(
            copy_btn,
            self._main_window is not None,
            "Take the solar disk, beam, grids and scale bar (on/off and style), the\n"
            "annotations and the plot style of the main window's current tab",
            "There is no main window to copy from",
        )
        copy_btn.clicked.connect(
            lambda: self._copy_viewer_look(self._main_window, notify=True)
        )
        form.addRow(hint(""), controls_row(copy_btn, stretch=True))

        note = QLabel(
            "Opened from the main window, this window starts with the main window's "
            "overlays and plot style. Change them here, or set "
            "them up in the main window and press Copy from main window. "
            "“auto” colours are those of the light theme."
        )
        note.setWordWrap(True)
        note.setObjectName("SecondaryText")
        form.addRow(note)
        self._set_plot_settings(None, "video default")

    def _create_line_plot_group(self, layout):
        """The line plot under the image: light curves of the image or of
        contour images, against time."""
        group, form = form_group("Line plot", layout)

        self.line_plot_check = QCheckBox("Show a line plot under the image")
        self.line_plot_check.setToolTip(
            "Curves of the image or of contour images over the frames (light\n"
            "curves), drawn up to the frame shown"
        )
        form.addRow(self.line_plot_check)

        self.line_plot_curves = [dict(c) for c in default_line_plot()["curves"]]
        curves = QWidget()
        self._curve_grid = QGridLayout(curves)
        self._curve_grid.setContentsMargins(0, 0, 0, 0)
        self._curve_grid.setHorizontalSpacing(8)
        self._curve_grid.setVerticalSpacing(8)
        form.addRow(curves)
        self.add_curve_btn = QPushButton("Add curve")
        self.add_curve_btn.clicked.connect(self._add_curve)
        add_row = controls_row(self.add_curve_btn, stretch=True)
        form.addRow(add_row)

        self.line_plot_x_combo = QComboBox()
        self.line_plot_x_combo.addItem("Observation time (UTC)", "time")
        self.line_plot_x_combo.addItem("Frame number", "frame")
        self.line_plot_x_combo.setToolTip(
            "Observation time shows gaps and changes of cadence (frame numbers\n"
            "are used if a frame has no time)"
        )
        form.addRow(hint("X axis"), self.line_plot_x_combo)
        self.line_plot_y_combo = QComboBox()
        self.line_plot_y_combo.addItem("Shared (in the images' unit)", "shared")
        self.line_plot_y_combo.addItem("Normalized (each ÷ its largest value)", "normalised")
        self.line_plot_y_combo.setToolTip(
            "Shared: all curves on one axis\n"
            "Normalized: each between 0 and 1, to compare the shapes of curves\n"
            "of different size or unit"
        )
        self.line_plot_log_check = QCheckBox("Log scale")
        self.line_plot_log_check.setToolTip("The Y axis in powers of ten (values above 0 only)")
        y_row = controls_row((self.line_plot_y_combo, 1), self.line_plot_log_check)
        form.addRow(hint("Y axis"), y_row)
        self.line_plot_height_spin = QSpinBox()
        self.line_plot_height_spin.setRange(8, 40)
        self.line_plot_height_spin.setValue(default_line_plot()["height"])
        self.line_plot_height_spin.setSuffix("% of the frame")
        self.line_plot_height_spin.setKeyboardTracking(False)
        self.line_plot_height_spin.setToolTip("How much of the frame's height the line plot takes")
        form.addRow(hint("Height"), self.line_plot_height_spin)

        self.curve_box = None
        self.curve_box_label = QLabel()
        self.choose_box_btn = QPushButton("Choose on preview")
        self.choose_box_btn.setCheckable(True)
        self.choose_box_btn.setToolTip(
            "Drag a box on the preview, which the curves of “Box” are then worked out\n"
            "from (press again, or Esc, to leave it)"
        )
        self.choose_box_btn.toggled.connect(self._ask_for_curve_box)
        self.clear_box_btn = QPushButton("Clear")
        self.clear_box_btn.clicked.connect(lambda: (self._set_curve_box(None), self.schedule_preview()))
        box_row = controls_row((self.curve_box_label, 1), self.choose_box_btn, self.clear_box_btn)
        form.addRow(hint("Box"), box_row)
        self.show_curve_box_check = QCheckBox("Show the box in the video")
        self.show_curve_box_check.setChecked(True)  # (its tooltip: _set_curve_box)
        form.addRow(hint(""), self.show_curve_box_check)

        self.line_plot_csv_check = QCheckBox("Save the values as a CSV file next to the video")
        self.line_plot_csv_check.setToolTip(
            "VIDEO_lightcurve.csv: frame, file, time and every curve's value"
        )
        form.addRow(hint(""), self.line_plot_csv_check)

        def show_settings(on):
            for controls in (
                curves, add_row, self.line_plot_x_combo, y_row, self.line_plot_height_spin,
                box_row, self.show_curve_box_check, self.line_plot_csv_check,
            ):
                form.show_row(controls, on)
            if not on:
                self.choose_box_btn.setChecked(False)

        self.line_plot_check.toggled.connect(show_settings)
        self._set_curve_box(None)
        self._show_curves()
        show_settings(False)

    def _line_plot_settings(self):
        """The line plot's settings (see lightcurve.default_line_plot)."""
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

    def _show_curves(self):
        """One row per curve: source, quantity, area and a remove button."""
        from ...remote.browser_parts import icon

        # (rows are made anew also from one of them: the keyboard stays there)
        focused = self._curve_grid.indexOf(self.focusWidget())
        place = self._curve_grid.getItemPosition(focused)[:2] if focused >= 0 else None
        while self._curve_grid.count():
            widget = self._curve_grid.takeAt(0).widget()
            if widget is not None:
                discard(widget)
        sources = [(self._name_of_image(), "image")] + [
            (contour_layer_name(layer, "Image"), layer.get("id"))
            # (the Overlays tab is made before the Contours tab)
            for layer in getattr(self, "contour_layers", [])
            if layer.get("id")
        ]
        for row, curve in enumerate(self.line_plot_curves):
            source = QComboBox()
            source.setToolTip("What the curve is of: the image, or a contour layer's image")
            for text, key in sources:
                source.addItem(text, key)
            source.setCurrentIndex(max(source.findData(curve.get("source", "image")), 0))
            curve["source"] = source.currentData()
            quantity = QComboBox()
            for key, text in QUANTITIES.items():
                quantity.addItem(text[:1].upper() + text[1:], key)
            quantity.setCurrentIndex(max(quantity.findData(curve.get("quantity", "max")), 0))
            curve["quantity"] = quantity.currentData()
            quantity.setToolTip(
                "Sum: of a Jy/beam image, the integrated flux in Jy (÷ the beam area)"
            )
            area = QComboBox()
            area.setToolTip("The pixels it is worked out from")
            areas = IMAGE_AREAS if curve["source"] == "image" else LAYER_AREAS
            for key, text in areas.items():
                area.addItem(text[:1].upper() + text[1:], key)
            area.setCurrentIndex(max(area.findData(curve.get("area")), 0))
            curve["area"] = area.currentData()
            remove = QToolButton()
            remove.setAutoRaise(True)
            remove.setCursor(Qt.PointingHandCursor)
            remove.setFixedSize(28, 28)
            remove.setIconSize(QSize(15, 15))
            remove.setToolTip("Remove this curve")
            remove.setAccessibleName("Remove this curve")
            themed(remove, lambda palette, button=remove: button.setIcon(icon("close", palette)))

            def changed(*_, row=row, source=source, quantity=quantity, area=area):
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

            source.currentIndexChanged.connect(changed)
            quantity.currentIndexChanged.connect(changed)
            area.currentIndexChanged.connect(changed)
            remove.clicked.connect(lambda *_, row=row: self._remove_curve(row))
            for column, widget in enumerate((source, quantity, area, remove)):
                self._curve_grid.addWidget(widget, row, column)
        order = [self.line_plot_check]
        order += [self._curve_grid.itemAt(i).widget() for i in range(self._curve_grid.count())]
        for before, after in zip(order, [*order[1:], self.add_curve_btn]):
            QWidget.setTabOrder(before, after)
        if place and self.line_plot_curves:
            row = min(place[0], len(self.line_plot_curves) - 1)
            widget = self._curve_grid.itemAtPosition(row, place[1]).widget()
            widget.show()  # (now, not with the next event: one hidden takes no focus)
            widget.setFocus()
        self._curve_grid.setColumnStretch(0, 2)
        self._curve_grid.setColumnStretch(1, 1)
        self._curve_grid.setColumnStretch(2, 2)
        enable_with_reason(
            self.add_curve_btn,
            len(self.line_plot_curves) < MAX_CURVES,
            f"One more curve, up to {MAX_CURVES}",
            f"{MAX_CURVES} curves are the most a line plot takes",
        )

    def _add_curve(self):
        if len(self.line_plot_curves) < MAX_CURVES:
            self.line_plot_curves.append({"source": "image", "quantity": "mean", "area": "shown"})
            self._show_curves()
            self.schedule_preview()

    def _remove_curve(self, row):
        del self.line_plot_curves[row]
        self._show_curves()
        self.schedule_preview()

    def _set_curve_box(self, box, of=""):
        """The box of the line plot (x_min, x_max, y_min, y_max) in pixels of
        the image ``of``, or None: the curves of a box are then of the region
        shown."""
        self.curve_box = tuple(int(v) for v in box) if box else None
        self._box_image = of
        if self.curve_box:
            x_min, x_max, y_min, y_max = self.curve_box
            self.curve_box_label.setText(f"x {x_min}–{x_max}, y {y_min}–{y_max} px")
        else:
            self.curve_box_label.setText("None")
            self._turn_curves("box", "shown")
        for control, tip in (
            (self.clear_box_btn, "Forget the box: its curves are of the region shown then"),
            (self.show_curve_box_check, "Outline the box on the image, if a curve is of it"),
        ):
            enable_with_reason(control, self.curve_box is not None, tip, "There is no box")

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
        """While ``choosing``, a drag on the preview is the line plot's box."""
        self.preview_panel.ask_for_drag("Drag the line plot's box on the preview" if choosing else "")
        if not choosing and self.curve_box is None:
            self._set_curve_box(None)  # (nor are there curves of one)

    def _choose_curve_box(self, box, of=""):
        """``box`` was dragged for the line plot, over the image ``of``. Where no
        curve is of a box yet, those of the image are from now on: that is what
        it is for."""
        self._set_curve_box(box, of)
        self.choose_box_btn.setChecked(False)
        if not any(curve["area"] == "box" for curve in self.line_plot_curves):
            if self._turn_curves("shown", "box"):
                self.show_status_message("The line plot's curves of the image are of this box now")
        self.schedule_preview()

    def _update_grid_check(self, *_):
        wcs = self.wcs_coords_check.isChecked()
        enable_with_reason(
            self.show_grid_check, wcs, self._grid_tip, "Needs Show coordinates on the axes (Display tab)"
        )
        if not wcs:
            self.show_grid_check.setChecked(False)

    # The main window's style dialogs apply to their parent through these
    def schedule_plot(self):
        self.schedule_preview()

    def _edit_solar_disk_style(self):
        from ...dialogs.solar_disk_style import SolarDiskStyleDialog

        SolarDiskStyleDialog(self, self.solar_disk_style).exec_()

    def _edit_beam_style(self):
        from ...dialogs.beam_settings import BeamSettingsDialog

        BeamSettingsDialog(self, self.beam_style).exec_()

    def _edit_grid_style(self):
        from ...dialogs.grid_settings import GridSettingsDialog

        GridSettingsDialog(self, self.grid_style).exec_()

    def _edit_sun_grid_style(self):
        from ...dialogs import SunGridSettingsDialog

        SunGridSettingsDialog(self, self.sun_grid_style).exec_()

    def _edit_scale_bar_style(self):
        from ...dialogs import ScaleBarSettingsDialog

        ScaleBarSettingsDialog(self, self.scale_bar_style).exec_()

    def _edit_plot_settings(self):
        from ...dialogs.plot_customization import PlotCustomizationDialog

        dialog = PlotCustomizationDialog(self, self.plot_settings)
        if dialog.exec_() == QDialog.Accepted:
            self._set_plot_settings(dialog.get_settings(), "customized")

    def _set_plot_settings(self, settings, source):
        """Plot appearance ``settings`` (None: the video's own look), and
        where they came from, for the label."""
        self.plot_settings = settings
        self._plot_settings_source = source
        self.appearance_label.setText(source[:1].upper() + source[1:])
        enable_with_reason(
            self.reset_look_btn, settings is not None, "Back to the video's own look",
            "This is the video's own look",
        )
        self.schedule_preview()

    def _copy_viewer_look(self, main_window, notify=False):
        """The overlays and the plot appearance of the main window's
        current tab."""
        tab = viewer_tab(main_window)
        if tab is None or not hasattr(tab, "plot_settings"):
            if notify:
                QMessageBox.information(
                    self, "No image", "Open an image in the main window first."
                )
            return
        self.solar_disk_style = dict(tab.solar_disk_style)
        self.beam_style = dict(tab.beam_style)
        self.grid_style = dict(tab.grid_style)
        self.sun_grid_style = dict(tab.sun_grid_style)
        self.scale_bar_style = dict(tab.scale_bar_style)
        self.show_solar_disk_check.setChecked(tab.show_solar_disk_checkbox.isChecked())
        self.show_sun_grid_check.setChecked(tab.show_sun_grid_checkbox.isChecked())
        self.show_scale_bar_check.setChecked(tab.show_scale_bar_checkbox.isChecked())
        # The main window draws the beam only for images that have one
        self.show_beam_check.setChecked(
            tab.show_beam_checkbox.isChecked() and bool(getattr(tab, "psf", None))
        )
        self.show_grid_check.setChecked(
            tab.show_grid_checkbox.isChecked() and self.wcs_coords_check.isChecked()
        )
        # (with a tight layout, as videos start; Customize turns it off)
        self._set_plot_settings(
            dict(tab.plot_style(), use_tight_layout=True), "from the main window"
        )
        from ..annotations import annotations_from_viewer

        self._set_annotations(annotations_from_viewer(tab))
        if notify:
            self.show_status_message(
                "Copied the overlays and the plot style from the main window"
            )
