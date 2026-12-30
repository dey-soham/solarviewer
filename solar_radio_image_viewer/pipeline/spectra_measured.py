"""
What was measured last in the dynamic spectrum viewer, a block of the panel at the
right: a burst's drift with the speed of its source and the height it is at, or
the point that profiles were taken at; to read, to copy and to save.
"""

import csv
import math
import os

import numpy as np
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication, QGridLayout, QHBoxLayout, QLabel, QPushButton, QWidget

from ..processing.plasma import drift_rate, emission_height, speed_text
from ..ui.controls import Section
from ..ui.messages import not_saved, toast
from ..ui.styles import SPACE_M, SPACE_S, SPACE_XS
from ..ui.value_rows import true_minus
from ..utils.whole_files import whole_file
from .spectra_common import NAMES, clock, digits_apart, file_stem, utc, value_text
from .spectrum_canvas import frequency_text

MODEL = "Newkirk"
# The values of a drift: (its key, its name here, more on it)
DRIFT_ROWS = (
    ("Start", "Start", ""),
    ("End", "End", ""),
    ("Δt", "Lasts", ""),
    ("Δf", "Drifts by", "How far down the burst has come in frequency (minus), or up"),
    ("Drift", "Drift rate", "How fast its frequency changes. Minus: down, as the source moves out from the Sun"),
    ("Fundamental", "Speed (F)", "How fast the source moves out from the Sun if it radiates at the plasma frequency "
                                 f"(fundamental emission), in {MODEL}'s model of the corona's density"),
    ("Harmonic", "Speed (H)", "How fast the source moves out from the Sun if it radiates at twice the plasma frequency "
                              f"(harmonic emission), in {MODEL}'s model of the corona's density"),
    ("Height", "Height (F)", "Where the source is at the start and at the end, in solar radii from the Sun's centre, "
                             f"for fundamental emission in {MODEL}'s model"),
    ("Height, harmonic", "Height (H)", "The same for harmonic emission"),
)
PROFILE_ROWS = (("At", "Time", ""), ("Frequency", "Frequency", ""), ("Value", "Intensity", ""))
NOTHING = "Take Drift or Profile at the left: how fast a burst drifts, or its light curve and spectrum."
OF_THE_MODEL = f"F: fundamental, H: harmonic emission, in {MODEL}'s model of the corona."


def height_text(ends):
    """The heights at the start and the end, in solar radii."""
    if None in ends:
        return "outside the model"
    return " to ".join(f"{height:.2f}" for height in ends) + " R☉"


class _Values(QWidget):
    """Names and what they are, in two columns; the values can be selected."""

    def __init__(self, rows):
        super().__init__()
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(SPACE_M)
        grid.setVerticalSpacing(SPACE_XS)
        grid.setColumnMinimumWidth(0, NAMES)  # (in line with the fields over them and the pointer's values)
        grid.setColumnStretch(1, 1)
        self.names, self.values = {}, {}
        for row, (key, name, tip) in enumerate(rows):
            label, value = QLabel(name), QLabel()
            label.setObjectName("Label")
            value.setTextInteractionFlags(Qt.TextSelectableByMouse)
            value.setTextFormat(Qt.PlainText)
            value.setWordWrap(True)  # (or a long one would be wider than the panel)
            for column, part in enumerate((label, value)):
                part.setToolTip(tip)
                grid.addWidget(part, row, column)
            self.names[key], self.values[key] = label, value


class SpectraMeasuredMixin:
    """The block Measured of :class:`MainWindow`.

    Host attributes/methods used:

    ``_ask_save_path``, ``_freq_axis``, ``_image_time``, ``_refresh_card``,
    ``_time_axis``, ``_unit_shown``, ``_unpin_image_time``, ``_update_usable``,
    ``canvas``, ``current_filename``, ``sideScroll``
    """

    def _measured_section(self):
        self.measuredSection = section = Section("Measured", aside="")
        self._nothing_measured = QLabel(NOTHING)
        self._nothing_measured.setObjectName("Hint")
        self._nothing_measured.setWordWrap(True)
        section.body.addWidget(self._nothing_measured)
        drift, profile = _Values(DRIFT_ROWS), _Values(PROFILE_ROWS)
        self.driftPanel, self.driftValues = drift, drift.values
        self.profilePanel, self.profileValues = profile, profile.values
        self._of_the_model = QLabel(OF_THE_MODEL)
        self._of_the_model.setObjectName("Hint")
        self._of_the_model.setWordWrap(True)
        for part in (drift, profile, self._of_the_model):
            section.body.addWidget(part)

        self._measured_deeds = QWidget()
        deeds = QHBoxLayout(self._measured_deeds)
        deeds.setContentsMargins(0, 0, 0, 0)
        deeds.setSpacing(SPACE_S)
        for text, does, tip in (
            ("Show curves", self._show_curves, "The window with the light curve and the spectrum"),
            ("Copy", self._copy_measured, "Copy the measurement as text, with its dates"),
            ("Save…", self._save_measured, "Save the measurement as a table (CSV), with its dates"),
        ):
            button = QPushButton(text)
            button.setAutoDefault(False)
            button.setToolTip(tip)
            button.clicked.connect(lambda _=False, does=does: does())
            deeds.addWidget(button)
        self.showCurvesBtn = deeds.itemAt(0).widget()
        deeds.addStretch()
        section.body.addWidget(self._measured_deeds)

        self._drift_text = ""  # what Copy copies of a drift
        self._drift_rate = ""  # as the tool's card says it
        self._drift_table = {}  # what Save… saves of it
        self._measured = None  # "Drift" or "Profile"
        self._show_measured(None)
        return section

    def _show_measured(self, what):
        self._measured = what
        self.measuredSection.set_aside({"Drift": "Drift", "Profile": "Profile"}.get(what, ""))
        self._nothing_measured.setVisible(what is None)
        for part in (self.driftPanel, self._of_the_model):
            part.setVisible(what == "Drift")
        for part in (self.profilePanel, self.showCurvesBtn):
            part.setVisible(what == "Profile")
        self._measured_deeds.setVisible(what is not None)

    # -------------------------------------------------------------- the drift
    def onDriftMeasured(self, t1, f1, t2, f2):
        """A burst's beginning and end were clicked: its drift, and the speed and
        the height of its source in Newkirk's model."""
        if t1 == t2:  # (straight down: that is no rate, and no speed)
            self.canvas.forget_drift()
            self._refresh_card()
            self.statusBar().showMessage("Both ends are at the same time. Zoom in, and the burst has a slope to measure", 8000)
            return
        if t2 < t1:  # (clicked the other way round)
            t1, f1, t2, f2 = t2, f2, t1, f1
        d = drift_rate(t1, f1, t2, f2)
        # (in kHz where MHz would read as zero: the low-frequency receivers)
        df, rate = d["df"], d["rate"]
        span = f"{df * 1000:.3g} kHz" if abs(df) < 0.1 else f"{df:.2f} MHz"
        drift = f"{rate * 1000:.3g} kHz/s" if abs(rate) < 0.01 else f"{rate:.3f} MHz/s"
        digits, places = digits_apart(self._time_axis), digits_apart(self._freq_axis)
        heights = {harmonic: [emission_height(f, harmonic) for f in (f1, f2)] for harmonic in (1, 2)}
        shown = {
            "Start": f"{clock(t1, digits)}  {frequency_text(f1, places)}",
            "End": f"{clock(t2, digits)}  {frequency_text(f2, places)}",
            "Δt": f"{d['dt']:.{digits}f} s", "Δf": span, "Drift": drift,
            "Fundamental": speed_text(d["v_f"]), "Harmonic": speed_text(d["v_h"]),
            "Height": height_text(heights[1]), "Height, harmonic": height_text(heights[2]),
        }
        for name, text in shown.items():
            self.driftValues[name].setText(true_minus(text))
        self._drift_rate = true_minus(drift)
        self._drift_text = "\n".join((
            f"Drift rate in {os.path.basename(self.current_filename)}",
            f"Start\t{utc(t1, 3).isoformat(timespec='milliseconds')} UTC\t{frequency_text(f1)}",
            f"End\t{utc(t2, 3).isoformat(timespec='milliseconds')} UTC\t{frequency_text(f2)}",
            f"Drift\t{drift}",
            f"Speed, fundamental ({MODEL})\t{speed_text(d['v_f'])}",
            f"Speed, harmonic ({MODEL})\t{speed_text(d['v_h'])}",
            f"Height, fundamental ({MODEL})\t{shown['Height']}",
            f"Height, harmonic ({MODEL})\t{shown['Height, harmonic']}",
        ))

        def number(value, digits):
            return "" if value is None or not np.isfinite(value) else f"{value:.{digits}f}"

        # (a slow one, of kHz/s or Hz/s, has its digits further behind the point)
        further = -math.floor(math.log10(abs(rate))) if 0 < abs(rate) < 1 else 0
        self._drift_table = {
            "file": os.path.basename(self.current_filename),
            "start_utc": utc(t1, 3).isoformat(timespec="milliseconds"), "start_mhz": number(f1, 6),
            "end_utc": utc(t2, 3).isoformat(timespec="milliseconds"), "end_mhz": number(f2, 6),
            "drift_mhz_per_s": number(rate, 6 + further), "model": MODEL,
            "speed_fundamental_km_s": number(d["v_f"], 1), "speed_harmonic_km_s": number(d["v_h"], 1),
            "start_height_fundamental_rsun": number(heights[1][0], 4), "end_height_fundamental_rsun": number(heights[1][1], 4),
            "start_height_harmonic_rsun": number(heights[2][0], 4), "end_height_harmonic_rsun": number(heights[2][1], 4),
        }
        self._measured_now("Drift")

    # ----------------------------------------------------------- the profiles
    def onProfileTaken(self, ti, fi):
        """Profiles were taken through sample (``ti``, ``fi``) of what is shown."""
        self._write_point(ti, fi)
        self._measured_now("Profile")

    def _renew_point(self):
        """Other values are drawn: the intensity at the point is that of these."""
        sample = self.canvas.profile_sample() if self._measured == "Profile" else None
        if sample is not None:
            self._write_point(*sample)

    def _write_point(self, ti, fi):
        when, frequency = self.canvas._sample_labels(ti, fi)
        value = self.canvas._data[ti, fi]
        self.profileValues["At"].setText(when if self._time_axis is None else f"{when} UTC")
        self.profileValues["Frequency"].setText(frequency)
        self.profileValues["Value"].setText(
            f"{value_text(value)} {self._unit_shown()}".rstrip() if np.isfinite(value) else "none"
        )

    def _show_curves(self):
        self.canvas.raise_profiles()

    def _profile_text(self):
        said = {key: value.text().replace("\N{MINUS SIGN}", "-") for key, value in self.profileValues.items()}  # (for a program)
        return "\n".join((
            f"Point in {os.path.basename(self.current_filename)}", *(f"{name}\t{said[key]}" for key, name, _tip in PROFILE_ROWS),
        ))

    # ------------------------------------------------------------------ both
    def _measured_now(self, what):
        self._show_measured(what)
        self._refresh_card()
        self._update_usable()
        self.sideScroll.bring(self.measuredSection)

    def _copy_measured(self):
        QApplication.clipboard().setText(self._drift_text if self._measured == "Drift" else self._profile_text())
        toast(self, "Measurement copied")

    def _save_measured(self):
        """The drift as a table of one row; of a profile the curve, as its window
        saves it."""
        if self._measured == "Profile":
            curves = self.canvas.raise_profiles()
            if curves is None:
                self.statusBar().showMessage("The point is not in the part of the file that is shown", 5000)
            else:
                curves.save_numbers()
            return
        path = self._ask_save_path(
            self, "Save the drift", "_drift.csv", "CSV (*.csv)", stem=file_stem(self.current_filename)
        )
        if not path:
            return
        try:
            with whole_file(path) as unfinished, open(unfinished, "w", newline="") as file:
                table = csv.DictWriter(file, self._drift_table)
                table.writeheader()
                table.writerow(self._drift_table)
        except OSError as e:
            not_saved(self, path, e, self._save_measured)
            return
        toast(self, "Drift saved", path=path)

    def _forget_measurements(self):
        """Another spectrum is coming: nothing measured, and no time held."""
        self.canvas.forget_drift()
        self.canvas.forget_profiles()
        self._drift_text = self._drift_rate = ""
        for value in self.driftValues.values():
            value.setText("")
        self._show_measured(None)
        self._image_time = None
        self._unpin_image_time()
