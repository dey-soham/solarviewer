"""
Display tab: colours, range, stretch, size and coordinates.
"""

import os

from PyQt5.QtWidgets import (
    QVBoxLayout,
    QHBoxLayout,
    QGridLayout,
    QLabel,
    QPushButton,
    QGroupBox,
    QComboBox,
    QCheckBox,
    QSpinBox,
    QDoubleSpinBox,
    QMessageBox,
    QScrollArea,
    QWidget,
    QFormLayout,
)
from PyQt5.QtCore import Qt
import matplotlib.pyplot as plt
from ...processing.colormaps import ensure_solar_colormaps
from ...ui.background import Cancelled, run_in_background
from ...ui.widgets import PathEdit
from ..coordinates import COORDINATE_NAMES, COORDINATES
from ..creator import reference_range
from .helpers import (
    SIZE_PRESETS,
    hint,
    same_width,
)


class DisplayTabMixin:
    """Display tab: colours, range, stretch, size and coordinates. Mixed into VideoCreationDialog."""

    def _create_display_tab(self, display_layout):
        """Display tab: colormap, stretch, range, frame size, presets. Returns the tab's scroll area."""
        # ------ Display Tab ------
        # Create a scroll area for the display tab
        display_scroll = QScrollArea()
        display_scroll.setWidgetResizable(True)
        display_scroll_content = QWidget()
        display_layout = QVBoxLayout(display_scroll_content)
        display_layout.setContentsMargins(0, 12, 8, 12)
        display_layout.setSpacing(12)
        display_scroll.setWidget(display_scroll_content)

        # Reference image for display settings
        reference_group = QGroupBox("Reference image")
        reference_layout = QHBoxLayout(reference_group)
        reference_layout.setContentsMargins(12, 4, 12, 4)
        reference_layout.setSpacing(8)

        self.reference_image_edit = PathEdit()
        self.reference_image_edit.setReadOnly(True)  # Make it read-only
        reference_layout.addWidget(self.reference_image_edit, 1)

        browse_reference_btn = QPushButton("Browse…")
        browse_reference_btn.clicked.connect(self.browse_reference_image)
        reference_layout.addWidget(browse_reference_btn)

        display_layout.addWidget(reference_group)

        # Visualization settings section
        viz_group = QGroupBox("Visualization")
        viz_form = QFormLayout(viz_group)
        viz_form.setContentsMargins(12, 4, 12, 4)
        viz_form.setVerticalSpacing(8)
        viz_form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)

        # Colormap
        self.colormap_combo = QComboBox()
        ensure_solar_colormaps()
        colormaps = sorted(
            [cmap for cmap in plt.colormaps() if not cmap.endswith("_r")]
        )
        self.colormap_combo.addItems(colormaps)
        idx = self.colormap_combo.findText("viridis")
        if idx >= 0:
            self.colormap_combo.setCurrentIndex(idx)
        viz_form.addRow(hint("Colormap"), self.colormap_combo)

        # Stretch
        self.stretch_combo = QComboBox()
        self.stretch_combo.addItems(
            [
                "Linear",
                "Log",
                "Sqrt",
                "Power",
                "Arcsinh",
                "ZScale",
                "Histogram equalization",
            ]
        )
        self.stretch_combo.setItemData(
            0, "Linear stretch - no transformation", Qt.ToolTipRole
        )
        self.stretch_combo.setItemData(
            1, "Logarithmic stretch - enhances very faint features", Qt.ToolTipRole
        )
        self.stretch_combo.setItemData(
            2, "Square root stretch - enhances faint features", Qt.ToolTipRole
        )
        self.stretch_combo.setItemData(
            3, "Power law stretch - adjustable using gamma", Qt.ToolTipRole
        )
        self.stretch_combo.setItemData(
            4,
            "Arcsinh stretch - similar to log but handles negative values",
            Qt.ToolTipRole,
        )
        self.stretch_combo.setItemData(
            5,
            "ZScale stretch - automatic contrast based on image statistics",
            Qt.ToolTipRole,
        )
        self.stretch_combo.setItemData(
            6,
            "Histogram equalization - enhances contrast by redistributing intensities",
            Qt.ToolTipRole,
        )
        self.stretch_combo.currentIndexChanged.connect(self.update_gamma_controls)
        viz_form.addRow(hint("Stretch"), self.stretch_combo)

        # Gamma (for power stretch)
        self.gamma_spinbox = QDoubleSpinBox()
        self.gamma_spinbox.setRange(0.1, 10.0)
        self.gamma_spinbox.setSingleStep(0.1)
        self.gamma_spinbox.setValue(1.0)
        viz_form.addRow(hint("Gamma"), self.gamma_spinbox)

        # Colorbar option
        self.colorbar_check = QCheckBox("Show colorbar")
        self.colorbar_check.setChecked(True)
        viz_form.addRow(hint(""), self.colorbar_check)

        self.difference_combo = QComboBox()
        for text, mode in (
            ("None", "none"),
            ("Running (each frame minus the previous)", "running"),
            ("Base (each frame minus the first)", "base"),
        ):
            self.difference_combo.addItem(text, mode)
        self.difference_combo.setToolTip(
            "Difference movies show what changes. Auto ranges become symmetric\n"
            "about zero; a diverging colormap (e.g. RdBu_r, coolwarm) suits them.\n"
            "A running difference starts at the second frame."
        )
        viz_form.addRow(hint("Difference"), self.difference_combo)

        display_layout.addWidget(viz_group)

        # Range settings section
        range_group = QGroupBox("Range scaling")
        range_form = QFormLayout(range_group)
        range_form.setContentsMargins(12, 4, 12, 4)
        range_form.setVerticalSpacing(8)
        range_form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)

        # Range mode selection
        self.range_mode_combo = QComboBox()
        self.range_mode_combo.addItems(["Fixed range", "Auto per frame", "Global auto"])
        self.range_mode_combo.setCurrentIndex(1)  # Default to "Auto per frame"
        self.range_mode_combo.setToolTip(
            "Fixed range: Use the min/max values specified below for all frames\n"
            "Auto per frame: Calculate min/max independently for each frame based on percentiles\n"
            "Global auto: Calculate min/max once from all frames based on percentiles"
        )
        self.range_mode_combo.currentIndexChanged.connect(self.toggle_range_mode)
        range_form.addRow(hint("Mode"), self.range_mode_combo)

        # Add explanatory label
        """self.range_explanation_label = QLabel(
            "Auto Per Frame: Min/max calculated independently for each frame"
        )
        self.range_explanation_label.setObjectName("SecondaryText")
        range_form.addRow("", self.range_explanation_label)"""

        # Min/Max values in a horizontal layout
        minmax_widget = QWidget()
        minmax_layout = QHBoxLayout(minmax_widget)
        minmax_layout.setContentsMargins(0, 0, 0, 0)
        minmax_layout.setSpacing(8)

        # (the words between the spin boxes of Values, Percentiles and Size
        # take one width, so the boxes line up from row to row)
        firsts, seconds = [hint("Min"), hint("Low"), hint("Width")], [hint("Max"), hint("High"), hint("Height")]
        same_width(*firsts)
        same_width(*seconds)
        minmax_layout.addWidget(firsts[0])
        self.vmin_spinbox = QDoubleSpinBox()
        self.vmin_spinbox.setRange(-1e10, 1e10)
        self.vmin_spinbox.setDecimals(2)
        self.vmin_spinbox.setValue(0)
        minmax_layout.addWidget(self.vmin_spinbox, 1)

        minmax_layout.addWidget(seconds[0])
        self.vmax_spinbox = QDoubleSpinBox()
        self.vmax_spinbox.setRange(-1e10, 1e10)
        self.vmax_spinbox.setDecimals(2)
        self.vmax_spinbox.setValue(3000)
        minmax_layout.addWidget(self.vmax_spinbox, 1)

        range_form.addRow(hint("Values"), minmax_widget)

        # Percentile range used by the two Auto modes
        percentile_widget = QWidget()
        percentile_layout = QHBoxLayout(percentile_widget)
        percentile_layout.setContentsMargins(0, 0, 0, 0)
        percentile_layout.setSpacing(8)
        percentile_layout.addWidget(firsts[1])
        self.lower_percentile_spinbox = QDoubleSpinBox()
        self.lower_percentile_spinbox.setRange(0, 100)
        self.lower_percentile_spinbox.setDecimals(1)
        self.lower_percentile_spinbox.setSingleStep(0.5)
        self.lower_percentile_spinbox.setSuffix(" %")
        self.lower_percentile_spinbox.setValue(0)
        percentile_layout.addWidget(self.lower_percentile_spinbox, 1)
        percentile_layout.addWidget(seconds[1])
        self.upper_percentile_spinbox = QDoubleSpinBox()
        self.upper_percentile_spinbox.setRange(0, 100)
        self.upper_percentile_spinbox.setDecimals(1)
        self.upper_percentile_spinbox.setSingleStep(0.5)
        self.upper_percentile_spinbox.setSuffix(" %")
        self.upper_percentile_spinbox.setValue(100)
        percentile_layout.addWidget(self.upper_percentile_spinbox, 1)
        percentile_widget.setToolTip(
            "Auto modes scale each frame (or all frames) from this percentile\n"
            "range of the pixel values; 0–100 % is the full min–max range"
        )
        range_form.addRow(hint("Percentiles"), percentile_widget)

        display_layout.addWidget(range_group)

        # Frame settings section
        frame_group = QGroupBox("Frame settings")
        frame_form = QFormLayout(frame_group)
        frame_form.setContentsMargins(12, 4, 12, 4)
        frame_form.setVerticalSpacing(8)
        frame_form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)

        # Frame resize in a horizontal layout
        size_widget = QWidget()
        size_layout = QHBoxLayout(size_widget)
        size_layout.setContentsMargins(0, 0, 0, 0)
        size_layout.setSpacing(8)

        size_layout.addWidget(firsts[2])
        self.width_spinbox = QSpinBox()
        self.width_spinbox.setRange(0, 7680)
        self.width_spinbox.setValue(0)
        self.width_spinbox.setSpecialValueText("Auto")
        size_layout.addWidget(self.width_spinbox, 1)

        size_layout.addWidget(seconds[2])
        self.height_spinbox = QSpinBox()
        self.height_spinbox.setRange(0, 4320)
        self.height_spinbox.setValue(0)
        self.height_spinbox.setSpecialValueText("Auto")
        size_layout.addWidget(self.height_spinbox, 1)

        size_widget.setToolTip(
            "Frame size in pixels. Auto follows the image's shape: with both on\n"
            "Auto the longer side is 1000 px; set one and the other follows."
        )
        frame_form.addRow(hint("Size"), size_widget)

        self.size_preset_combo = QComboBox()
        for text, height in SIZE_PRESETS:
            self.size_preset_combo.addItem(text, height)
        self.size_preset_combo.setToolTip(
            "Frame height in pixels; the width follows the image's shape"
        )
        self.size_preset_combo.activated.connect(self._apply_size_preset)
        frame_form.addRow(hint("Preset"), self.size_preset_combo)

        display_layout.addWidget(frame_group)

        # WCS Coordinates section
        wcs_group = QGroupBox("Coordinate system")
        wcs_form = QFormLayout(wcs_group)
        wcs_form.setContentsMargins(12, 4, 12, 4)
        wcs_form.setVerticalSpacing(8)

        self.coordinates_combo = QComboBox()
        for key in COORDINATES:
            self.coordinates_combo.addItem(COORDINATE_NAMES[key], key)
        self.coordinates_combo.setToolTip(
            "Show every frame in these coordinates, converting images that are\n"
            "in the other system as the main window's HPC / RA-Dec button does\n"
            "(rotated to solar north for helioprojective). Converted images are\n"
            "kept while this window is open, so each is converted once."
        )
        wcs_form.addRow(hint("Video in"), self.coordinates_combo)

        self.wcs_coords_check = QCheckBox("Show WCS coordinates in video")
        self.wcs_coords_check.setChecked(True)
        self.wcs_coords_check.setToolTip(
            "Display RA/Dec or Solar-X/Solar-Y coordinates instead of pixels"
        )
        wcs_form.addRow(hint(""), self.wcs_coords_check)

        self.wcs_info_label = QLabel("Axes are labelled in the video's coordinates")
        self.wcs_info_label.setObjectName("SecondaryText")
        wcs_form.addRow(hint(""), self.wcs_info_label)

        display_layout.addWidget(wcs_group)

        # Add preset buttons similar to main application
        presets_group = QGroupBox("Display presets")
        presets_layout = QGridLayout(presets_group)
        presets_layout.setContentsMargins(12, 4, 12, 4)
        presets_layout.setSpacing(8)

        # Auto range presets
        auto_minmax_btn = QPushButton("Auto min/max")
        auto_minmax_btn.clicked.connect(self.apply_auto_minmax)
        presets_layout.addWidget(auto_minmax_btn, 0, 0)

        auto_percentile_btn = QPushButton("Auto percentile (1–99%)")
        auto_percentile_btn.clicked.connect(self.apply_auto_percentile)
        presets_layout.addWidget(auto_percentile_btn, 0, 1)

        """auto_median_btn = QPushButton("Auto Median±3×RMS")
        auto_median_btn.clicked.connect(self.apply_auto_median_rms)
        presets_layout.addWidget(auto_median_btn, 1, 0)"""

        # AIA/HMI Presets
        aia_preset_btn = QPushButton("AIA 171Å preset")
        aia_preset_btn.clicked.connect(self.apply_aia_preset)
        presets_layout.addWidget(aia_preset_btn, 1, 0)

        hmi_preset_btn = QPushButton("HMI preset")
        hmi_preset_btn.clicked.connect(self.apply_hmi_preset)
        presets_layout.addWidget(hmi_preset_btn, 1, 1)

        display_layout.addWidget(presets_group)
        display_layout.addStretch()
        return display_scroll

    def toggle_range_mode(self, index):
        """Enable/disable controls based on the range mode selection"""
        # Update the explanation label
        if index == 0:  # Fixed Range
            """self.range_explanation_label.setText(
                "Fixed Range: Same min/max values used for all frames"
            )"""
            # Enable min/max spinboxes
            self.vmin_spinbox.setEnabled(True)
            self.vmax_spinbox.setEnabled(True)

        elif index == 1:  # Auto Per Frame
            """self.range_explanation_label.setText(
                "Auto Per Frame: Min/max calculated independently for each frame"
            )"""
            # Disable min/max spinboxes (they'll be updated for reference only)
            self.vmin_spinbox.setEnabled(False)
            self.vmax_spinbox.setEnabled(False)

        else:  # Global Auto
            """self.range_explanation_label.setText(
                "Global Auto: Min/max calculated once from all frames"
            )"""
            # Disable min/max spinboxes
            self.vmin_spinbox.setEnabled(False)
            self.vmax_spinbox.setEnabled(False)

        # The percentile range applies to the Auto modes only
        self.lower_percentile_spinbox.setEnabled(index != 0)
        self.upper_percentile_spinbox.setEnabled(index != 0)

        # Update preview with new settings
        self.schedule_preview()

    def apply_auto_minmax(self):
        """Apply Auto Min/Max preset to the display range"""
        if not self.reference_image:
            return

        # Min/max, excluding NaN values
        limits = self._reference_job(reference_range, "minmax")
        if limits is None:
            return
        vmin, vmax = limits

        # Update spinboxes
        self.range_mode_combo.setCurrentIndex(0)  # Switch to fixed range
        self.vmin_spinbox.setValue(vmin)
        self.vmax_spinbox.setValue(vmax)

        # Update preview
        self.schedule_preview()

    def apply_auto_percentile(self):
        """Apply Auto Percentile preset to the display range"""
        if not self.reference_image:
            return

        # 1st and 99th percentiles
        limits = self._reference_job(reference_range, "p1_99")
        if limits is None:
            return
        vmin, vmax = limits

        # Update spinboxes
        self.range_mode_combo.setCurrentIndex(0)  # Switch to fixed range
        self.vmin_spinbox.setValue(vmin)
        self.vmax_spinbox.setValue(vmax)

        # Update preview
        self.schedule_preview()

    def apply_auto_median_rms(self):
        """Apply Auto Median ± 3×RMS preset to the display range"""
        if not self.reference_image:
            return

        # Median ± 3×RMS
        limits = self._reference_job(reference_range, "median_rms")
        if limits is None:
            return
        vmin, vmax = limits

        # Update spinboxes
        self.range_mode_combo.setCurrentIndex(0)  # Switch to fixed range
        self.vmin_spinbox.setValue(vmin)
        self.vmax_spinbox.setValue(vmax)

        # Update preview
        self.schedule_preview()

    def apply_aia_preset(self):
        """Apply AIA 171Å preset to the display"""
        # Set colormap to SDO-AIA 171
        idx = self.colormap_combo.findText("sdoaia171")
        if idx >= 0:
            self.colormap_combo.setCurrentIndex(idx)
        else:
            # Fallback to similar colormap
            idx = self.colormap_combo.findText("hot")
            if idx >= 0:
                self.colormap_combo.setCurrentIndex(idx)

        # Set stretch to log
        idx = self.stretch_combo.findText("Log")
        if idx >= 0:
            self.stretch_combo.setCurrentIndex(idx)

        # Update preview
        self.schedule_preview()

    def apply_hmi_preset(self):
        """Apply HMI preset to the display"""
        # Set colormap to gray for HMI
        idx = self.colormap_combo.findText("gray")
        if idx >= 0:
            self.colormap_combo.setCurrentIndex(idx)

        # Set stretch to linear
        idx = self.stretch_combo.findText("Linear")
        if idx >= 0:
            self.stretch_combo.setCurrentIndex(idx)

        # Update preview
        self.schedule_preview()

    def update_gamma_controls(self):
        """Enable/disable gamma controls based on the selected stretch type"""
        stretch = self.stretch_combo.currentText().lower()
        enable_gamma = stretch == "power"

        self.gamma_spinbox.setEnabled(enable_gamma)

    def _reference_job(self, job, *args):
        """``job(path, options, *args)`` (a function of creator) on the
        reference (previewed) image, in the worker process; None (and a
        message) if it can't be read, or was cancelled."""
        from ..coordinates import ConversionError

        path = self.reference_image
        if self.remote is not None:
            # On the server: its local copy (fetched now if need be)
            local = self._fetch_now([path], "the image")
            if not local:
                return None
            path = local[path]
        try:
            return run_in_background(
                self,
                f"Reading {os.path.basename(path)}…",
                job,
                path,
                self._video_options(),
                *args,
            )
        except ConversionError as e:
            QMessageBox.warning(self, "Cannot convert", str(e))
        except ValueError as e:
            QMessageBox.warning(self, "Could not read the image", str(e))
        except Cancelled:
            self.preview_panel.show_idle("Cancelled")
        return None
