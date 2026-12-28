"""
Whole-image statistics and the RMS box settings dialog.
"""

import numpy as np

from ..dialogs.form import readable_number
from ..processing.contour_layers import forget_loaded
from ..processing.regions import STATISTICS, statistics
from ..processing.rms import noise_box
from ..processing.stokes import uses_rms
from ..ui.busy import busy
from ..ui.errors import say_image_needed
from .roi_stats import pixels_left_out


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

    ``_downsample``, ``contour_layers``, ``current_image_data``,
    ``current_rms_box``, ``difference_title``, ``downsample_status``,
    ``image_info_label``,
    ``image_stats_table``, ``image_summary_meta``, ``on_visualization_changed``,
    ``plane_shown``, ``settings_window``, ``settings_windows``,
    ``show_image_summary``, ``show_status_message``
    """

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
        self.image_statistics = found
        for row, name in enumerate(IMAGE_STATISTICS):
            self.image_stats_table.item(row, 1).setText(readable_number(found[name], 6))
        self.image_stats_table.show()  # (hidden until there is an image)

        width, height = data.shape
        shown = box or self.current_rms_box
        size = f"{width:,} × {height:,} px"
        x1, x2, y1, y2 = shown
        part = f"{100 * (x2 - x1) * (y2 - y1) / data.size:.1f}%"
        share = f"RMS box {part}"
        tip = (
            f"The noise is measured in the RMS box, {part} of the image: "
            f"X {x1} to {x2}, Y {y1} to {y2}.\nRMS box… in the Display tab shows it on the image."
        )
        blank = data.size - measured
        what = [self.plane_shown().label, self.difference_title()]  # (of a cube, of a difference)
        self.image_info_label.setText(
            "".join(f"{line}\n" for line in what if line)
            + size
            + pixels_left_out(self)
            + (f", {blank:,} blank" if blank else "")
            + f" · {share}"
            + (f" ({note})" if note else "")
        )
        self.show_image_summary(f"{size} · {share}", found)
        for label in (self.image_info_label, self.image_summary_meta):
            label.setToolTip(tip)
        self.downsample_status.setText("preview" if (getattr(self, "_downsample", 1) or 1) > 1 else "")
        window = self.settings_windows.get("RMS box")
        if window is not None:
            window.show_image()

    def show_rms_box_dialog(self):
        """The window for the RMS box, beside the image."""
        from ..dialogs.rms_box import RmsBoxDialog

        if self.current_image_data is None:
            say_image_needed(self)
            return
        self.settings_window("RMS box", lambda: RmsBoxDialog(self))

    def set_rms_box(self, box):
        """Measure the noise in ``box`` = (x1, x2, y1, y2), and work out again
        what rests on it. The box is as it was if the user cancels."""
        previous = list(self.current_rms_box)
        if list(box) == previous:
            return
        self._take_rms_box(box)
        with busy("Measuring with the new RMS box…", self):
            shown = self.on_visualization_changed()
        if shown:
            x1, x2, y1, y2 = box
            self.show_status_message(f"RMS box set to X {x1} to {x2}, Y {y1} to {y2}")
        else:
            self._take_rms_box(previous)
            self.show_image_stats()
            if shown is None:
                self.show_status_message("Cancelled: the RMS box is as it was")

    def _take_rms_box(self, box):
        """``box`` is the image's RMS box, and that of its contours: those
        with a threshold over the noise are read again when next drawn."""
        self.current_rms_box = list(box)
        for layer in self.contour_layers:
            if (
                layer["source"] == "same"
                and layer.get("use_default_rms_region", True)
                and uses_rms(layer["stokes"])
            ):
                forget_loaded(layer)
