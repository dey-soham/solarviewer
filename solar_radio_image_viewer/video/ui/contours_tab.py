"""
Contours tab: the contour layers.
"""

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
)

from ...processing.contour_layers import (
    MAX_CONTOUR_LAYERS,
    contour_layer_name,
    contour_layer_settings,
    default_contour_options,
    new_contour_layer,
)
from ...ui.busy import busy
from .helpers import controls_row, enable_with_reason, hint, tab_page, viewer_tab


class ContoursTabMixin:
    """Contours tab: the contour layers. Mixed into VideoCreationDialog."""

    def _create_contours_tab(self):
        """Contours tab: the video's contour layers. Returns its scroll area."""
        scroll, layout = tab_page()

        info = QLabel(
            f"Up to {MAX_CONTOUR_LAYERS} contour layers, as in the main window. "
            "Each can contour the video image itself (in any Stokes), a fixed "
            "file, or a series of files: each frame then takes the file "
            "nearest to it in observation time."
        )
        info.setWordWrap(True)
        info.setObjectName("SecondaryText")
        layout.addWidget(info)

        self.contour_layers = []
        self.contour_options = default_contour_options()
        self.contour_layer_list = QListWidget()
        self.contour_layer_list.setSelectionMode(QAbstractItemView.NoSelection)
        self.contour_layer_list.setFocusPolicy(Qt.NoFocus)  # (there is nothing to choose)
        self.contour_layer_list.setMinimumHeight(140)
        self.contour_layer_list.setToolTip("Double-click to edit the layers")
        self.contour_layer_list.itemDoubleClicked.connect(self._edit_contour_layers)
        layout.addWidget(self.contour_layer_list)

        self.edit_layers_btn = QPushButton("Edit layers…")
        self.edit_layers_btn.setToolTip("Add, change or remove contour layers, and set the legend")
        self.edit_layers_btn.clicked.connect(self._edit_contour_layers)
        copy_btn = QPushButton("Copy from main window")
        enable_with_reason(
            copy_btn,
            self._main_window is not None,
            "Use the contour layers of the image open in the main window",
            "There is no main window to copy from",
        )
        copy_btn.clicked.connect(self._copy_viewer_contours)
        self.clear_layers_btn = QPushButton("Remove all")
        self.clear_layers_btn.clicked.connect(lambda: self._set_contour_layers([]))
        layout.addWidget(
            controls_row(self.edit_layers_btn, copy_btn, self.clear_layers_btn, stretch=True)
        )

        self.contour_level_combo = QComboBox()
        for text, mode in (
            ("Each frame", "frame"),
            ("The first frame", "first"),
            ("All frames", "all"),
        ):
            self.contour_level_combo.addItem(text, mode)
        self._level_words = hint("Levels from")
        layout.addWidget(controls_row(self._level_words, self.contour_level_combo, stretch=True))

        layout.addStretch()
        self._show_contour_layers()
        return scroll

    def _set_contour_layers(self, layers, options=None):
        self.contour_layers = [contour_layer_settings(layer) for layer in layers]
        if options is not None:
            self.contour_options = dict(default_contour_options(), **options)
        self._show_contour_layers()
        self._show_curves()  # their sources include the layers
        self.schedule_preview()

    def _show_contour_layers(self):
        self.contour_layer_list.clear()
        kinds = {"same": "the video image", "external": "a fixed file", "series": "a series of files"}
        for layer in self.contour_layers:
            state = "" if layer.get("enabled", True) else " · hidden"
            self.contour_layer_list.addItem(
                f"{contour_layer_name(layer, 'Image')} · of {kinds.get(layer.get('source'), '')}{state}"
            )
        if not self.contour_layers:
            empty = QListWidgetItem("No contour layers: Edit layers… adds one")
            empty.setFlags(Qt.NoItemFlags)
            self.contour_layer_list.addItem(empty)
        enable_with_reason(
            self.clear_layers_btn, bool(self.contour_layers), "Remove every contour layer",
            "There are no contour layers",
        )
        relative = any(
            layer.get("enabled", True) and layer.get("level_type") in ("fraction", "sigma")
            for layer in self.contour_layers
        )
        for widget in (self._level_words, self.contour_level_combo):
            enable_with_reason(
                widget,
                relative,
                "What fraction (of the peak) and sigma (× RMS) levels are relative to.\n"
                "Each frame: its own peak / RMS, so levels change as the peak does.\n"
                "The first frame: that frame's, the same in every frame.\n"
                "All frames: the highest peak / the median RMS of all frames,\n"
                "the same in every frame. Absolute levels never change.",
                "Used by layers whose levels are a fraction of the peak or in sigma",
            )

    def _edit_contour_layers(self, *_):
        layers = self.contour_layers or [new_contour_layer()]
        with busy("Opening the contour settings…", self):
            from ...dialogs.contour_settings import ContourSettingsDialog

            dialog = ContourSettingsDialog(
                self,
                layers,
                self.contour_options,
                for_video=True,
                # Images on a server: a contour series there too (a fixed file
                # is fetched when chosen, as in the main window)
                series_folder_picker=(
                    (lambda start: self._pick_remote("folder", start)) if self.remote else None
                ),
            )
        box = dialog.findChild(QDialogButtonBox)
        if box is not None:
            # Modal here: its Apply / Close (custom buttons) are OK / Cancel
            labels = {QDialogButtonBox.AcceptRole: "OK", QDialogButtonBox.RejectRole: "Cancel"}
            for button in box.buttons():
                text = labels.get(box.buttonRole(button))
                if text:
                    button.setText(text)
        if dialog.exec_() == QDialog.Accepted:
            self._set_contour_layers(dialog.get_layers(), dialog.get_options())

    def _copy_viewer_contours(self):
        tab = viewer_tab(self._main_window)
        layers = getattr(tab, "contour_layers", None)
        if not layers:
            QMessageBox.information(
                self, "No contours", "The main window has no contour layers."
            )
            return
        self._take_viewer_contours(tab, shown=tab.show_contours_checkbox.isChecked())

    def _take_viewer_contours(self, tab, shown=True):
        """The contour layers of the main window's ``tab``, hidden unless
        ``shown``, with the boxes their noise is measured in in the pixels of
        the file (the tab may show every n-th)."""
        factor = getattr(tab, "_downsample", 1) or 1
        layers = []
        for layer in tab.contour_layers:
            layer = dict(layer, enabled=layer.get("enabled", True) and shown)
            if layer.get("source") == "same" and layer.get("rms_box"):
                layer["rms_box"] = tuple(v * factor for v in layer["rms_box"])
            layers.append(layer)
        self._set_contour_layers(layers, tab.contour_options)

    def _layers_to_draw(self):
        """The contour layers as options for the frames: where the levels of
        those of the image itself go by its noise, it is measured in the
        image's RMS box, if there is one, as in the main window."""
        return [
            dict(layer, use_default_rms_region=False, rms_box=self.rms_box)
            if self.rms_box
            and layer.get("source") == "same"
            and layer.get("use_default_rms_region", True)
            else dict(layer)
            for layer in self.contour_layers
        ]
