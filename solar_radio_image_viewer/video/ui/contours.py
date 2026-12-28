"""
Contours: the sets of them that are drawn on every frame.
"""

import os

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QComboBox, QDialog, QLabel

from ...core.file_navigation import _own_pattern
from ...processing.contour_layers import (
    contour_layer_name,
    contour_layer_settings,
    default_contour_options,
    new_contour_layer,
)
from ...ui.busy import busy
from ...ui.widgets import link_button, quiet_button
from ...ui.work_window import set_role
from ...utils.words import counted
from .helpers import beside, offer, viewer_tab

OF = {"same": "", "external": "of a fixed image", "series": "of a folder, the nearest in time"}


class ContoursMixin:
    """Contours. Mixed into VideoCreationDialog."""

    contour_layers = ()

    def _make_contours_block(self):
        block = self._contours_block = self.add_block("Contours", "contours")
        self.contour_layers = []
        self.contour_options = default_contour_options()
        self.contour_sets_label = QLabel()
        self.contour_sets_label.setTextFormat(Qt.PlainText)  # (names of files)
        self.contour_sets_label.setWordWrap(True)
        block.body.addWidget(self.contour_sets_label)

        self.edit_layers_btn = link_button("", self._edit_contour_layers, flush=True)
        self.clear_layers_btn = quiet_button("Remove all", lambda: self._set_contour_layers([]))
        self.clear_layers_btn.setToolTip("No contours in the video")
        block.body.addWidget(beside(self.edit_layers_btn, self.clear_layers_btn, stretch=True))

        self.contour_level_combo = QComboBox()
        offer(self.contour_level_combo, (
            ("Each image", "frame", "Each frame"),
            ("The first image", "first", "The first frame"),
            ("All images", "all", "All frames"),
        ))
        self.contour_level_combo.setToolTip(
            "What a level in % of the peak, or in σ, is of.\n"
            "Each image: its own peak or noise, so levels change as the peak does.\n"
            "The first image: that of the first, the same in every frame.\n"
            "All images: the highest peak, or the median noise, of all of them,\n"
            "the same in every frame. Levels in the image's unit never change."
        )
        self._level_words = block.add_row("Levels of", self.contour_level_combo)
        self._show_contour_layers()

    def _set_contour_layers(self, layers, options=None):
        self.contour_layers = [contour_layer_settings(layer) for layer in layers]
        if options is not None:
            self.contour_options = dict(default_contour_options(), **options)
        self._show_contour_layers()
        self._show_curves()  # their sources include the layers
        self.schedule_preview()

    def _show_contour_layers(self):
        layers = self.contour_layers
        drawn = [layer for layer in layers if layer.get("enabled", True)]
        self.contour_sets_label.setText(
            "\n".join(
                ", ".join(filter(None, (
                    contour_layer_name(layer, "The images"), OF.get(layer.get("source"), ""),
                    "" if layer in drawn else "not drawn",
                )))
                for layer in layers
            )
            or "Of the images themselves, or of others: each frame then has the one that is the nearest to it in time"
        )
        set_role(self.contour_sets_label, "Label" if layers else "Hint")
        self.edit_layers_btn.setText("Change…" if layers else "Add contours…")
        self.edit_layers_btn.setToolTip(
            "Add, change or remove sets of contours: of what, at which levels, in which colours, and their key"
        )
        self.clear_layers_btn.setVisible(bool(layers))
        relative = any(layer.get("level_type") in ("fraction", "sigma") for layer in drawn)
        self.show_row(self._level_words, relative)
        hidden = len(layers) - len(drawn)
        self._contours_block.set_aside(
            (counted(len(drawn), "set") if drawn else "none") + (f", {hidden:,} not drawn" if hidden else "")
        )

    def _edit_contour_layers(self, *_):
        """(The first time from those that the main window has, drawn there or not.)"""
        layers, options = self.contour_layers, self.contour_options
        if not layers:
            tab = viewer_tab(self._main_window)
            layers = self._viewer_contours(tab) or [new_contour_layer()]
            options = getattr(tab, "contour_options", options)
        with busy("Opening the contour settings…", self):
            from ...dialogs.contour_settings import ContourSettingsDialog

            dialog = ContourSettingsDialog(
                self,
                layers,
                options,
                # Images on a server: a contour series there too (a fixed file
                # is fetched when chosen, as in the main window)
                series_folder_picker=(
                    (lambda start: self._pick_remote("folder", start)) if self.remote else None
                ),
            )
        if dialog.exec_() == QDialog.Accepted:
            self._set_contour_layers(dialog.get_layers(), dialog.get_options())

    @staticmethod
    def _viewer_contours(tab):
        """The sets of contours of the main window's ``tab``, with the boxes their
        noise is measured in in the pixels of the file (the tab may show every
        n-th). Of an image that follows there each frame has the nearest of its folder."""
        factor = getattr(tab, "_downsample", 1) or 1
        layers = [contour_layer_settings(layer) for layer in getattr(tab, "contour_layers", None) or ()]
        for layer in layers:
            path = layer.get("external_image", "")
            if layer.get("source") == "same" and layer.get("rms_box"):
                layer["rms_box"] = tuple(v * factor for v in layer["rms_box"])
            elif (
                layer.get("source") == "external" and layer.get("follows") and os.path.exists(path)
                and not getattr(tab, "_is_remote_mode", False)  # (a folder is one of the server then)
            ):
                layer.update(
                    source="series", follows=False, series_dir=os.path.dirname(path),
                    series_pattern=_own_pattern(path), series_like=path,
                )
        return layers

    def _take_viewer_contours(self, tab):
        """The contours that the main window's ``tab`` shows."""
        shown = tab.show_contours_checkbox.isChecked()
        self._set_contour_layers(self._viewer_contours(tab) if shown else [], tab.contour_options)

    def _layers_to_draw(self):
        """The contour layers as options for the frames: where the levels of
        those of the image itself go by its noise, it is measured in the
        image's noise box, if there is one, as in the main window."""
        return [
            dict(layer, use_default_rms_region=False, rms_box=self.rms_box)
            if self.rms_box
            and layer.get("source") == "same"
            and layer.get("use_default_rms_region", True)
            else dict(layer)
            for layer in self.contour_layers
        ]
