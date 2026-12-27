"""
Region tab: the part of the image shown.
"""

from PyQt5.QtWidgets import (
    QCheckBox,
    QLabel,
    QPushButton,
    QSpinBox,
)

from ...ui.background import Cancelled
from ...ui.widgets import ElidedLabel, as_typed
from ..creator import reference_boxes, reference_shape
from ..titles import name_among
from .helpers import controls_row, enable_with_reason, form_group, hint, tab_page


class RegionTabMixin:
    """Region tab: the part of the image shown. Mixed into VideoCreationDialog."""

    def _create_region_tab(self):
        """Region tab: optional sub-region selection. Returns the tab's scroll area."""
        scroll, layout = tab_page()
        _, form = form_group("Region", layout)
        self._region_form = form

        self.region_enabled = QCheckBox("Show only a part of the image")
        self.region_enabled.setToolTip(
            "A zoomed video: the frames show the pixels below, enlarged\n"
            "(as after dragging a box on the preview)"
        )
        self.region_enabled.toggled.connect(self._count_from_frame)
        self.region_enabled.toggled.connect(self._follow_region_choices)
        form.addRow(self.region_enabled)

        def pixel(value):
            box = QSpinBox()
            box.setRange(0, 100000)
            box.setValue(value)
            box.setKeyboardTracking(False)
            return box

        for axis in ("x", "y"):
            low, high = pixel(0), pixel(1000)
            setattr(self, f"{axis}_min_spinbox", low)
            setattr(self, f"{axis}_max_spinbox", high)
            form.addRow(
                hint(f"{axis.upper()} range"), controls_row((low, 1), "to", (high, 1), "px")
            )
        self.pixels_of_label = ElidedLabel(role="SecondaryText")
        form.addRow(hint(""), self.pixels_of_label)

        presets = []
        for percent in (25, 50, 75):
            button = QPushButton(f"{percent}%")
            button.setToolTip(f"The middle {percent}% of the image's width and height")
            button.clicked.connect(lambda _=False, p=percent: self.set_region_preset(p / 100))
            presets.append(button)
        form.addRow(hint("Middle"), controls_row(*presets, stretch=True))

        self.track_rotation_check = QCheckBox("Follow solar rotation")
        form.addRow(self.track_rotation_check)

        drag_hint = QLabel(
            "Or drag a box on the preview; the zoom buttons above it zoom in and out, "
            "show the whole image or 1° × 1°, as in the main window."
        )
        drag_hint.setWordWrap(True)
        drag_hint.setObjectName("SecondaryText")
        layout.addWidget(drag_hint)
        layout.addStretch()

        self._extent = self._region_boxes()  # what the boxes hold until a region is chosen
        self._boxes_are_in = self.coordinates_combo.currentData()
        self.coordinates_combo.currentIndexChanged.connect(self._follow_region_choices)
        # (chosen by hand; with settings or a view, the region comes along)
        self.coordinates_combo.activated.connect(self._keep_boxes_on_sky)
        self._follow_region_choices()
        return scroll

    def _region_boxes(self):
        """What the boxes say: (x_min, x_max, y_min, y_max)."""
        return tuple(
            box.value()
            for box in (self.x_min_spinbox, self.x_max_spinbox, self.y_min_spinbox, self.y_max_spinbox)
        )

    def _set_region_boxes(self, bounds, quietly=False):
        for box, value in zip(
            (self.x_min_spinbox, self.x_max_spinbox, self.y_min_spinbox, self.y_max_spinbox), bounds
        ):
            box.blockSignals(quietly)
            box.setValue(int(value))
            box.blockSignals(False)

    def _show_extent(self, whole):
        """Until a region is chosen, the boxes say how much there is to see:
        ``whole`` (x_min, x_max, y_min, y_max), the image as a rule."""
        if not self.region_enabled.isChecked() and self._region_boxes() == self._extent:
            self._extent = tuple(whole)
            self._set_region_boxes(whole, quietly=True)

    def set_region_preset(self, share):
        """Show the middle ``share`` (0 to 1) of the image's width and height."""
        if not self._preview_files:
            self.show_status_message("There is no frame yet: choose the images on the Input tab")
            return
        # The image's size: known from the preview, or read now
        geometry, image = self._preview_geometry, self._image_drawn()
        if geometry:
            left, right, bottom, top = geometry["whole"]
        else:
            shape = self._reference_job(reference_shape)
            if shape is None:
                return
            left, right, bottom, top = 0, shape[1] - 1, 0, shape[0] - 1
        columns, rows = right - left + 1, top - bottom + 1
        wide, high = max(1, round(columns * share)), max(1, round(rows * share))
        left, bottom = left + (columns - wide) // 2, bottom + (rows - high) // 2
        self._set_region((left, left + wide - 1, bottom, bottom + high - 1), of=image)

    def _follow_region_choices(self, *_):
        """Enable what a region uses, with tooltips that say why it is off."""
        region = self.region_enabled.isChecked()
        for box, side in (
            (self.x_min_spinbox, "left"), (self.x_max_spinbox, "right"),
            (self.y_min_spinbox, "bottom"), (self.y_max_spinbox, "top"),
        ):
            enable_with_reason(
                box,
                region,
                f"The {side} pixel shown, of the image in the video's coordinates (from 0)",
                "The whole image is shown: tick Show only a part of the image to choose one",
            )
        enable_with_reason(
            self.track_rotation_check,
            region and self._on_solar_xy(),
            "Move the region with the Sun's differential rotation, so that a\n"
            "feature on the disk stays in view. Off, it stays at its Solar X and Y,\n"
            "or at its pixels in cut-outs that follow the rotation themselves",
            "Needs Solar X and Y: choose Helioprojective coordinates on the Display tab"
            if region
            else "Moves a region: show only a part of the image first",
        )
        self._say_whose_pixels()

    def _say_whose_pixels(self):
        """Under the boxes, which image their numbers are pixels of, where that
        is not the one seen and the region is at others in that: in Solar XY, and
        in RA/Dec where the images have pixels of several sizes. (Its row stays
        there from frame to frame, or those below it would jump; where the plan does
        not know these sizes, as of CASA images, from the first frame that has it.)"""
        of, lost = self._counted_from() if self.region_enabled.isChecked() else ("", "")
        moved = self._at_other_pixels()
        if moved:
            self._moved_in = self._preview_geometry["asked"][-2:]  # (the coordinates and the images)
        elsewhere = self._on_solar_xy() or moved
        several = len(self._grids) > 1 or self._moved_in == self._region_asked()[-2:]
        self._region_form.show_row(self.pixels_of_label, bool(of) and (elsewhere or several))
        text = tip = ""
        if of and of != self._image_drawn() and elsewhere:
            text = f"Pixels of {name_among(of, self._preview_files)}"
            why = lost or "The region was chosen on this image; the others show the same part of the Sun"
            tip = as_typed(f"{why}\n{of}")
        self.pixels_of_label.setFullText(text)
        self.pixels_of_label.setToolTip(tip)

    def _at_other_pixels(self):
        """Whether the frame seen has the region at other pixels than the image
        that it is counted from (one without sky coordinates has less of it). Images
        converted to RA/Dec differ by a few pixels in their size: in these it is at the
        same ones if it is as far from the middle (sky_view.marks_map)."""
        drawn = self._preview_geometry
        if not drawn or not drawn["region"] or drawn["shown"] == drawn["region"].box:
            return False
        if all(one.coordinates == "other" for one in self._facts):
            return False
        (rows, columns), (high, wide) = drawn["region_image"]["image_shape"], drawn["image_shape"]
        up, across = high - rows, wide - columns
        if abs(up) > 0.02 * rows or abs(across) > 0.02 * columns:  # (as sky_view.nearby_size has it)
            return True
        ends = zip(drawn["region"].box, drawn["shown"], (across, across, up, up))
        return any(abs(2 * (now - own) - more) > 1 for own, now, more in ends)

    def _counted_from(self):
        """(the image whose pixels the region's numbers are, ""): the one it was
        chosen on or, where that is gone, the frame that the preview counts them
        from, and what is said of it."""
        drawn = self._preview_geometry
        region = drawn["region"] if drawn and drawn["asked"] == self._region_asked() else None
        if region is None or region.frame is None:
            return self._region_image, ""
        return self._preview_files[region.frame], region.lost

    def _count_from_frame(self, on):
        """The region was turned ``on``: if none was chosen yet (the boxes say
        how much there is to see), it is in pixels of the frame's image."""
        if on and (not self._region_image or self._region_boxes() == self._extent):
            self._region_image = self._image_drawn()

    def _count_from_first(self, first):
        """A region and a box of the line plot that do not say which image they
        are in pixels of (as settings of 1.3) are of the ``first`` frame's, and
        stay that when another one comes to be the first."""
        if self.region_enabled.isChecked():
            self._region_image = self._region_image or first
        if self.curve_box:
            self._box_image = self._box_image or first

    def _keep_boxes_on_sky(self, *_):
        """Other coordinates were chosen: the region and the line plot's box,
        in pixels of their images as these were, go where they are on the sky.
        Cancelled, all is as it was, the coordinates too."""
        before, self._boxes_are_in = self._boxes_are_in, self.coordinates_combo.currentData()
        region, box = self._current_region(), self.curve_box
        if before == self._boxes_are_in or not self._preview_files or not (region or box):
            return
        self._preview_timer.stop()  # (no frame of the region where it was)

        def moved(bounds, image):
            """(where these are now, of which image): of their own, or, if that
            cannot be read, the one they are counted from then (region.py)."""
            found = bounds and files and self._reference_job(
                reference_boxes, before, [bounds], path=image or files[0], frames=True, quiet=True
            )
            if found:
                (now,), place = found
                return now, image if place is None else files[place]

        try:
            files, _ = self._video_files(self._video_options())
            region, box = moved(region, self._region_image), moved(box, self._box_image)
        except Cancelled:
            self._boxes_are_in = before
            self.coordinates_combo.setCurrentIndex(self.coordinates_combo.findData(before))
            self.show_status_message("Cancelled")
            return
        if region:
            self._set_region(*region)
        if box:
            self._set_curve_box(*box)
        self.schedule_preview()

    def _on_solar_xy(self):
        """Whether the frames' axes are Solar X and Y, converted or as the
        images are."""
        coordinates = self.coordinates_combo.currentData()
        return coordinates == "hpc" or (
            coordinates == "native" and any(one.coordinates == "hpc" for one in self._facts)
        )

    def _follows_rotation(self):
        """Whether the region moves with the Sun."""
        return (
            self.track_rotation_check.isChecked()
            and self.region_enabled.isChecked()
            and self._on_solar_xy()
        )
