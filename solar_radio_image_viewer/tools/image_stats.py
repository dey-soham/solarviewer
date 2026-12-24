"""
Whole-image statistics and the RMS box settings dialog.
"""

import numpy as np
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QIntValidator
from PyQt5.QtWidgets import (
    QDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QSlider,
)

from ..dialogs.form import field_label, form_block, readable_number
from ..processing.regions import STATISTICS, statistics
from ..processing.rms import noise_box
from ..ui.busy import busy
from ..ui.geometry import fit_width_to_text
from ..ui.styles import SPACE_L, set_hand_cursor
from ..ui.widgets import button_bar, dialog_layout


# What is listed of an image: of the whole of it, then of its RMS box and of
# its peaks over the noise there
IMAGE_STATISTICS = STATISTICS + ("Box RMS", "Box mean", "Pos. DR", "Neg. DR")
IMAGE_STATISTICS_TIPS = {
    "RMS": "RMS of the whole image",
    "Box RMS": "The noise: the RMS inside the RMS box",
    "Box mean": "Mean inside the RMS box",
    "Pos. DR": "Positive dynamic range: Max / Box RMS",
    "Neg. DR": "Negative dynamic range: Min / Box RMS",
}


class ImageStatsMixin:
    """Whole-image statistics table and the RMS box dialog.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``contour_layers``, ``current_image_data``, ``current_rms_box``,
    ``image_info_label``, ``image_stats_table``, ``imagename``,
    ``on_visualization_changed``, ``show_image_summary``,
    ``show_status_message``
    """

    _rms_dialog = None  # the open RMS box dialog

    def show_image_stats(self):
        """Show the image's statistics, and the noise in its RMS box."""
        data = self.current_image_data
        if data is None:
            return
        found, measured = statistics(data)
        box, note = noise_box(data, self.current_rms_box)
        inside = statistics(data[box[0] : box[1], box[2] : box[3]] if box is not None else ())[0]
        rms = inside["RMS"]
        # The dynamic range needs a noise level: not on a blank or uniform
        # zero image, and not one lost in the rounding of the brightest value
        # (relative, so that images in tiny units, MSB ~1e-10, keep theirs)
        has_noise = rms > 1e-12 * max(abs(found["Max"]), abs(found["Min"]))
        found.update({
            "Box RMS": rms,
            "Box mean": inside["Mean"],
            "Pos. DR": found["Max"] / rms if has_noise else np.nan,
            "Neg. DR": found["Min"] / rms if has_noise else np.nan,
        })
        for row, name in enumerate(IMAGE_STATISTICS):
            self.image_stats_table.item(row, 1).setText(readable_number(found[name], 6))
        self.image_stats_table.show()  # (hidden until there is an image)

        width, height = data.shape
        shown = box or self.current_rms_box
        size = f"{width}×{height} px"
        share = f"RMS box {100 * (shown[1] - shown[0]) * (shown[3] - shown[2]) / data.size:.1f}%"
        blank = data.size - measured
        self.image_info_label.setText(
            size + (f", {blank:,} blank" if blank else "") + f" · {share}" + (f" ({note})" if note else "")
        )
        self.show_image_summary(f"{size} · {share}", found)

    def show_rms_box_dialog(self):
        """Show a dialog for configuring the RMS box settings"""
        # One at a time: its fields are kept on the tab
        if self._rms_dialog is not None:
            self._rms_dialog.raise_()
            self._rms_dialog.activateWindow()
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("RMS box settings")
        set_hand_cursor(dialog)

        # Create layout
        layout = dialog_layout(dialog)

        # Add a description label
        description = QLabel(
            "The region the RMS is measured in, for the dynamic range and the "
            "thresholds of derived Stokes. Applies to this image and later Stokes choices."
        )
        description.setWordWrap(True)
        description.setObjectName("Hint")
        layout.addWidget(description)

        # Create grid layout for RMS box inputs
        rms_grid = form_block(layout)
        rms_grid.setColumnStretch(1, 0)

        # Create input fields for RMS box coordinates
        self.dialog_rms_x1_entry = QLineEdit(str(self.current_rms_box[0]))
        self.dialog_rms_x2_entry = QLineEdit(str(self.current_rms_box[1]))
        self.dialog_rms_y1_entry = QLineEdit(str(self.current_rms_box[2]))
        self.dialog_rms_y2_entry = QLineEdit(str(self.current_rms_box[3]))

        # Add validators to ensure values are numeric
        max_val = 9999
        if hasattr(self, "current_image_data") and self.current_image_data is not None:
            height, width = self.current_image_data.shape
            self.dialog_rms_x1_entry.setValidator(QIntValidator(0, height - 1))
            self.dialog_rms_x2_entry.setValidator(QIntValidator(1, height))
            self.dialog_rms_y1_entry.setValidator(QIntValidator(0, width - 1))
            self.dialog_rms_y2_entry.setValidator(QIntValidator(1, width))
        else:
            self.dialog_rms_x1_entry.setValidator(QIntValidator(0, max_val))
            self.dialog_rms_x2_entry.setValidator(QIntValidator(1, max_val))
            self.dialog_rms_y1_entry.setValidator(QIntValidator(0, max_val))
            self.dialog_rms_y2_entry.setValidator(QIntValidator(1, max_val))

        # Create sliders for RMS box coordinates
        self.dialog_rms_x1_slider = QSlider(Qt.Horizontal)
        self.dialog_rms_x2_slider = QSlider(Qt.Horizontal)
        self.dialog_rms_y1_slider = QSlider(Qt.Horizontal)
        self.dialog_rms_y2_slider = QSlider(Qt.Horizontal)
        # Configure sliders
        if hasattr(self, "current_image_data") and self.current_image_data is not None:
            height, width = self.current_image_data.shape
            self.dialog_rms_x1_slider.setMaximum(height - 1)
            self.dialog_rms_x2_slider.setMaximum(height)
            self.dialog_rms_y1_slider.setMaximum(width - 1)
            self.dialog_rms_y2_slider.setMaximum(width)
        else:
            self.dialog_rms_x1_slider.setMaximum(max_val)
            self.dialog_rms_x2_slider.setMaximum(max_val)
            self.dialog_rms_y1_slider.setMaximum(max_val)
            self.dialog_rms_y2_slider.setMaximum(max_val)

        self.dialog_rms_x1_slider.setMinimum(0)
        self.dialog_rms_x2_slider.setMinimum(1)
        self.dialog_rms_y1_slider.setMinimum(0)
        self.dialog_rms_y2_slider.setMinimum(1)

        self.dialog_rms_x1_slider.setValue(self.current_rms_box[0])
        self.dialog_rms_x2_slider.setValue(self.current_rms_box[1])
        self.dialog_rms_y1_slider.setValue(self.current_rms_box[2])
        self.dialog_rms_y2_slider.setValue(self.current_rms_box[3])

        # Connect slider signals
        self.dialog_rms_x1_slider.valueChanged.connect(
            lambda v: self.dialog_rms_x1_entry.setText(str(v))
        )
        self.dialog_rms_x2_slider.valueChanged.connect(
            lambda v: self.dialog_rms_x2_entry.setText(str(v))
        )
        self.dialog_rms_y1_slider.valueChanged.connect(
            lambda v: self.dialog_rms_y1_entry.setText(str(v))
        )
        self.dialog_rms_y2_slider.valueChanged.connect(
            lambda v: self.dialog_rms_y2_entry.setText(str(v))
        )

        # Connect text entry signals
        self.dialog_rms_x1_entry.textChanged.connect(self.update_dialog_rms_box)
        self.dialog_rms_x2_entry.textChanged.connect(self.update_dialog_rms_box)
        self.dialog_rms_y1_entry.textChanged.connect(self.update_dialog_rms_box)
        self.dialog_rms_y2_entry.textChanged.connect(self.update_dialog_rms_box)

        # The fields as wide as a pixel index, the sliders taking the rest,
        # never shrunk to a dot
        for entry, slider in (
            (self.dialog_rms_x1_entry, self.dialog_rms_x1_slider),
            (self.dialog_rms_x2_entry, self.dialog_rms_x2_slider),
            (self.dialog_rms_y1_entry, self.dialog_rms_y1_slider),
            (self.dialog_rms_y2_entry, self.dialog_rms_y2_slider),
        ):
            fit_width_to_text(entry, "000000")
            slider.setMinimumWidth(entry.width() * 2)

        # Add widgets to grid layout
        rms_grid.addWidget(field_label("X1"), 0, 0)
        rms_grid.addWidget(self.dialog_rms_x1_entry, 0, 1)
        rms_grid.addWidget(self.dialog_rms_x1_slider, 0, 2)

        rms_grid.addWidget(field_label("X2"), 1, 0)
        rms_grid.addWidget(self.dialog_rms_x2_entry, 1, 1)
        rms_grid.addWidget(self.dialog_rms_x2_slider, 1, 2)

        rms_grid.addWidget(field_label("Y1"), 2, 0)
        rms_grid.addWidget(self.dialog_rms_y1_entry, 2, 1)
        rms_grid.addWidget(self.dialog_rms_y1_slider, 2, 2)

        rms_grid.addWidget(field_label("Y2"), 3, 0)
        rms_grid.addWidget(self.dialog_rms_y2_entry, 3, 1)
        rms_grid.addWidget(self.dialog_rms_y2_slider, 3, 2)

        # Set column stretching to make sliders take most of the space
        rms_grid.setColumnStretch(2, 1)

        # Add buttons
        def on_apply():
            try:
                self.apply_dialog_rms_box(dialog)
            except RuntimeError:
                QMessageBox.warning(
                    dialog, "Error", "The target tab is no longer available."
                )
                dialog.close()

        button_box, _ = button_bar(primary=("Apply", on_apply), secondary=("Cancel", dialog.close))
        layout.addWidget(button_box)
        # No smaller than its rows: the description wraps to their width and
        # keeps the height it needs there, the fields their spacing
        description.setMinimumWidth(layout.sizeHint().width() - 2 * SPACE_L)
        dialog.setMinimumSize(dialog.sizeHint())

        # Show the dialog as non-modal
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        self._rms_dialog = dialog
        dialog.destroyed.connect(lambda: setattr(self, "_rms_dialog", None))
        dialog.show()

    def update_dialog_rms_box(self):
        """Update RMS box sliders in the dialog when text entries change"""
        try:
            x1 = int(self.dialog_rms_x1_entry.text())
            x2 = int(self.dialog_rms_x2_entry.text())
            y1 = int(self.dialog_rms_y1_entry.text())
            y2 = int(self.dialog_rms_y2_entry.text())

            # Update sliders without triggering signals
            self.dialog_rms_x1_slider.blockSignals(True)
            self.dialog_rms_x2_slider.blockSignals(True)
            self.dialog_rms_y1_slider.blockSignals(True)
            self.dialog_rms_y2_slider.blockSignals(True)

            self.dialog_rms_x1_slider.setValue(x1)
            self.dialog_rms_x2_slider.setValue(x2)
            self.dialog_rms_y1_slider.setValue(y1)
            self.dialog_rms_y2_slider.setValue(y2)

            self.dialog_rms_x1_slider.blockSignals(False)
            self.dialog_rms_x2_slider.blockSignals(False)
            self.dialog_rms_y1_slider.blockSignals(False)
            self.dialog_rms_y2_slider.blockSignals(False)
        except ValueError:
            pass  # Ignore invalid input

    def _set_rms_box(self, box):
        self.current_rms_box = box
        # The RMS box of contours from this image as well
        for layer in self.contour_layers:
            if layer["source"] == "same":
                layer["rms_box"] = tuple(box)

    def apply_dialog_rms_box(self, dialog):
        """Apply the RMS box settings from the dialog and close it"""
        # Early return if no valid image is loaded or if it's the splash image
        is_splash = (
            hasattr(self, "imagename")
            and self.imagename
            and self.imagename.endswith("splash.fits")
        )
        if self.current_image_data is None or is_splash:
            QMessageBox.warning(
                self,
                "No image loaded",
                "Please load an image before changing RMS box settings.",
            )
            dialog.reject()
            return
        try:
            x1 = int(self.dialog_rms_x1_entry.text())
            x2 = int(self.dialog_rms_x2_entry.text())
            y1 = int(self.dialog_rms_y1_entry.text())
            y2 = int(self.dialog_rms_y2_entry.text())

            # Ensure x1 < x2 and y1 < y2
            if x1 >= x2 or y1 >= y2:
                QMessageBox.warning(
                    self, "Invalid RMS box", "Please ensure that X1 < X2 and Y1 < Y2."
                )
                return

            # Ensure values are within image bounds
            if self.current_image_data is not None:
                height, width = self.current_image_data.shape
                if x2 > height or y2 > width:
                    QMessageBox.warning(
                        self,
                        "Invalid RMS box",
                        f"RMS box exceeds image dimensions ({height}x{width}).",
                    )
                    return

            # The form is done with: close it before the work, not after
            dialog.accept()

            previous = list(self.current_rms_box)
            self._set_rms_box([x1, x2, y1, y2])
            self.show_status_message(
                f"Updating RMS box to [{x1}:{x2}, {y1}:{y2}] and recalculating…"
            )

            # Reload the current image with the new RMS box: this recalculates
            # RMS for all Stokes parameters. None if the user cancelled
            with busy("Recalculating with the new RMS box…", self):
                shown = self.on_visualization_changed()
            if shown:
                self.show_status_message(f"RMS box updated to [{x1}:{x2}, {y1}:{y2}]")
            else:
                self._set_rms_box(previous)
                self.show_image_stats()
                if shown is None:
                    self.show_status_message("RMS box change cancelled")
        except ValueError:
            QMessageBox.warning(
                self,
                "Invalid input",
                "Please enter valid integer values for the RMS box coordinates.",
            )
