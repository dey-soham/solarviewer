"""
What lies on the image in every frame: words, the main window's overlays and the
drawings made there, and how it all looks.
"""

from PyQt5.QtWidgets import QCheckBox, QComboBox, QDialog, QLabel

from ...core.loading import BEAM_TIP
from ...tools.disk_switch import DiskSwitchMixin
from ...tools.sun_overlays import GRID_TIP, SCALE_BAR_TIP, SUN_GRID_TIP
from ...ui.overlay_row import OverlayRow
from ...ui.widgets import chips, link_button, quiet_button
from ..annotations import annotation_counts, annotations_from_viewer, has_annotations
from .helpers import beside, enable_with_reason, offer

# (the attribute, its name, its icon, the key of its card if it has one, what it is)
OVERLAYS = (
    ("show_beam_check", "Beam", "beam", "beam", BEAM_TIP),
    ("show_solar_disk_check", "Solar disk", "solar-disk", "solar_disk",
     "The Sun's outline: as large as it was at the time of each image, where it was"),
    ("show_sun_grid_check", "Solar grid", "solar-grid", "sun_grid", SUN_GRID_TIP),
    ("show_grid_check", "Coordinate grid", "coordinate-grid", "grid", GRID_TIP),
    ("show_scale_bar_check", "Scale bar", "scale-bar", "scale_bar", SCALE_BAR_TIP),
    ("show_annotations_check", "Annotations", "pencil", None,
     "Shapes, text and arrows drawn in the main window, at the same\n"
     "places in the sky (and sizes in arcsec) in every frame, or at the same\n"
     "pixels in cut-outs that follow the Sun's rotation"),
    ("frame_number_check", "Frame number", "film", None, "Which frame it is, of how many: Frame 1 of 100"),
    ("filename_check", "Name of the file", "file", None, "The name of the image's file"),
)

# How large the letters are, times those of the window of 1.4, which are read on a
# screen; a video on a slide is seen from afar
TEXT_SIZES = (("Small", 1.0), ("Medium", 1.3), ("Large, for a slide", 1.6))

OWN_LOOK, OF_WINDOW, CHANGED = "video default", "from the main window", "customized"  # (as settings are kept)
LOOKS_LIKE = {OWN_LOOK: "the video's own", OF_WINDOW: "as on screen", CHANGED: "changed here"}


class OverlaysMixin(DiskSwitchMixin):
    """What lies on the image. Mixed into VideoCreationDialog."""

    # ------ the disk's switch (tools/disk_switch.py)

    @property
    def disk_switch(self):
        return self.show_solar_disk_check

    def composite_needs_edge(self):
        """(As the frame has it that the preview shows.)"""
        return self._shows_composite() and bool((self._preview_geometry or {}).get("needs_edge"))

    def grid_has_edge(self):
        return self.show_sun_grid_check.isChecked() and self.sun_grid_style["limb"]

    def draw_disk(self):
        self.schedule_preview()

    def _make_in_picture_row(self):
        """What most videos have, or have not."""
        for name, text, tip in (
            ("timestamp_check", "Time",
             "When each image was observed, and at which frequency or by which\n"
             "instrument, as the title of an image in the main window"),
            ("colorbar_check", "Colorbar", ""),  # (see _follow_composite)
            ("line_plot_check", "Light curve",
             "Under the image, how its brightness goes in time: drawn on as the video\n"
             "goes on. What it is of is chosen under Light curve below"),
        ):
            check = QCheckBox(text)
            check.setToolTip(tip)
            setattr(self, name, check)
        self.timestamp_check.setChecked(True)
        self.colorbar_check.setChecked(True)
        self.add_row("Around the image", chips((self.timestamp_check, self.colorbar_check, self.line_plot_check)), wide=True)

    def _make_overlays_block(self):
        block = self._overlays_block = self.add_block("On the picture", "overlays")
        self._overlay_rows = {}
        for name, text, icon, key, tip in OVERLAYS:
            row = OverlayRow(
                text, icon, tip, f"{text} settings",
                lambda _checked=False, key=key: self._edit_style(key, self._overlay_rows[key].button),
            )
            row.switch.toggled.connect(self._say_overlays)
            setattr(self, name, row.switch)
            self._overlay_rows[key or name] = row
            block.body.addWidget(row)
            row.show_for(True, "")
            if key is None:
                row.button.hide()
        self.wcs_coords_check.toggled.connect(self._update_grid_check)

        # The main window's shapes, text and arrows, tied to the sky
        self.annotations = None
        self.annotations_label = QLabel()  # how many there are
        self.annotations_label.setObjectName("Caption")
        self._annotations_row = self._overlay_rows["show_annotations_check"]
        self._annotations_row.layout().insertWidget(3, self.annotations_label)

        self.text_size_combo = QComboBox()
        offer(self.text_size_combo, TEXT_SIZES)
        self.text_size_combo.setCurrentIndex(len(TEXT_SIZES) - 1)
        self.text_size_combo.setToolTip("How large the letters of the axes, the time and the light curve are")
        block.add_row("Text size", self.text_size_combo)

        self.plot_look_button = link_button("Change…", self._edit_plot_settings, flush=True)
        self.plot_look_button.setToolTip("Title, labels and fonts, colours, ticks and margins")
        self.reset_look_btn = quiet_button("Reset", lambda: self._set_plot_settings(None, OWN_LOOK))
        self.reset_look_btn.setToolTip("Back to the video's own look")
        self.appearance_label = QLabel()
        self.appearance_label.setObjectName("Label")
        self.appearance_label.setToolTip("“Automatic” colours are those of the light theme: black on white")
        block.add_row("Labels, fonts", beside((self.appearance_label, 1), self.reset_look_btn, self.plot_look_button))
        self._set_annotations(None)
        self._set_plot_settings(None, OWN_LOOK)
        self._say_overlays()

    def _say_overlays(self, *_):
        on = [text for name, text, *_rest in OVERLAYS if getattr(self, name).isChecked()]
        said = ", ".join(on[:2]).lower() + (f" and {len(on) - 2} more" if len(on) > 2 else "")
        self._overlays_block.set_aside(said or "none")

    # ---------- What was drawn in the main window ----------

    def _set_annotations(self, annotations):
        """The main window's annotations (see video.annotations), or None."""
        self.annotations = annotations if has_annotations(annotations) else None
        self._annotations_row.setVisible(self.annotations is not None)
        self.show_annotations_check.setChecked(self.annotations is not None)
        self.annotations_label.setText(annotation_counts(self.annotations) if self.annotations else "")

    def _update_grid_check(self, *_):
        """A coordinate grid belongs to axes that have coordinates."""
        wcs = self.wcs_coords_check.isChecked()
        enable_with_reason(
            self.show_grid_check, wcs, GRID_TIP, "Needs Coordinates on the axes, under Unit and coordinates"
        )
        if not wcs:
            self.show_grid_check.setChecked(False)

    # ---------- How it looks ----------

    def _text_scale(self):
        return self.text_size_combo.currentData()

    def _set_text_scale(self, scale):
        """Letters ``scale`` times as large as those of 1.4: the nearest there is."""
        sizes = [size for _name, size in TEXT_SIZES]
        self.text_size_combo.setCurrentIndex(min(range(len(sizes)), key=lambda n: abs(sizes[n] - scale)))

    def schedule_plot(self):
        """(A card of the main window's overlays changed how one looks.)"""
        self.schedule_preview()

    def _edit_style(self, key, button):
        from ...dialogs.overlay_cards import show_overlay_card

        show_overlay_card(self, key, button)

    def _edit_plot_settings(self, *_):
        from ...dialogs.plot_customization import PlotCustomizationDialog

        dialog = PlotCustomizationDialog(self, self.plot_settings)
        if dialog.exec_() == QDialog.Accepted:
            self._set_plot_settings(dialog.get_settings(), CHANGED)

    def _set_plot_settings(self, settings, source):
        """Plot appearance ``settings`` (None: the video's own look), and
        where they came from, for the label."""
        self.plot_settings = settings
        self._plot_settings_source = source
        self.appearance_label.setText(LOOKS_LIKE.get(source, source))
        self.reset_look_btn.setVisible(settings is not None)
        self.schedule_preview()

    def _copy_viewer_look(self, tab):
        """The overlays and the plot appearance of the main window's ``tab``."""
        self.solar_disk_style = dict(tab.solar_disk_style)
        self.beam_style = dict(tab.beam_style)
        self.grid_style = dict(tab.grid_style)
        self.sun_grid_style = dict(tab.sun_grid_style)
        self.scale_bar_style = dict(tab.scale_bar_style)
        self.set_disk(tab.disk_is_drawn())
        self.set_edge_on_composites(tab.edge_on_composites)
        self.show_sun_grid_check.setChecked(tab.show_sun_grid_checkbox.isChecked())
        self.show_scale_bar_check.setChecked(tab.show_scale_bar_checkbox.isChecked())
        # The main window draws the beam only for images that have one
        self.show_beam_check.setChecked(
            tab.show_beam_checkbox.isChecked() and bool(getattr(tab, "psf", None))
        )
        self.show_grid_check.setChecked(
            tab.show_grid_checkbox.isChecked() and self.wcs_coords_check.isChecked()
        )
        # (with a tight layout, as videos start; Change… turns it off)
        self._set_plot_settings(dict(tab.plot_style(), use_tight_layout=True), OF_WINDOW)
        self._set_annotations(annotations_from_viewer(tab))
