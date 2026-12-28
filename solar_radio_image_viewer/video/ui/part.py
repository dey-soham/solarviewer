"""
How much of the image is seen: all of it, or a part, chosen by a box dragged on the
preview, with its zoom buttons, in pixels, or as the main window shows it.
"""

from PyQt5.QtWidgets import QAction, QButtonGroup, QCheckBox, QPushButton, QSpinBox

from ...ui.background import Cancelled
from ...ui.widgets import ElidedLabel, as_typed, quiet_button, segmented
from ..creator import reference_boxes, reference_shape
from ..titles import name_among
from .helpers import beside, enable_with_reason, may_be_narrow


class PartMixin:
    """The part of the image that is shown. Mixed into VideoCreationDialog.

    ``region_enabled`` (a name of 1.4, as settings are kept with it) says whether
    it is a part; the pixels of that are in four boxes. ``_screen_part`` is that
    of the main window: (these pixels, the image they are of), None where that
    shows all there is."""

    _screen_part = None

    def _make_shows_row(self):
        self.region_enabled = QAction("Show only a part of the image", self)
        self.region_enabled.setCheckable(True)
        self.as_on_screen_button = QPushButton("As on screen")
        self.whole_button, self.part_button = QPushButton("Whole"), QPushButton("A part")
        buttons = [self.as_on_screen_button, self.whole_button, self.part_button]
        group = QButtonGroup(self)
        for button, tip in zip(buttons, (
            "The part that the main window shows",
            "All of the image",
            "A part of it: drag a box on the picture, or type its pixels below",
        )):
            button.setCheckable(True)
            button.setAutoDefault(False)
            button.setToolTip(tip)
            group.addButton(button)
        self.whole_button.setChecked(True)
        self.shows = segmented(buttons, stretch=True)
        self.shows.setProperty("tight", "true")  # (three have no room for more than their words)
        self.shows.chosen.connect(self._choose_shown)
        self.add_row("Shows", self.shows)

    def _choose_shown(self, which):
        """The user has the part on the screen (0), all of it (1) or another part (2)."""
        if which == 0:
            bounds, of = self._screen_part
            self._set_region(bounds, of)
        elif which == 1:
            self._set_region(None)
        else:
            self._part_block.set_open(True, remember=False)  # (where one can say which)
            if self._region_image and self._region_boxes() != self._extent and not self._is_screen_part():
                self.region_enabled.setChecked(True)  # (the one there was before)
            else:
                self.set_region_preset(0.5)
        self._follow_region_choices()

    def _is_screen_part(self):
        return self._screen_part is not None and (
            self._current_region(), self._region_image
        ) == (self._screen_part[0], self._screen_part[1])

    def _make_part_block(self):
        block = self._part_block = self.add_block("Part of the image", "part")

        def pixel(value, name, tip):
            box = QSpinBox()
            box.setRange(0, 100000)
            box.setValue(value)
            box.setKeyboardTracking(False)
            box.setAccessibleName(name)
            box.setToolTip(f"{tip}, of the image in the video's coordinates (from 0)")
            box.valueChanged.connect(self._follow_region_choices)
            return may_be_narrow(box)

        for axis, first, last in (("x", "left", "right"), ("y", "bottom", "top")):
            low = pixel(0, f"First {axis}", f"The {first} pixel shown")
            high = pixel(1000, f"Last {axis}", f"The {last} pixel shown")
            setattr(self, f"{axis}_min_spinbox", low)
            setattr(self, f"{axis}_max_spinbox", high)
            block.add_row(f"{axis.upper()}, pixels", beside((low, 1), "to", (high, 1)))
        self.pixels_of_label = ElidedLabel(role="Hint")
        self._pixels_of_words = block.add_row("", self.pixels_of_label)

        shares = []
        for percent in (25, 50, 75):
            button = quiet_button(f"{percent}%", lambda _=False, p=percent: self.set_region_preset(p / 100))
            button.setToolTip(f"The middle {percent}% of the image's width and height")
            shares.append(button)
        block.add_row("The middle", beside(*shares, stretch=True))

        self.track_rotation_check = QCheckBox("Go with the Sun's rotation")
        block.body.addWidget(self.track_rotation_check)

        self._extent = self._region_boxes()  # what the boxes hold until a region is chosen
        self._boxes_are_in = self.coordinates_combo.currentData()
        self.region_enabled.toggled.connect(self._count_from_frame)
        self.region_enabled.toggled.connect(self._follow_region_choices)
        self.coordinates_combo.currentIndexChanged.connect(self._follow_region_choices)
        # (chosen by hand; with settings or a view, the region comes along)
        self.coordinates_combo.activated.connect(self._keep_boxes_on_sky)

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
        """Which part is shown is said by the row Shows; what a part uses is there
        while there is one, with a tooltip where it is off."""
        region = self._current_region()
        shown = self.whole_button
        if region:
            shown = self.as_on_screen_button if self._is_screen_part() else self.part_button
        self.as_on_screen_button.setVisible(self._screen_part is not None)
        shown.setChecked(True)
        self._part_block.setVisible(region is not None)
        if region:
            x_min, x_max, y_min, y_max = region
            self._part_block.set_aside(f"{x_max - x_min + 1:,} × {y_max - y_min + 1:,} px")
        enable_with_reason(
            self.track_rotation_check,
            self._on_solar_xy(),
            "Move the part with the Sun's differential rotation, so that a feature on\n"
            "the disk stays in view. Off, it stays at its Solar X and Y, or at its\n"
            "pixels in cut-outs that follow the rotation themselves",
            "Needs Solar X and Y: choose Solar XY under Coordinates and unit",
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
        self.show_row(self._pixels_of_words, bool(of) and (elsewhere or several))
        text = tip = ""
        if of and of != self._image_drawn() and elsewhere:
            text = f"Pixels of {name_among(of, self._preview_files)}"
            why = lost or "The part was chosen on this image; the others show the same part of the Sun"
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
