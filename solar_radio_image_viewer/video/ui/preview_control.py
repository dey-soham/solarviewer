"""
The preview: rendering requests, playing, and choosing the region on it.
"""

import time

from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QLineEdit,
    QSpinBox,
    QWidget,
)

from ...ui.widgets import DecimalSpinBox, NumberEdit, as_typed
from ..titles import file_name
from .preview import frame_point_to_region, zoom_region

NOTICE_S = 10  # a message still stands after the frame it changed is drawn, if not older


class PreviewMixin:
    """The preview: rendering requests, playing, and choosing the region on it. Mixed into VideoCreationDialog."""

    def show_status_message(self, text):
        """Say ``text`` under the preview, now and once the frame it may have
        changed is drawn. (The main window's style dialogs call this, too.)"""
        self._notice = text, time.monotonic()
        self.preview_panel.status_label.setText(text)

    def schedule_preview(self, *_, delay=250):
        """Re-render the preview shortly (settings often change in bursts)."""
        self._plan_outdated = True
        self._preview_timer.start(delay)

    def _request_preview(self):
        """Have the frames planned (on the planner's thread), unless only the
        frame shown changed; the plan then gets the frame rendered."""
        if self._plan_outdated:
            self._plan_outdated = False
            self._plan = None
            self._boxes_are_in = self.coordinates_combo.currentData()
            self._plan_request += 1
            spec = self._plan_spec(self._video_options())
            if spec.remote is not None and self._found_in != (spec.remote, spec.folder, spec.pattern):
                self.files_found_label.start(f"Reading the folder on {spec.remote.label}…")
            self._planner.request(self._plan_request, spec)
        elif self._plan is not None:
            self._preview_plan(self._plan)

    def _on_plan_status(self, request_id, text, done, total):
        if request_id != self._plan_request:
            return
        if not self.frames_table.rowCount():  # (the images are chosen, but not listed yet)
            self.frames_summary_label.setText(text)
        if self._scanning:
            self.files_found_label.start(text)
        else:
            self.preview_panel.show_working(text, done, total)

    def _on_planned(self, request_id, result):
        if request_id != self._plan_request or self._plan_outdated:
            return  # another plan is on its way
        self._plan = result
        self._on_scanned(result)
        self._offer_for_images(result)
        self._preview_plan(result)

    def _offer_for_images(self, plan):
        """Offer what the images of ``plan`` can be shown as, and grey what
        none of them can."""
        self._facts, self._grids = plan.facts, plan.grids
        self._offer_products(plan.facts)
        self._offer_conversions(plan.facts)
        self._offer_for_instrument(plan.instrument, any(one.background for one in plan.facts))
        self._follow_region_choices()

    def _offer_video(self, problem=""):
        """Enable Create video, or say in its tooltip why it can't be made."""
        if not self._making_video():
            self.create_btn.setEnabled(not problem)
            self.create_btn.setToolTip(problem or "Make the video (Ctrl+Enter)")

    def _preview_plan(self, plan):
        """Show what ``plan`` says, and render the frame of the slider."""
        if plan.files:
            self._count_from_first(plan.files[0])
        options = self._video_options()
        files, problem = self._use_plan(plan, options)
        panel = self.preview_panel
        self._offer_video(problem[1] if problem else "")
        if problem:
            self._preview_request += 1  # (a frame still on its way is no answer)
            self._preview_files = []
            self._preview_geometry = self._last_preview_frame = None
            self._update_estimate()
            panel.slider.setEnabled(False)
            panel.show_remote(False)
            panel.set_playable("There are no frames to play")
            panel.set_zoomable(False)
            panel.frame_label.setText("")
            panel.show_idle("")
            panel.show_message(problem[1])
            panel.show_problems([])
            return

        place = self._place_in(files)
        if files != self._preview_files:
            self._preview_files = files
            # Other frames: fetch only the sample until asked for all again
            self._end_render_all()
        panel.slider.blockSignals(True)
        panel.slider.setRange(0, len(files) - 1)
        panel.slider.setValue(place)
        panel.slider.blockSignals(False)
        panel.slider.setEnabled(len(files) > 1)

        index = panel.slider.value()
        # The frame shown is the reference for presets and region selection
        self.reference_image = files[index]
        panel.frame_label.setText(f"{index + 1:,} / {len(files):,}")
        panel.frame_label.setToolTip(as_typed(files[index]))

        if panel.image_label.pixmap() is None:
            panel.show_message("")  # (that there was nothing to show: there is now, and it is on its way)
        self._requested = {"image": files[index], "asked": self._region_asked()}
        self._preview_request += 1
        self._preview_renderer.request(self._preview_request, files, index, options)

    def _place_in(self, files):
        """Which frame of the new ``files`` to show: that of the image shown,
        or of the next one after it that is still there; else the first."""
        old, at = self._preview_files, self.preview_panel.slider.value()
        if at < len(files) and files[at] == self.reference_image:
            return at  # (a single image is in every frame)
        places = {path: place for place, path in reversed(list(enumerate(files)))}
        near = (self.reference_image, *old[at:], *reversed(old[:at]))
        return next((places[path] for path in near if path in places), 0)

    def _on_preview_status(self, request_id, text, done, total):
        if request_id == self._preview_request:
            self.preview_panel.show_working(text, done, total)

    def _on_preview_rendered(self, request_id, frame, problems, geometry):
        if request_id != self._preview_request:
            return  # a newer frame is on its way
        self._preview_shown = request_id
        self._preview_geometry = {**geometry, **self._requested} if geometry else None
        self._say_whose_pixels()
        panel = self.preview_panel
        self._update_remote_preview()
        panel.set_zoomable(bool(geometry), bool(geometry and geometry.get("pixel_scale_deg")))
        if frame is None:
            # No image can be shown as chosen (its reason), or an error (said
            # in the status line)
            self._last_preview_frame = None
            self._update_estimate()
            reason = problems[0] if problems else ""
            self._offer_video(reason)
            panel.show_problems([])
            panel.show_idle("" if reason else None)
            panel.show_message(reason or "This frame could not be drawn")
            return
        panel.show_problems(problems)
        panel.show_frame(frame)
        self._last_preview_frame = frame
        self._update_estimate()
        if geometry:
            self._show_extent(geometry["whole"])
            self._show_range_of_frame(geometry["range"])
        height, width = frame.shape[:2]
        text = f"{file_name(self.reference_image)} · frame size {width:,} × {height:,} px"
        notice, since = self._notice
        self._notice = "", 0
        panel.show_idle(notice if notice and time.monotonic() - since < NOTICE_S else text)

    def _update_remote_preview(self):
        """For images on a server: how many frames the preview has, and Play
        only once all are fetched."""
        panel = self.preview_panel
        renderer = self._preview_renderer
        few = "" if len(self._preview_files) > 1 else "There is only one frame"
        if self.remote is None:
            panel.show_remote(False)
            panel.set_playable(few)
            return
        panel.show_remote(
            True, renderer.all_fetched, renderer.fetched_frames, len(self._preview_files)
        )
        panel.render_all_button.setEnabled(not renderer.render_all)
        panel.set_playable(
            few or ("" if renderer.all_fetched else "Render all frames first, to play the preview")
        )

    def _render_all_frames(self):
        """Fetch every frame's images, then preview (and play) all of them."""
        self._preview_renderer.render_all = True
        self.preview_panel.render_all_button.setEnabled(False)
        self.preview_panel.stop_fetch_button.show()
        self.schedule_preview(delay=0)

    def _stop_render_all(self):
        """Back to the sample frames; the request this makes stops the fetch."""
        self._end_render_all()
        self.preview_panel.show_idle("Cancelled")
        self.schedule_preview(delay=0)

    def _end_render_all(self):
        self._preview_renderer.render_all = False
        panel = self.preview_panel
        panel.render_all_button.setEnabled(True)
        panel.stop_fetch_button.hide()

    # ---------- Region from the preview (drag, zoom buttons) ----------

    def _current_region(self):
        """The region as (x_min, x_max, y_min, y_max), or None (whole image)."""
        if not self.region_enabled.isChecked():
            return None
        x_min, x_max, y_min, y_max = self._region_boxes()
        return *sorted((x_min, x_max)), *sorted((y_min, y_max))

    def _image_drawn(self):
        """The image of the frame in the preview: while the slider has gone on
        and the next is on its way, still the one that is seen."""
        return self._preview_geometry["image"] if self._preview_geometry else self.reference_image or ""

    def _region_asked(self):
        """All that says which part of the images is shown."""
        return (
            self._current_region(), self._region_image, self._follows_rotation(),
            self.coordinates_combo.currentData(), self._preview_files,
        )

    def _set_region(self, bounds, of=""):
        """Show ``bounds`` (x_min, x_max, y_min, y_max), in pixels of the image
        ``of``, or the whole image for None."""
        if bounds is None:
            self.region_enabled.setChecked(False)
            self.show_status_message("Whole image")
            return
        self._set_region_boxes(bounds)
        self.region_enabled.setChecked(True)
        self._region_image = of
        self._say_whose_pixels()
        self.schedule_preview()  # (the same numbers can be of another image)
        x_min, x_max, y_min, y_max = bounds
        self.show_status_message(
            f"Region {x_max - x_min + 1:,} × {y_max - y_min + 1:,} px "
            f"(x {x_min}–{x_max}, y {y_min}–{y_max})"
        )

    def _shown_geometry(self):
        """Geometry of the frame in the preview, or None (and a note)."""
        if not self._preview_geometry:
            self.show_status_message("Wait for the preview to choose a region")
        return self._preview_geometry

    def _on_region_dragged(self, left, top, right, bottom):
        """A box dragged on the preview: show only that part of the image
        (or, while Choose on preview is on, make it the line plot's box)."""
        geometry = self._shown_geometry()
        if not geometry:
            return
        x0, y0 = frame_point_to_region(geometry, left, bottom)
        x1, y1 = frame_point_to_region(geometry, right, top)
        left, right, bottom, top = geometry["whole"]
        if self.choose_box_btn.isChecked():  # (measured in the image itself)
            left, right, bottom, top = 0, geometry["image_shape"][1] - 1, 0, geometry["image_shape"][0] - 1
        x_min, x_max = (max(left, min(int(round(v)), right)) for v in sorted((x0, x1)))
        y_min, y_max = (max(bottom, min(int(round(v)), top)) for v in sorted((y0, y1)))
        if x_max - x_min < 1 or y_max - y_min < 1:
            self.show_status_message("Drag over the image to choose a part of it")
        elif self.choose_box_btn.isChecked():
            self._choose_curve_box((x_min, x_max, y_min, y_max), geometry["image"])
        else:
            self._set_region((x_min, x_max, y_min, y_max), geometry["image"])

    def _region_to_zoom(self, geometry):
        """(the region or None, the image it is in pixels of, what there is of
        that: see creator._extent), the image being the one drawn, with this
        ``geometry``, if that has no region yet."""
        region, (of, _) = self._current_region(), self._counted_from()
        if region is None or of == geometry["image"]:
            return region, geometry["image"], geometry
        return region, of, geometry["region_image"] or geometry

    def _zoom(self, factor):
        geometry = self._shown_geometry()
        if geometry:
            region, of, image = self._region_to_zoom(geometry)
            self._set_region(zoom_region(region, image["whole"], factor=factor), of)

    def _zoom_one_degree(self):
        geometry = self._shown_geometry()
        if not geometry:
            return
        region, of, image = self._region_to_zoom(geometry)
        scale = image["pixel_scale_deg"]
        if not scale:
            self.show_status_message("1° × 1° needs images with sky coordinates")
            return
        size = (1.0 / scale[0], 1.0 / scale[1])
        self._set_region(zoom_region(region, image["whole"], size=size), of)

    # ---------- Going through the frames ----------

    def _on_preview_slider(self, place):
        if place < len(self._preview_files):
            self.reference_image = self._preview_files[place]
        self._preview_timer.start(0)  # the same frames: no need to plan them

    def _toggle_play(self, playing):
        self.preview_panel.set_playable()  # (its tooltip)
        if playing:
            self._play_timer.start(max(40, int(1000 / self.fps_spinbox.value())))
        else:
            self._play_timer.stop()
            self._update_estimate()

    def _play_step(self):
        panel = self.preview_panel
        if not self._preview_files or self._preview_shown != self._preview_request:
            return  # wait for the frame being rendered
        panel.slider.setValue((panel.slider.value() + 1) % len(self._preview_files))

    def _watch_settings(self):
        """Re-render the preview when any setting that changes the frames does."""
        for widget in self.tab_widget.findChildren(QWidget):
            if self._output_tab.isAncestorOf(widget):
                continue  # file, frame rate, quality: same frames
            if isinstance(widget, QComboBox):
                widget.currentIndexChanged.connect(self.schedule_preview)
            elif isinstance(widget, QCheckBox):
                widget.toggled.connect(self.schedule_preview)
            elif isinstance(widget, (QSpinBox, DecimalSpinBox, NumberEdit)):
                widget.valueChanged.connect(self.schedule_preview)
            elif isinstance(widget, QLineEdit) and not isinstance(
                widget.parent(), (QSpinBox, DecimalSpinBox, QComboBox)
            ):
                widget.textChanged.connect(self.schedule_preview)
