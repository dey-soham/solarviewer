"""
The preview: rendering requests, playing, and choosing the part of the image on it.
"""

from datetime import datetime

from PyQt5.QtWidgets import QComboBox, QLineEdit

from ...ui.indicator import pill_text
from ...ui.messages import fault, toast
from ...ui.widgets import as_typed
from ...processing.image_meta import plane_frequency
from ...processing.plot_style import RADIO_SUN, SUN_RADII
from ..creator import NOT_SHOWN
from ..overlays import solar_disk_pixels
from ..titles import has_tenths, of_one_day, time_text
from .colours import GLOBAL, PER_FRAME
from .helpers import FOLDER_UNREAD, IMAGES_UNREAD
from .preview import AT_ONCE, frame_point_to_region, zoom_region


class PreviewMixin:
    """The preview: rendering requests, playing, and choosing the part of the image on it. Mixed into VideoCreationDialog."""

    def show_status_message(self, text):
        """Say ``text`` over the preview for a while. (The cards of the main window's
        overlays call this, too.)"""
        toast(self, text, tone="info")

    def schedule_preview(self, *_, delay=250):
        """Re-render the preview shortly (settings often change in bursts)."""
        self._plan_outdated, self._said_done = True, False
        self._preview_timer.start(delay)

    def _request_preview(self):
        """Have the frames planned (on the planner's thread), unless only the
        frame shown changed; the plan then gets the frame rendered. (While a video is
        made the preview shows that: this is asked for again after it.)"""
        if self._making_video():
            return
        if self._plan_outdated:
            self._plan_outdated = False
            self._plan = None
            self._boxes_are_in = self.coordinates_combo.currentData()
            self._plan_request += 1
            spec = self._plan_spec(self._video_options())
            if self._found_in != (spec.remote, spec.folder, spec.pattern):
                where = f" on {spec.remote.label}" if spec.remote is not None else ""
                self.files_found_label.start(f"Reading the folder{where}…")
                self._say_folder(spec, where)
            self._planner.request(self._plan_request, spec)
            if self._preview_geometry is None and not self._why_no_video:
                self._draw_at_once(self._video_options())
        elif self._plan is not None:
            self._preview_plan(self._plan)

    def _draw_at_once(self, options):
        """The window has just opened: while the frames are being looked for, the image
        of the main window is seen as its frame will be, if that is of no others."""
        of_others = options.get("composite") or options["line_plot"]["enabled"] or options["difference"] != "none"
        of_others = of_others or any(layer["source"] == "series" for layer in options["contour_layers"])
        if of_others or not self.reference_image or self.remote is not None:
            return
        if options["range_mode"] == GLOBAL:
            options["range_mode"] = PER_FRAME
        self._preview_renderer.request(AT_ONCE, [self.reference_image], 0, options)

    def _on_plan_status(self, request_id, text, done, total):
        if request_id != self._plan_request:
            return
        words = pill_text(text, done, total)
        if not self.frames_table.rowCount():  # (the images are chosen, but not listed yet)
            self.frames_summary_label.setText(words)
        if self.files_found_label.running:
            self.files_found_label.start(words)
        self.preview_panel.show_working(text, done, total)

    def _on_planned(self, request_id, result):
        if request_id != self._plan_request or self._plan_outdated:
            return  # another plan is on its way
        self._plan = result
        self._on_scanned(result)
        self._say_subject(result)
        self._offer_for_images(result)
        self._show_whether_empty(result)
        self._suggest_output()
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
        """Save video can be pressed, or the foot says what is missing for it."""
        self._why_no_video = problem
        self._say_will()

    def _preview_plan(self, plan):
        """Show what ``plan`` says, and render the frame of the slider."""
        if plan.files:
            self._count_from_first(plan.files[0])
        options = self._video_options()
        files, problem = self._use_plan(plan, options)
        panel = self.preview_panel
        if problem:
            self._preview_request += 1  # (a frame still on its way is no answer)
            self._preview_files, self._frame_times = [], []
            self._preview_geometry = self._last_preview_frame = None
            self._offer_video(problem[1])
            self._update_estimate()
            panel.slider.setEnabled(False)
            panel.show_remote(False)
            panel.set_playable("There are no images to play")
            panel.set_zoomable(False)
            panel.show_place()
            panel.show_idle()
            panel.show_message(problem[1], again=problem[0] in (IMAGES_UNREAD, FOLDER_UNREAD))
            panel.show_problems([])
            self._say_of_range(None)
            return

        place = self._place_in(files)
        if files != self._preview_files:
            self._preview_files = files
            # Other frames: fetch only the sample until asked for all again
            self._end_render_all()
        self._frame_times = options.get("frame_times") or []
        self._offer_video()
        panel.slider.blockSignals(True)
        panel.slider.setRange(0, len(files) - 1)
        panel.slider.setPageStep(max(1, len(files) // 10))
        panel.slider.setValue(place)
        panel.slider.blockSignals(False)
        panel.slider.setEnabled(len(files) > 1)

        index = panel.slider.value()
        # The frame shown is the reference for presets and region selection
        self.reference_image = files[index]
        self._show_place(index)

        if panel.image_label.pixmap() is None:
            panel.show_message("")  # (that there was nothing to show: there is now, and it is on its way)
        self._requested = {"image": files[index], "asked": self._region_asked()}
        self._preview_request += 1
        self._preview_renderer.request(self._preview_request, files, index, options)

    def _show_place(self, index):
        """Under the preview: when the frame ``index`` was taken, and which it is."""
        files, times = self._preview_files, self._frame_times
        when = times[index] if index < len(times) else None
        text = time_text(when, has_tenths(times)) if when else ""
        if isinstance(when, datetime):
            text = f"{text[11:] if of_one_day(times) else text} UTC"
        self.preview_panel.show_place(text, f"{index + 1:,} of {len(files):,}", as_typed(files[index]))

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

    def _on_preview_ahead(self, request_id, frame, geometry):
        """The frame is seen, in the range of its own image, while that of all of them
        or the frames themselves are still being looked for."""
        if self._making_video():
            return
        if request_id == self._preview_request:
            self._preview_geometry = {**geometry, **self._requested}
            self.preview_panel.set_zoomable(True, bool(geometry["pixel_scale_deg"]))
            self.preview_panel.show_frame(frame)
        elif request_id == AT_ONCE and self._preview_geometry is None and not self._why_no_video:  # (still)
            self.preview_panel.show_frame(frame)

    def _on_preview_rendered(self, request_id, frame, problems, geometry):
        if request_id != self._preview_request:
            return  # a newer frame is on its way
        self._preview_shown = request_id
        self._preview_geometry = {**geometry, **self._requested} if geometry else None
        self._say_whose_pixels()
        panel = self.preview_panel
        self._update_remote_preview()
        panel.set_zoomable(bool(geometry), bool(geometry and geometry.get("pixel_scale_deg")))
        panel.show_idle()
        if frame is None:
            # No image can be shown as chosen (its reason), or an error (which
            # a video may not have: it can be made)
            why = self._preview_renderer.failure
            if why and self._preview_renderer.render_all and not self._preview_renderer.all_fetched:
                # (the images that are here stay in sight)
                fault(self, "Not all images could be fetched", why, ("Try again", self._render_all_frames))
                self._stop_render_all()
                return
            self._last_preview_frame = None
            reason = problems[0] if problems else ""
            self._offer_video(reason)
            self._update_estimate()
            panel.show_problems([])
            panel.show_message(reason or f"This frame could not be drawn\n{why}", again=not reason)
            return
        panel.show_problems([said for said in problems if not said.startswith(NOT_SHOWN)])  # (that the frame says itself)
        panel.show_frame(frame)
        self._last_preview_frame = frame
        self._offer_video()
        self._update_estimate()
        if geometry:
            self._show_extent(geometry["whole"])
            self._show_range_of_frame(geometry["range"])
            self.say_edge(self.composite_needs_edge() and self.edge_is_wanted())
            self._say_of_range(geometry.get("of_all"))

    def _update_remote_preview(self):
        """For images on a server: how many frames the preview has, and Play
        only once all are fetched."""
        panel = self.preview_panel
        renderer = self._preview_renderer
        few = "" if len(self._preview_files) > 1 else "There is only one image"
        if self.remote is None:
            panel.show_remote(False)
            panel.set_playable(few)
            return
        panel.show_remote(
            True, renderer.all_fetched, renderer.fetched_frames, len(self._preview_files)
        )
        panel.render_all_button.setVisible(not renderer.render_all)
        panel.set_playable(
            few or ("" if renderer.all_fetched else "Fetch all first, to play the preview")
        )

    def _try_again(self, *_):
        """What there is no picture for: once more."""
        self.preview_panel.show_message("")
        if self._plan is None or self._plan.problem:
            self.preview_input_files()
        else:
            self.schedule_preview(delay=0)

    def _render_all_frames(self, *_):
        """Fetch every frame's images, then preview (and play) all of them."""
        self.banner.hide()
        self._preview_renderer.render_all = True
        self.preview_panel.render_all_button.hide()
        self.preview_panel.stop_fetch_button.show()
        self.schedule_preview(delay=0)

    def _stop_render_all(self, *_):
        """Back to the sample frames; the request this makes stops the fetch."""
        self._end_render_all()
        self.preview_panel.show_idle()
        self.schedule_preview(delay=0)

    def _end_render_all(self):
        self._preview_renderer.render_all = False
        panel = self.preview_panel
        panel.render_all_button.show()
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
            return
        self._set_region_boxes(bounds)
        self.region_enabled.setChecked(True)
        self._region_image = of
        self._follow_region_choices()
        self.schedule_preview()  # (the same numbers can be of another image)

    def _on_region_dragged(self, left, top, right, bottom):
        """A box dragged on the preview: show only that part of the image
        (or, while that is asked for, make it the light curve's box)."""
        geometry = self._preview_geometry
        if not geometry or self._making_video():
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
        geometry = self._preview_geometry
        if geometry:
            region, of, image = self._region_to_zoom(geometry)
            self._set_region(zoom_region(region, image["whole"], factor=factor), of)

    def _zoom_to_the_sun(self, *_):
        """The Sun as the button of that name shows it in the main window (core/rail.py)."""
        geometry = self._preview_geometry
        if not geometry:
            return
        _region, of, image = self._region_to_zoom(geometry)
        scale, whole, header = image["pixel_scale_deg"], image["whole"], image["header"]
        if not scale:
            return
        at, reach, said = whole, RADIO_SUN / 60, "The image does not say where the Sun is: 1° × 1° round its middle"
        try:
            x, y, radius = solar_disk_pixels(header, of)
        except Exception:  # (without a time, say)
            pass
        else:
            said = "The Sun is not on this image: 1° × 1° round its middle"
            if whole[0] - radius < x < whole[1] + radius and whole[2] - radius < y < whole[3] + radius:
                at, said = (x, x, y, y), "Zoomed to the Sun"
                reach = max(SUN_RADII * radius * scale[0], reach if plane_frequency(header) is not None else 0)
        self._set_region(zoom_region(at, whole, size=tuple(2 * reach / each for each in scale)), of)
        self.show_status_message(said)

    # ---------- Going through the frames ----------

    def _on_preview_slider(self, place):
        if place < len(self._preview_files):
            self.reference_image = self._preview_files[place]
            self._show_place(place)
        self._preview_timer.start(0)  # the same frames: no need to plan them

    def _follow_speed(self, *_):
        """The preview plays as fast as the video goes (up to 25 images a second)."""
        self._play_timer.setInterval(max(40, int(1000 / self.fps_spinbox.value())))

    def _toggle_play(self, playing):
        if playing:
            self._follow_speed()
            self._play_timer.start()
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
        same_frames = (
            self.fps_spinbox, self.output_file_edit, self.format_combo, self.quality_combo,
            self.multiprocessing_check, self.cores_spinbox,
        )
        for name in self._PRESET_WIDGETS:
            if name in ("range_mode_combo", "colormap_combo", "show_solar_disk_check"):  # (these say so themselves)
                continue
            widget = getattr(self, name)
            if widget in same_frames:
                continue
            if isinstance(widget, QComboBox):
                widget.currentIndexChanged.connect(self.schedule_preview)
            elif hasattr(widget, "valueChanged"):  # (a field for a number, too)
                widget.valueChanged.connect(self.schedule_preview)
            elif isinstance(widget, QLineEdit):
                widget.textChanged.connect(self.schedule_preview)
            else:
                widget.toggled.connect(self.schedule_preview)
        self.fps_spinbox.valueChanged.connect(self._follow_speed)
        self.show_solar_disk_check.toggled.connect(self.on_disk_switched)
        self.text_size_combo.currentIndexChanged.connect(self.schedule_preview)
