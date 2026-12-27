"""
The inspector of one image: its pages (each in a file of its own: Display in
core/display_page.py, Measure in core/measure_page.py, Time in core/time_page.py,
Info in core/info_page.py, a composite's Layers in core/composite_layers.py) and
the readout of the cursor. What stands over the image is in core/header.py, the
page before an image in core/start_page.py.
"""

from PyQt5.QtWidgets import QAbstractButton, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ..ui.cursor_readout import CursorReadout
from ..ui.styles import SPACE_L, SPACE_XL
from ..ui.widgets import ScrollPage, kicker, kicker_row
from .loading import BEAM_TIP

STATS_TO_COME = "Loads with the image"  # the image's statistics, before one
NO_IMAGE = "Open an image first"  # why a control is greyed


def titled_block(title, aside=None, actions=()):
    """A block of the inspector: a kicker over a layout to fill, with
    ``actions`` (link buttons) at the right end of the kicker's line.
    Returns (widget, layout, aside label or None)."""
    widget = QWidget()
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(10)
    if actions:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        row.addWidget(kicker(title))
        row.addStretch()
        for action in actions:
            row.addWidget(action)
        layout.addLayout(row)
        label = None
    elif aside is None:
        layout.addWidget(kicker(title))
        label = None
    else:
        row, label = kicker_row(title, aside)
        layout.addWidget(row)
    return widget, layout, label


def without_image(tip):
    """The tooltip ``tip`` of a control greyed for want of an image."""
    if tip.endswith("</qt>"):  # (rich text, in which a line break is none)
        return tip.replace("</qt>", f"<br>{NO_IMAGE}</qt>")
    return f"{tip}\n{NO_IMAGE}"


class PanelsMixin:
    """Builds the inspector of a pane, and keeps it in step with its image.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_apply_gamma_change``, ``_on_threshold_edited``,
    ``_show_roi_histogram``, ``_toggle_tb_mode``, ``apply_auto_range``,
    ``_on_colormap_chosen``, ``contour_note``, ``current_image_data``, ``imagename``,
    ``invalidate_contours``, ``launch_helioprojective_viewer``, ``_note_view``,
    ``offer_tools``, ``on_checkbox_changed``, ``on_contours_switched``,
    ``prepare_contours``, ``_contours_cancelled``, ``on_stokes_changed``,
    ``on_stretch_changed``, ``on_visualization_changed``,
    ``open_helioviewer_with_time``, ``open_path``, ``open_server_place``,
    ``_pixels_read``, ``reload_image``, ``_rescale_for_fast_load``,
    ``reset_view``, ``select_file_or_directory``, ``set_solar_disk_center``,
    ``show_beam_settings``, ``show_contour_settings``, ``show_grid_settings``,
    ``show_noaa_events_for_current_image``,
    ``show_plot_customization_dialog``, ``show_rms_box_dialog``,
    ``show_scale_bar_settings``,
    ``show_status_message``, ``show_sun_grid_settings``, ``_untouched``,
    ``update_display``, ``update_gamma_slider``,
    ``update_gamma_slider_state``, ``update_gamma_value``
    """

    # ---------------------------------------------------------- inspector
    def create_inspector(self):
        """This pane's parts of the inspector, for its page to stack (see
        core.compare.ImagePage and its PAGES): the header, the pages, the
        cursor readout pinned at the foot."""
        self.inspector_header = self._inspector_header()
        self.display_page = ScrollPage(self._display_page())
        self.measure_page = ScrollPage(self._measure_page())
        self.time_page = ScrollPage(self._time_page())
        self.info_page = ScrollPage(self._info_page())
        self.layers_page = ScrollPage(self._layers_page())
        self.cursor_readout = CursorReadout()
        self.inspector_tabs = None  # the tabs of the inspector's pages
        # What does nothing without an image, and its tooltip
        self._image_button_tips = {
            control: control.toolTip()
            for control in (
                self.stokes_combo, self.reset_display_btn, self.rms_settings_btn, self.plot_button,
                self.plot_style_btn, self.keep_range_switch,
                self.stretch_combo, self.cmap_combo, self.cmap_combo.search_button,
                *(control for row in self._overlay_rows for control in row.findChildren(QAbstractButton)),
            )
            if control is not self.show_beam_checkbox  # (the loaders': not every image has a beam)
        }
        self.show_image_context(None)

    def show_image_context(self, time):
        """What the inspector says about the image shown: the header lit
        (faded with none), the launchers' tooltips naming the observation
        time, the range's unit, the readout's frame name, Reload offered."""
        if not hasattr(self, "cursor_readout"):
            return  # (the inspector is still being built)
        loaded = self.current_image_data is not None
        self.show_header_context(time)
        self.range_unit_label.setText(self.display_unit() if loaded else "")
        self.image_unit_label.setText(self.value_unit() if loaded else "")
        self.show_radial_row()
        self.cursor_readout.set_frame_name(self.hpc_btn.current_label() if loaded else "")
        for button, tip in self._image_button_tips.items():
            button.setEnabled(loaded)
            button.setToolTip(tip if loaded else without_image(tip))
        self.stokes_label.setEnabled(loaded)
        if not loaded:
            # (and the loaders offer what an image has of these)
            self.stokes_picker.offer_none(NO_IMAGE)
            self.show_beam_checkbox.setEnabled(False)
            self.show_beam_checkbox.setToolTip(without_image(BEAM_TIP))
        self._follow_threshold_use(self.stokes_combo.currentText())
        for label in self.display_page.findChildren(QLabel):
            label.setEnabled(loaded)
        self.cursor_readout.setEnabled(loaded)
        self.update_gamma_slider_state()
        self.offer_tools(loaded)
        if not loaded:
            self.show_image_summary()
        self.show_layers()
        self.observation_time = time if loaded else None
        if getattr(self, "page", None) is not None:
            self.page.pane_changed(self)

    def show_observation_time(self, time):
        self.show_image_context(time)

    @staticmethod
    def _blank_page():
        """(page, layout) of a page of the inspector, to be filled."""
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(SPACE_L, SPACE_L, SPACE_L, SPACE_L)
        layout.setSpacing(SPACE_XL)
        return page, layout

    def _layers_page(self):
        page, layout = self._blank_page()
        layout.addWidget(self.setup_layers_block())  # (where there is a composite)
        layout.addStretch()
        return page
