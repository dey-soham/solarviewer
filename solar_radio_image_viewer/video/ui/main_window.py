"""
Starting from what the main window shows: its images, its view, its colours and all
that lies on them.
"""

import glob
import os

from ...core.file_navigation import _own_pattern, images_beside
from ...core.presets import AUTO_RANGES
from ...processing.image_data import default_rms_box
from ...processing.planes import plane_path
from ...ui.background import Cancelled, run_in_thread
from ...ui.timeline import moment
from ..titles import has_tenths, time_text
from .colours import GLOBAL
from .helpers import is_image, viewer_image, viewer_tab


class MainWindowMixin:
    """Starting from the main window's image, view and display settings. Mixed into VideoCreationDialog."""

    _taken_over = None  # what the main window showed when its view was taken (_on_screen)

    def _viewer_file(self):
        """The image open in the main window, if a video can be made of it,
        or None (a dynamic spectrum, an empty tab, no main window)."""
        tab = viewer_tab(self._main_window)
        if getattr(tab, "current_image_data", None) is None:
            return None
        path = viewer_image(self._main_window)[0]
        return path if path and is_image(path) else None

    def _start_with_view(self):
        """Begin with what the main window shows, or with the images beside the one
        that the window was given; else with those of the working folder, if there
        are any."""
        if self._viewer_file() is not None:
            if self._take_view():
                return
        elif self.current_file:
            self._take_files(self.current_file)
            self.preview_input_files()
            return
        folder = self.get_smart_start_directory()  # (the working folder)
        self._suggest_pattern(folder)
        if self.input_pattern_edit.text():
            self.input_directory_edit.setText(folder)
        self.preview_input_files()

    def _take_view(self):
        """Take over all of what the main window shows: the images, the part of them
        that is in view, their colours and range, what is made of them, what lies on
        them, and of the strip the part that is marked. False if connecting to
        its server was cancelled."""
        tab = viewer_tab(self._main_window)
        source = self._take_main_window_source(tab)
        if source is False:
            return False
        if source is None:
            if self.remote is not None:
                self._use_server(None)  # the main window's image is on this computer
            self._take_files(self._viewer_file())
        self._copy_viewer_settings(tab)
        self._copy_viewer_look(tab)
        self._take_viewer_composite(tab)
        self._copy_visible_area(tab)
        self._take_viewer_contours(tab)
        self._take_marked_part(tab)
        self._excluded_frames = set()
        self._taken_over = self._on_screen()
        self.preview_input_files()
        return True

    def _use_current_view(self, *_):
        """Take over what the main window shows now, in the place of all that it
        showed before."""
        if self._viewer_file() is not None:
            self._take_view()

    def _on_screen(self):
        """All that _take_view takes, as text, to know whether the main window shows
        something else later; None while it shows no image. (Not which image of
        its folder: that is where one is, not what the video is of.)"""
        path, tab = self._viewer_file(), viewer_tab(self._main_window)
        if path is None:
            return None
        composite, contours = tab.shown_composite(), tab.show_contours_checkbox.isChecked()
        by_rule = tab.range_rule in AUTO_RANGES and not tab.range_by_hand
        return repr((
            os.path.dirname(path), _own_pattern(path), viewer_image(self._main_window)[1:],
            tab.stokes_combo.currentText(), tab.cmap_combo.currentText(), tab.stretch_combo.currentText(),
            tab.gamma_entry.text(), tab.range_rule if by_rule else self._viewer_range(tab), tab.difference,
            tab.radial_filter, tab.background_subtracted, composite and composite.facts._replace(time=None),
            contours and (tab.contour_layers, tab.contour_options), self._view_of(tab), self._marked_part(tab),
            [
                (switch.isChecked(), style) for switch, style in (
                    (tab.show_beam_checkbox, tab.beam_style), (tab.show_grid_checkbox, tab.grid_style),
                    (tab.show_sun_grid_checkbox, tab.sun_grid_style), (tab.show_scale_bar_checkbox, tab.scale_bar_style),
                )
            ],
            tab.disk_is_drawn(), tab.solar_disk_style, tab.edge_on_composites,
            tab.plot_settings,
        ))

    def _look_at_main_window(self):
        """The window came to the front: if the main window shows something else than
        what was taken over from it, a line says so, once for each."""
        now = self._on_screen()
        if now is None or self._making_video() or now == self._taken_over:
            return
        self._taken_over = now
        if self.banner.isHidden():
            self.banner.say(
                "The main window shows something else now", "info", ("Take it over", self._use_current_view)
            )

    # ---------- The images ----------

    def _take_files(self, path):
        """The images named like ``path`` in its folder, it shown first: the
        plane of a cube that the main window shows. (``path`` alone, if it goes
        through the planes of that.)"""
        path = os.path.abspath(path)
        tab, pattern = viewer_tab(self._main_window), _own_pattern(path)
        self.reference_image, self.viewer_plane = path, (0, None)
        if tab is not None and tab.plane_count > 1:
            self.reference_image = plane_path(path, tab.plane, tab.planes().kind)
            self.viewer_plane = tab.plane, tab.plane_count
            if tab.timeline.along_planes:
                pattern = glob.escape(os.path.basename(path))
        self.input_directory_edit.setText(os.path.dirname(path))
        self.input_pattern_edit.setText(pattern)

    def take_only(self, paths, limits=None):
        """Make the video of the images ``paths``, all of one folder, in the
        order they were taken: the others there are left out, and can be taken
        again under Leave out images. ``limits``: the range they are all
        in in the main window, which is that of the frames then, too."""
        if self._making_video():
            self.show_status_message("A video is still being made: ask for the next one when it is done")
            return
        paths = {os.path.abspath(path) for path in paths}
        first, patterns = min(paths), {_own_pattern(path) for path in paths}
        pattern = patterns.pop() if len(patterns) == 1 else "*"
        try:
            beside = run_in_thread(self, "Listing the folder…", images_beside, first, pattern)
        except Cancelled:
            return
        if self.remote is not None:
            self._use_server(None)
        self._take_viewer_composite(viewer_tab(self._main_window), keep_range=True)
        self._take_files(first)
        self.input_pattern_edit.setText(pattern)
        self.sort_combo.setCurrentIndex(self.sort_combo.findData("date/time"))
        self.frame_start_edit.clear()
        self.frame_end_edit.clear()
        self.frame_every_spinbox.setValue(1)
        self._excluded_frames = set(beside) - paths
        if limits is not None and self._has_values_of(viewer_tab(self._main_window)):
            self._set_fixed_range(limits)
        self.preview_input_files()

    @staticmethod
    def _marked_part(tab):
        """(the time of the first, the time of the last) of the images between
        which the strip under the picture plays, None if that is all of them."""
        line, part = tab.timeline, tab.timeline.strip.track.part
        if part is None or line.along_planes or max(part) >= len(line.steps):
            return None
        seconds = [line.time_of(line.steps[place]) for place in sorted(part)]
        return None if None in seconds else tuple(map(moment, seconds))

    def _take_marked_part(self, tab):
        """From and To are those of the part that is marked on the strip."""
        part, texts = self._marked_part(tab), ("", "")
        if part is not None:
            texts = [time_text(when, has_tenths(part)) for when in part]
            if not tab.timeline.strip.over_days:
                texts = [text[11:] for text in texts]
        for edit, text in zip((self.frame_start_edit, self.frame_end_edit), texts):
            edit.setText(text)
            edit.setCursorPosition(0)
        self.frame_every_spinbox.setValue(1)

    # ---------- How they are shown ----------

    def _has_values_of(self, tab):
        """Whether the frames are of the values ``tab`` shows: this window may
        have been open, with settings of its own."""
        plain = tab.difference is None and self._difference() == "none" and not self._paints_composite()
        return plain and (
            self.stokes_combo.currentText(), self.unit_combo.currentData(),
            self.radial_combo.currentIndex(), self.background_check.isChecked(),
        ) == (
            tab.stokes_combo.currentText(), viewer_image(self._main_window)[2],
            max(0, self.radial_combo.findData(tab.radial_filter)), tab.background_subtracted and tab.has_background(),
        )

    @staticmethod
    def _viewer_range(tab):
        """(low, high) that ``tab`` is drawn with."""
        drawn = getattr(tab, "_last_norm_params", None)
        if drawn:
            return drawn[:2]
        return float(tab.vmin_entry.text()), float(tab.vmax_entry.text())

    def _copy_viewer_settings(self, tab):
        """Show the images as the main window's ``tab`` shows its image: the
        colormap, stretch, gamma and range (by the rule it is found with there, one
        for all of them; or the one that was set by hand), the Stokes product, the
        filters, the coordinates and the unit."""
        self.colormap_combo.setCurrentText(tab.cmap_combo.currentText())
        self.stretch_combo.setCurrentText(tab.stretch_combo.currentText())
        try:
            self.gamma_spinbox.setValue(float(tab.gamma_entry.text()))
        except ValueError:
            pass  # (half typed)

        if tab.range_rule in AUTO_RANGES and not tab.range_by_hand:
            self._set_range_mode(GLOBAL, tab.range_rule)
        else:
            self._set_fixed_range(self._viewer_range(tab))

        self._show_product(tab.stokes_combo.currentText())
        try:
            self.threshold_edit.setValue(float(tab.threshold_entry.text()))
        except ValueError:
            pass
        self.sun_radius_edit.setValue(tab.sun_limit())
        box, factor = tuple(tab.current_rms_box), getattr(tab, "_downsample", 1) or 1
        usual = box == tuple(default_rms_box(tab.current_image_data.shape))
        self._set_rms_box(None if usual else [v * factor for v in box])  # (in the file's pixels)

        self.radial_combo.setCurrentIndex(max(0, self.radial_combo.findData(tab.radial_filter)))
        self.background_check.setChecked(tab.background_subtracted and tab.has_background())
        self._take_viewer_difference(tab)

        _, coordinates, unit = viewer_image(self._main_window)
        self.coordinates_combo.setCurrentIndex(self.coordinates_combo.findData(coordinates))
        self.unit_combo.setCurrentIndex(self.unit_combo.findData(unit))
        self.wcs_coords_check.setChecked(tab.current_wcs is not None)

    def _take_viewer_difference(self, tab):
        """The frames show what ``tab`` shows of its images: these themselves,
        or as a difference with the same other ones."""
        asked = tab.difference
        self.difference_combo.setCurrentIndex(self.difference_combo.findData(asked.kind if asked else "none"))
        self._settle_look()
        if asked is None:
            return
        if tab.compared is None:  # (what it shows is the base itself, say)
            self._show_look_of_change()
        elif itself := tab.controls_of_image():
            self._looks["image"] = self._look_with(*itself)
        if asked.kind == "running":
            self.difference_over_combo.setCurrentText("seconds" if asked.seconds else "images")
            self.difference_steps_spinbox.setValue(asked.steps)
            self.difference_seconds_spinbox.setValue(asked.seconds or self.difference_seconds_spinbox.value())
            return
        base, plane = tab.base_shown()
        if self.remote is not None:  # (there: that is of the copy here)
            base = tab._file_list[tab.base_place()] if tab.base_place() >= 0 else ""
        elif base and tab.plane_count > 1:
            base = plane_path(base, plane, tab.planes().kind)
        self.difference_base_edit.setText(base)

    # ---------- The part of them that is in view ----------

    @staticmethod
    def _view_of(tab):
        """The ends of x and of y in the axes of ``tab``, None if it has none."""
        if not tab.figure.axes:
            return None
        ax = tab.figure.axes[0]
        return ax.get_xlim(), ax.get_ylim()

    def _copy_visible_area(self, tab):
        """The part of the image in view in ``tab`` is the region, in the pixels of
        the file (Fast load shows every n-th); none, if that is all there is to
        see."""
        view, self._screen_part = self._view_of(tab), None
        if view is not None:
            factor, (columns, rows) = getattr(tab, "_downsample", 1) or 1, tab.current_image_data.shape
            edges = tab.whole_extent() if self._paints_composite() else (-0.5, columns - 0.5, -0.5, rows - 0.5)
            bounds, zoomed = [], False
            for ends, *whole in zip(view, edges[::2], edges[1::2]):
                (low, high), (first, last) = sorted(ends), (round(whole[0] + 0.5), round(whole[1] - 0.5))
                seen = max(first, round(low + 0.5)), min(last, round(high - 0.5))
                zoomed = zoomed or seen != (first, last)
                bounds += [seen[0] * factor, seen[1] * factor + factor - 1]
            if zoomed:
                # (not the image that passes on the screen: the axes are those of the pane's own)
                self._screen_part = tuple(bounds), self.reference_image
        self._set_region(*(self._screen_part or (None,)))
        self._follow_region_choices()
