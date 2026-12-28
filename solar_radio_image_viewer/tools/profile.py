"""
Profile cut tool for SolarViewer.
"""

import csv
import logging
import math
import os

import numpy as np
from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.figure import Figure
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QButtonGroup,
    QDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QRadioButton,
)

from ..dialogs.form import canvas_ground, field_label, form_block, name_in_title, readable_number, stat_row
from ..processing.fits_io import image_stem
from ..processing.line_cut import Line, values_at
from ..processing.plot_style import scaled_unit_of
from ..processing.stokes import product_unit
from ..shape_annotations import pixel_scales_deg
from ..ui.busy import busy
from ..ui.errors import say_image_needed, show_error
from ..ui.geometry import fit_to_screen
from ..ui.plot_theme import follow_theme
from ..ui.saving import ask_save_path
from ..ui.styles import FONT_CAPTION, set_hand_cursor, themed
from ..ui.widgets import DecimalSpinBox, button_bar, dialog_layout, segmented
from ..utils.whole_files import whole_file
from .measuring import GIVEN_UP, point_text, take_off
from .preview import contrast_colors, halo, measure_preview

logger = logging.getLogger(__name__)


def values_along(data, x1, y1, x2, y2):
    """The values of the image ``data`` [x, y] along the line from (x1, y1)
    to (x2, y2), in pixels: (xs, ys, values) at points a pixel or less
    apart, both ends included, each interpolated linearly between the
    middles of the pixels round it. NaN off the image, and beside a blank."""
    line = Line([(x1, y1), (x2, y2)])
    return line.x, line.y, values_at(data, line.x, line.y)


def full_width(distances, values):
    """The one clear peak of a cut: (the level halfway between the lowest
    and the highest value, the distances at which the cut crosses it on
    either side). ValueError says why there is none."""
    lowest, highest = np.nanmin(values), np.nanmax(values)
    peak = int(np.nanargmax(values))
    if highest - lowest < 0.2 * abs(lowest):
        raise ValueError("the peak does not stand out enough")
    if peak < len(values) * 0.05 or peak > len(values) * 0.95:
        raise ValueError("the peak is too close to an end")
    half = (highest + lowest) / 2
    crossings = np.count_nonzero(np.diff((values > half).astype(int)))
    if crossings != 2:
        raise ValueError(f"no single peak ({crossings} crossings of the half level)")
    # A peak falls off on both sides: a side that rises more often than it
    # falls is not one
    for side in (values[:peak], values[peak:][::-1]):
        if len(side) > 3 and np.count_nonzero(np.diff(side) < 0) > (len(side) - 1) * 0.5:
            raise ValueError("the values do not fall off from the peak")

    def crossing(outside, inside):
        """Where the line between two neighbouring points is at the half level."""
        if np.isnan(values[outside]):
            raise ValueError("the peak runs into blank pixels")
        part = (half - values[outside]) / (values[inside] - values[outside])
        return distances[outside] + part * (distances[inside] - distances[outside])

    left = np.flatnonzero(~(values[:peak] > half))[-1]
    right = peak + np.flatnonzero(~(values[peak:] > half))[0]
    return half, crossing(left, left + 1), crossing(right, right - 1)


class ProfileMixin:
    """Profile cuts (along a line or through a point) and their plot.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``canvas``, ``current_image_data``, ``current_wcs``, ``imagename``,
    ``_measured_image``, ``profile_action``, ``refresh_tool_card``, ``region_mode``,
    ``region_tool_changed``, ``set_region_mode``, ``share_tool``,
    ``show_status_message``, ``shown_name``, ``shown_suffix``,
    ``shown_title``, ``stokes_combo``,
    ``value_unit``, MeasuringMixin and RulerMixin's ``_distance_text``

    ``_profile_start`` is the first click of a line, ``{"x", "y"}``, until
    the second; ``_profile_cut`` the cut on the image, ``{"x1", "y1", "x2",
    "y2", "radial", "plotted"}``, chosen in ``_profile_dialog`` until it is
    plotted; ``_profile_marks`` what is drawn of either.
    """

    def _toggle_profile_mode(self, checked):
        """Toggle profile mode for profile cuts"""
        self._profile_mode = checked
        self.region_tool_changed()  # (the regions are left be while measuring)
        if not checked:
            self._disconnect_profile()
            self._clear_profile()
            self.show_status_message("Profile off")
            return
        self.canvas.setCursor(Qt.CrossCursor)
        page = getattr(self, "page", None)
        if page is not None and page.sharing_tool:
            self._activate_profile_mode()  # (chosen in another pane, in its way)
        else:
            self._show_profile_mode_dialog()

    def _show_profile_mode_dialog(self):
        """Show dialog to select profile method"""
        dialog = QDialog(self)
        dialog.setWindowTitle("Profile cut method")
        set_hand_cursor(dialog)
        layout = dialog_layout(dialog)

        # Radio buttons for method selection
        btn_group = QButtonGroup(dialog)

        line_radio = QRadioButton("Line: click its two ends")
        line_radio.setToolTip("Shift keeps it along a row or a column of the image")
        line_radio.setChecked(self._profile_method == "line")
        btn_group.addButton(line_radio)
        layout.addWidget(line_radio)

        radial_radio = QRadioButton("Radial: click its centre, then set its angle and length")
        radial_radio.setToolTip("The cut runs both ways from the centre")
        radial_radio.setChecked(self._profile_method == "radial")
        btn_group.addButton(radial_radio)
        layout.addWidget(radial_radio)

        def on_ok():
            self._profile_method = "line" if line_radio.isChecked() else "radial"
            dialog.accept()
            self._activate_profile_mode()

        def on_cancel():
            self.profile_action.setChecked(False)
            self._profile_mode = False
            self.set_region_mode(self.region_mode)  # (back to Pan, Rectangle or Ellipse)

        box, _ = button_bar(primary=("Continue", on_ok), secondary=("Cancel", dialog.reject))
        layout.addWidget(box)
        dialog.rejected.connect(on_cancel)

        # (toggling the tool under it would connect the clicks twice)
        dialog.setModal(True)
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.show()

    def _activate_profile_mode(self):
        """Activate profile mode with selected method"""
        self._disconnect_profile()
        radial = self._profile_method == "radial"
        self._profile_cids = [
            self.canvas.mpl_connect(
                "button_press_event", self._profile_radial_on_click if radial else self._profile_line_on_click
            ),
            self.canvas.mpl_connect("motion_notify_event", self._profile_line_on_motion),
        ]
        self.share_tool()  # (on a compare page, every pane's)
        self.show_status_message(
            "Radial profile: click its centre"
            if radial
            else "Line profile: click its two ends (Shift: along a row or a column)"
        )

    def profile_step(self):
        """How far one is with a cut, for the line of the tool's card."""
        if self._profile_start is not None:
            return "end"
        if self._profile_method == "radial":
            return "round it" if self._profile_cut is not None else "centre"
        return "there" if self._profile_cut is not None else "begin"

    def _disconnect_profile(self):
        for cid in self._profile_cids:
            self.canvas.mpl_disconnect(cid)
        self._profile_cids = []

    def _clear_profile(self):
        """No cut on the image, whole or half drawn, and no dialog on one."""
        self._profile_start = self._profile_cut = None
        take_off(self._profile_marks)
        self.refresh_tool_card()
        measure_preview(self).end()
        dialog, self._profile_dialog = self._profile_dialog, None
        if dialog is not None:
            dialog.close()
        self.canvas.draw_idle()

    # ----------------------------------------------------------- the clicks
    def _profile_line_on_click(self, event):
        """The first end of a cut, or the second, which asks for its plot."""
        point = self._measure_clicked(event)
        if point is None:
            return
        if self._profile_start is None:
            self._clear_profile()
            self._profile_start = {"x": point[0], "y": point[1]}
            self._measured_image = self.imagename
            self._draw_profile_cut()
            self.canvas.draw_idle()
            self.show_status_message(
                f"From pixel {point_text(*point)}: click the other end "
                "(Shift: along a row or a column, Esc: give it up)"
            )
            return
        line = self._line_to(self._profile_start, point, event)
        if line[:2] == line[2:]:
            return  # (a double click is one point)
        self._profile_start = None
        measure_preview(self).end()
        self._show_profile_coordinate_dialog(*line)

    def _profile_line_on_motion(self, event):
        """The line follows the mouse from the first click to the second."""
        line = self._following_line(self._profile_start, event)
        if line is None:
            return
        x1, y1, x2, y2 = line
        self._preview_lines([((x1, y1), (x2, y2), 1.2, 1.0)])
        self.show_status_message(
            f"{self._distance_text(*line)}: click the other end "
            "(Shift: along a row or a column, Esc: give it up)",
            flush=False,
        )

    def _profile_radial_on_click(self, event):
        """The centre of a radial cut, new or (its dialog still open) moved."""
        point = self._measure_clicked(event)
        if point is None:
            return
        if self._profile_dialog is not None:
            self._profile_dialog.set_centre(*point)
        else:
            self._show_radial_profile_dialog(*point)

    # ------------------------------------------------------ the cut's dialogs
    def _set_profile_cut(self, x1, y1, x2, y2, radial=False, plotted=False):
        self._profile_cut = dict(x1=x1, y1=y1, x2=x2, y2=y2, radial=radial, plotted=plotted)
        self._draw_profile_cut()
        self.canvas.draw_idle()
        if plotted:
            self.content_changed.emit()  # (it is the line of a time-distance map, too)

    def _draw_profile_cut(self):
        """The first end of a cut, or the cut (dashed while its dialog is
        open; a radial one with a star at its centre), on the image."""
        take_off(self._profile_marks)
        self.refresh_tool_card()
        if self._nav_axes() is None:
            return
        if self._profile_start is not None:
            self._profile_marks.append(self._point_mark(self._profile_start["x"], self._profile_start["y"]))
            return
        cut = self._profile_cut
        if cut is None:
            return
        line, shadow = contrast_colors(self)
        xs, ys = [cut["x1"], cut["x2"]], [cut["y1"], cut["y2"]]
        self._profile_marks.append(
            self._line_mark(
                xs,
                ys,
                "-" if cut["plotted"] else "--",
                color=line,
                linewidth=1.5,
                marker="o",
                markersize=6,
                path_effects=halo(shadow, 1.5),
            )
        )
        if cut["radial"]:
            self._profile_marks.append(self._point_mark(sum(xs) / 2, sum(ys) / 2, "*", 14, zorder=10))

    def _cut_dialog(self, title):
        """An empty dialog for choosing the cut; Cancel takes the cut away."""
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        set_hand_cursor(dialog)

        def given_up():
            if self._profile_dialog is dialog:  # (else what clears the cut closes it)
                self._clear_profile()
                self.show_status_message(GIVEN_UP)

        dialog.rejected.connect(given_up)
        self._profile_dialog = dialog
        self._measured_image = self.imagename
        self.show_status_message(f"{title}: Extract profile plots the cut, Esc gives it up")
        return dialog, dialog_layout(dialog)

    def _cut_buttons(self, dialog, ends, radial):
        """Extract profile, which plots the cut with the ``ends()`` chosen,
        and Cancel."""

        def extract():
            cut = ends()
            self._profile_dialog = None
            dialog.accept()
            self._set_profile_cut(*cut, radial=radial, plotted=True)
            self._extract_and_show_profile(*cut, is_radial=radial)

        box, _ = button_bar(primary=("Extract profile", extract), secondary=("Cancel", dialog.reject))
        return box

    @staticmethod
    def _pixel_spin(value, prefix=""):
        """A position on the image, in pixels; a cut may start off it."""
        spin = DecimalSpinBox()
        spin.setRange(-100000, 100000)
        spin.setDecimals(1)
        spin.setValue(value)
        spin.setPrefix(prefix)
        return spin

    def _show_profile_coordinate_dialog(self, x1, y1, x2, y2):
        """Show dialog to edit/confirm profile cut coordinates"""
        dialog, layout = self._cut_dialog("Profile cut coordinates")

        # Instructions
        hint = QLabel("The end points of the cut, in pixels. Correct them here if needed.")
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        # Coordinate inputs
        coord_layout = form_block(layout, pairs=2)
        spins = []
        for index, (name, value) in enumerate((("Start X", x1), ("Start Y", y1), ("End X", x2), ("End Y", y2))):
            row, column = divmod(index, 2)
            coord_layout.addWidget(field_label(name), row, 2 * column)
            spin = self._pixel_spin(value)
            coord_layout.addWidget(spin, row, 2 * column + 1)
            spins.append(spin)

        def ends():
            return [spin.value() for spin in spins]

        for spin in spins:
            spin.valueChanged.connect(lambda _value: self._set_profile_cut(*ends()))
        layout.addWidget(self._cut_buttons(dialog, ends, radial=False))
        self._set_profile_cut(*ends())
        dialog.show()

    def _show_radial_profile_dialog(self, cx, cy):
        """Show dialog for radial profile - set angle and length from center"""
        dialog, layout = self._cut_dialog("Radial profile settings")
        form = form_block(layout)

        # Center coordinates (editable)
        center_layout = QHBoxLayout()
        center_layout.setSpacing(8)
        cx_spin, cy_spin = self._pixel_spin(cx, "X "), self._pixel_spin(cy, "Y ")
        for spin in (cx_spin, cy_spin):
            spin.setToolTip("In pixels; another click on the image moves the centre there")
            center_layout.addWidget(spin)
        form.addWidget(field_label("Centre"), 0, 0)
        form.addLayout(center_layout, 0, 1)

        # Angle input
        angle_spin = DecimalSpinBox()
        angle_spin.setRange(0, 180)
        angle_spin.setDecimals(1)
        angle_spin.setSuffix("°")
        angle_spin.setToolTip("From the image's rows, anticlockwise: 90° runs up a column")
        form.addWidget(field_label("Angle"), 1, 0)
        form.addWidget(angle_spin, 1, 1)

        # Quick angle buttons
        quick_buttons = []
        for angle in [0, 45, 90, 135, 180]:
            btn = QPushButton(f"{angle}°")
            btn.setToolTip(f"Set the angle to {angle}°")
            btn.setAutoDefault(False)
            btn.clicked.connect(lambda checked, a=angle: angle_spin.setValue(a))
            quick_buttons.append(btn)
        form.addWidget(segmented(quick_buttons, stretch=True), 2, 1)

        # Length input
        length_spin = DecimalSpinBox()
        length_spin.setRange(1, 100000)
        length_spin.setDecimals(1)
        length_spin.setSuffix(" px")
        length_spin.setValue(100)
        length_spin.setToolTip("How far the cut runs from the centre, both ways")
        form.addWidget(field_label("Length"), 3, 0)
        form.addWidget(length_spin, 3, 1)

        # Explanatory note
        note_label = QLabel()
        note_label.setObjectName("Hint")
        form.addWidget(note_label, 4, 1)

        def ends():
            """Both ends of the cut, either way from the centre."""
            angle, length = math.radians(angle_spin.value()), length_spin.value()
            dx, dy = length * math.cos(angle), length * math.sin(angle)
            x, y = cx_spin.value(), cy_spin.value()
            return x - dx, y - dy, x + dx, y + dy

        def show_cut():
            length = length_spin.value()
            note_label.setText(f"±{length:.0f} px from the centre, {2 * length:.0f} px in all")
            self._set_profile_cut(*ends(), radial=True)

        def set_centre(x, y):
            cx_spin.setValue(x)
            cy_spin.setValue(y)

        for spin in (cx_spin, cy_spin, angle_spin, length_spin):
            spin.valueChanged.connect(lambda _value: show_cut())
        dialog.set_centre = set_centre
        layout.addWidget(self._cut_buttons(dialog, ends, radial=True))
        show_cut()
        dialog.show()

    # ---------------------------------------------------------- the profile
    def _extract_and_show_profile(self, x1, y1, x2, y2, is_radial=False):
        """The profile along a cut, in its own window; from its middle if
        ``is_radial``, else from its first end."""
        if self.current_image_data is None:
            say_image_needed(self)
            return

        # The dialog asking for it has closed: nothing shows until the plot opens
        with busy("Extracting the profile…", self):
            self._extract_profile(x1, y1, x2, y2, is_radial)

    def _extract_profile(self, x1, y1, x2, y2, is_radial):
        xs, ys, profile = values_along(self.current_image_data, x1, y1, x2, y2)
        if not np.isfinite(profile).any():
            QMessageBox.information(
                self, "No values", "Every pixel along the cut is blank, or off the image."
            )
            return

        length, dist_unit, world_coords = math.hypot(x2 - x1, y2 - y1), "pixels", None
        if self.current_wcs:
            try:
                # Point by point: a point off the sky raises here, where
                # CASA's toworldmany carries on and gives wrong numbers for
                # the whole line
                world_coords = np.array([self._sky_point(x, y) for x, y in zip(xs, ys)])
                # (the pixels need not be square)
                scale_x, scale_y = (v * 3600 for v in pixel_scales_deg(self.current_wcs))
                length, dist_unit = math.hypot((x2 - x1) * scale_x, (y2 - y1) * scale_y), "arcsec"
            except Exception:
                logger.info("Profile in pixels: part of the cut is off the sky", exc_info=True)
        start = -length / 2 if is_radial else 0.0
        distances = np.linspace(start, start + length, len(profile))

        self.show_status_message(
            f"Profile of {len(profile)} points from pixel {point_text(x1, y1)} to {point_text(x2, y2)}"
            + ("" if world_coords is not None or not self.current_wcs else ", in pixels: it leaves the sky")
        )
        self._show_profile_plot_dialog(
            profile, distances, dist_unit, world_coords, world_coords is not None, x1, y1, x2, y2
        )

    def _profile_quantity(self):
        """What the image's values are, and their unit: ("Flux", "Jy/beam"),
        ("Brightness temperature", "K"), or a ratio or an angle by the name
        of the product, ("Vfrac", "")."""
        product, unit = self.stokes_combo.currentText(), self.value_unit()
        if product_unit(product, "Jy") != "Jy":
            return product, unit
        kind = unit.upper()
        if kind == "K":
            return "Brightness temperature", unit
        return ("Flux" if kind.startswith("JY") else "Value"), unit

    def _show_profile_plot_dialog(
        self, profile, distances, dist_unit, world_coords, wcs_available, x1, y1, x2, y2
    ):
        """The plot of a profile over the distance along the cut, with the
        sky coordinate that changes most along it on top."""
        quantity, unit = self._profile_quantity()
        # What the table is called, and its columns, as of now: the window
        # stays open while the image goes on to another, or to another view
        proposed = os.path.join(
            self.source_folder(), f"{image_stem(self.source_path())}{self.shown_suffix()}_profile.csv"
        )
        sky_axes = self._sky_axes()
        dialog = QDialog(self)
        dialog.setWindowTitle("Profile")
        set_hand_cursor(dialog)
        dialog.setMinimumSize(600, 400)
        fit_to_screen(dialog, 800, 600)
        layout = dialog_layout(dialog)

        # (constrained: the labels stay in the figure at any window size)
        fig = Figure(figsize=(8, 5), layout="constrained")
        canvas = FigureCanvas(fig)
        layout.addWidget(canvas, stretch=1)

        ax = fig.add_subplot(111)
        (curve,) = ax.plot(distances, profile, "-", linewidth=1.5)
        filled = ax.fill_between(distances, profile, alpha=0.25, linewidth=0)
        origin = "centre" if distances[0] < 0 else "start"
        ax.set_xlabel(f"Distance from {origin} ({dist_unit})")
        # (a "1e6" of its own would stand over the scale on top, and the title with it)
        shown_unit = scaled_unit_of(ax.yaxis, np.nanmax(np.abs(profile)), unit)
        ax.set_ylabel(f"{quantity} ({shown_unit})" if unit else quantity)
        ax.set_title(
            f"{name_in_title(dialog, self.shown_title())}, Stokes {self.stokes_combo.currentText()}: "
            f"pixel {point_text(x1, y1)} to {point_text(x2, y2)}",
            wrap=True,
        )
        ax.grid(True, alpha=0.3)

        width, half_marks, note = None, [], None
        try:
            half, left, right = full_width(distances, profile)
            width = right - left
            half_marks = [
                ax.axhline(
                    half, linestyle="--", linewidth=1, alpha=0.7, label=f"Half maximum {readable_number(half)}"
                ),
                *ax.plot(
                    [left, right],
                    [half, half],
                    "o-",
                    linewidth=2.5,
                    markersize=7,
                    label=f"FWHM {readable_number(width)} {dist_unit}",
                ),
                ax.axvline(left, linestyle=":", linewidth=1, alpha=0.7),
                ax.axvline(right, linestyle=":", linewidth=1, alpha=0.7),
            ]
            self._log_full_width(profile, half, left, right, dist_unit)
        except ValueError as e:
            # Not a single clear peak: say why there is no FWHM
            note = ax.text(
                0.99, 0.98, f"No FWHM: {e}", transform=ax.transAxes, ha="right", va="top", fontsize=FONT_CAPTION
            )

        def colour(palette):
            curve.set_color(palette["curve"])
            filled.set_facecolor(palette["curve"])
            for mark in half_marks:
                mark.set_color(palette["warning"])
            if half_marks:
                ax.legend(loc="best", fontsize=FONT_CAPTION)  # (it copies the colours)
            if note is not None:
                note.set_color(palette["text_3"])

        ax.set_xlim(distances[0], distances[-1])
        if wcs_available:
            self._add_sky_scale(ax, world_coords)
        themed(dialog, colour)
        follow_theme(dialog, fig, canvas)
        canvas_ground(canvas)

        stats = stat_row(
            [
                ("Min", readable_number(np.nanmin(profile))),
                ("Max", readable_number(np.nanmax(profile))),
                ("Mean", readable_number(np.nanmean(profile))),
                ("Std dev", readable_number(np.nanstd(profile))),
                ("FWHM", f"{readable_number(width)} {dist_unit}" if width else "—"),
                ("Points", f"{len(profile):,}"),
            ],
            layout,
        )
        stats["FWHM"].setToolTip(
            "The width of the peak halfway between the lowest and the highest value of the cut"
        )

        def save_csv():
            filepath, _ = ask_save_path(dialog, "Save the profile", proposed, "CSV files (*.csv)", ".csv")
            if not filepath:
                return
            columns = [distances, profile, np.linspace(x1, x2, len(profile)), np.linspace(y1, y2, len(profile))]
            head = [
                f"Distance_{dist_unit}",
                "_".join(part for part in (quantity.replace(" ", "_"), unit) if part),
                "X_pixel",
                "Y_pixel",
            ]
            if wcs_available:
                first, second, sky_unit = sky_axes
                head += [f"{first.replace(' ', '')}_{sky_unit}", f"{second.replace(' ', '')}_{sky_unit}"]
                columns += [world_coords[:, 0], world_coords[:, 1]]
            try:
                with whole_file(filepath) as unfinished, open(unfinished, "w", newline="", encoding="utf-8") as f:
                    f.write(f"# Profile from ({x1:.1f}, {y1:.1f}) to ({x2:.1f}, {y2:.1f})\n")
                    writer = csv.writer(f, lineterminator="\n")
                    writer.writerow(head)
                    writer.writerows(zip(*(column.tolist() for column in columns)))
            except OSError as e:
                show_error(dialog, "Save failed", f"Could not save the profile:\n{e}")
                return
            self.show_status_message(f"Profile saved to {filepath}")

        box, buttons = button_bar(
            secondary=("Close", dialog.accept), extras=[("Save CSV…", save_csv)]
        )
        buttons["Save CSV…"].setToolTip("The values with their distance, pixel and sky position, as a table")
        layout.addWidget(box)

        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.show()

    def _add_sky_scale(self, ax, world_coords):
        """A second scale on top of the plot ``ax``: the sky coordinate that
        changes the most along the cut."""
        first, second, unit = self._sky_axes()
        # (RA may pass through 0h along the cut)
        along = np.unwrap(world_coords[:, 0], period=360) if unit == "deg" else world_coords[:, 0]
        across = world_coords[:, 1]
        name, values = (
            (first, along) if abs(along[-1] - along[0]) >= abs(across[-1] - across[0]) else (second, across)
        )
        top = ax.twiny()
        # (both without margins, or the two scales would not line up)
        top.set_xlim(values[0], values[-1])
        top.set_xlabel(f"{name} ({unit})")
        if name == "RA" and not 0 <= min(values) <= max(values) <= 360:
            top.xaxis.set_major_formatter(lambda value, _position: f"{value % 360:g}")

    @staticmethod
    def _log_full_width(profile, half, left, right, unit):
        """The measurement as a table in the log console."""
        print("\n" + "=" * 50)
        print("         FLUX PROFILE FWHM MEASUREMENT")
        print("=" * 50)
        for name, value in (
            ("Max Value", np.nanmax(profile)),
            ("Min Value", np.nanmin(profile)),
            ("Half Maximum", half),
        ):
            print(f"  {name:<20} {value:>15.6g}")
        for name, value in (("Left Position", left), ("Right Position", right), ("FWHM", right - left)):
            print(f"  {name:<20} {value:>15.3f} {unit}")
        print("=" * 50 + "\n")
