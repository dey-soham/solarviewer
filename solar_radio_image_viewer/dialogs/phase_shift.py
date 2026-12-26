"""
Solar phase centre shift: moves an image's coordinates so the Sun's disc is
where the Sun really was, for one image or a folder of them (all shifted
by what one reference image shows).
"""

import os
import tempfile
import traceback

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)

from ..processing.fits_io import as_fits, is_fits
from ..processing.image_meta import sky_frame
from ..processing.outputs import complete, output_name
from ..processing.workers import reason
from ..ui.background import Cancelled, run_in_background
from ..ui.batch import BatchWindow, _base, _escape, beside, how_many
from ..ui.errors import show_error
from ..ui.open_image import choose_image
from ..ui.widgets import DecimalSpinBox, PathEdit, kicker

NAMES = "centered_*.fits"  # suggested for the shifted images


class PhaseShiftDialog(BatchWindow):
    """Shifts one image, or a folder of images, to the true solar centre.
    ``plane`` is the Plane of ``imagename`` on screen: of a cube the Sun is
    measured in that one, and the whole of it is shifted."""

    VERB = "Shift"
    RUNNING = "Shifting"
    DONE = "Shifted"
    NOUN = ("image", "images")
    SUMMARY_ROWS = ("Image", "Reference", "From", "Method", "Stokes", "Output", "Speed")
    WIDEST_LABEL = "Find the Sun by"

    def __init__(self, parent=None, imagename=None, batch_mode=False, plane=None):
        super().__init__(parent, "Solar phase centre shift")
        self._shown = (imagename, plane) if plane is not None and plane.name else None
        folder, pattern = beside(imagename)

        # Images
        layout, self.files_count_label = self.block("Images", "")
        row, self.mode_buttons, _ = self.choice_row(
            "Shift",
            ("One image", "A folder"),
            (
                "One image, by the offset it shows itself",
                "Every matching image in a folder, by the offset one reference image shows",
            ),
            then=self.update_mode_ui,
        )
        layout.addLayout(row)
        self.single_file_widget, single = self._part_of(layout)
        self.image_path_edit = PathEdit(imagename or "")
        self.image_path_edit.setPlaceholderText("A FITS file or CASA image")
        single.addLayout(
            self.path_row(
                self.image_path_edit,
                self.browse_image,
                "Image",
                "The image to shift. It is not changed: the shifted one is a new file",
                "Choose the image to shift",
            )
        )
        self.batch_file_widget, batch = self._part_of(layout)
        self.reference_image_edit = PathEdit(imagename or "")
        self.reference_image_edit.setPlaceholderText("The image the shift is worked out from")
        batch.addLayout(
            self.path_row(
                self.reference_image_edit,
                self.browse_reference_image,
                "Reference",
                "The Sun is measured in this image, and the others are shifted as it is.\n"
                "They must have its size, its pixels and its axes",
                "Choose the reference image",
            )
        )
        self.input_rows(batch, folder, pattern)

        # Method
        layout, _ = self.block("Method")
        row, self.method_buttons, _ = self.choice_row(
            "Find the Sun by",
            ("Gaussian fit", "Centre of mass"),
            (
                "Fit a 2-D Gaussian to the whole Sun. A burst draws it away: you are told when one does",
                "The middle of the emission above a threshold. A burst moves it little",
            ),
            then=self._update_method_options,
        )
        layout.addLayout(row)
        self.sigma_widget = QWidget()
        sigma_row = QHBoxLayout(self.sigma_widget)
        sigma_row.setContentsMargins(0, 0, 0, 0)
        sigma_row.setSpacing(8)
        sigma_row.addWidget(self.row_label("Threshold"))
        self.sigma_spinbox = DecimalSpinBox()
        self.sigma_spinbox.setRange(1.0, 20.0)
        self.sigma_spinbox.setDecimals(1)
        self.sigma_spinbox.setValue(10.0)
        self.sigma_spinbox.setSingleStep(0.5)
        self.sigma_spinbox.setSuffix(" × RMS")
        self.sigma_spinbox.setToolTip(
            "Only emission above this many times the noise is taken into the centre of mass.\n"
            "The noise is measured away from the Sun."
        )
        self.sigma_spinbox.valueChanged.connect(self.update_summary)
        sigma_row.addWidget(self.sigma_spinbox)
        sigma_row.addStretch()
        layout.addWidget(self.sigma_widget)
        layout.addLayout(self.stokes_row())
        centre = QFrame()
        centre.setObjectName("Surface")
        centre_row = QHBoxLayout(centre)
        centre_row.setContentsMargins(10, 8, 10, 8)
        centre_row.setSpacing(8)
        self.visual_center_check = QCheckBox()
        self.visual_center_check.setObjectName("Switch")
        self.visual_center_check.setAccessibleName("Move the Sun to the image centre")
        self.visual_center_check.setToolTip("Off: only the coordinates change, every pixel stays")
        self.visual_center_check.setChecked(True)
        self.visual_center_check.toggled.connect(self.update_summary)
        centre_row.addWidget(self.visual_center_check, 0, Qt.AlignVCenter)
        text = QVBoxLayout()
        text.setSpacing(1)
        text.addWidget(QLabel("Move the Sun to the image centre"))
        desc = QLabel("Moves the pixels too, which leaves an edge of the image blank")
        desc.setObjectName("Meta")
        desc.setWordWrap(True)
        text.addWidget(desc)
        centre_row.addLayout(text, 1)
        layout.addWidget(centre)

        # Save to
        layout, _ = self.block("Save to")
        self.single_output_widget, single = self._part_of(layout)
        self.output_path_edit = PathEdit("")
        self.output_path_edit.setPlaceholderText("centered_<name>.fits")
        single.addLayout(
            self.path_row(
                self.output_path_edit,
                self.browse_output,
                "File",
                "The new file: a path, or a name for one beside the image. Left empty, it is\n"
                "beside the image too, with centered_ before its name",
                "Choose where to save the shifted image",
            )
        )
        self.batch_output_widget, batch = self._part_of(layout)
        self.output_rows(batch, "", "")

        # Speed (a folder only)
        self.multiprocessing_widget = QWidget()
        speed = QVBoxLayout(self.multiprocessing_widget)
        speed.setContentsMargins(0, 0, 0, 0)
        speed.setSpacing(10)
        speed.addWidget(kicker("Speed"))
        self.parallel_block(speed)
        self.form_layout.addWidget(self.multiprocessing_widget)

        self.footer_note.setText("Writes FITS")
        self.suggest_output("centered", NAMES)
        if batch_mode:
            self.set_chosen(self.mode_buttons, 1)
        self.update_mode_ui()
        self._update_method_options()
        self.finish_form()

    # ------------------------------------------------------------ the form
    @staticmethod
    def _part_of(layout):
        """A part of a block that one mode only shows: (widget, layout)."""
        part = QWidget()
        inside = QVBoxLayout(part)
        inside.setContentsMargins(0, 0, 0, 0)
        inside.setSpacing(10)
        layout.addWidget(part)
        return part, inside

    def batch_mode(self):
        return self.chosen(self.mode_buttons) == 1

    def use_gaussian(self):
        return self.chosen(self.method_buttons) == 0

    def update_mode_ui(self):
        batch = self.batch_mode()
        self.single_file_widget.setVisible(not batch)
        self.batch_file_widget.setVisible(batch)
        self.single_output_widget.setVisible(not batch)
        self.batch_output_widget.setVisible(batch)
        self.multiprocessing_widget.setVisible(batch)
        self.files_count_label.setVisible(batch)
        self.show_whole_form()

    def _update_method_options(self):
        self.sigma_widget.setVisible(not self.use_gaussian())
        self.show_whole_form()

    def browse_image(self):
        path = choose_image(self, "Select the input image")
        if path:
            self.image_path_edit.setText(path)

    def browse_reference_image(self):
        path = choose_image(self, "Select the reference image")
        if path:
            self.reference_image_edit.setText(path)
            if not self.dir_edit.text():
                folder, pattern = beside(path)
                self.dir_edit.setText(folder)
                self.pattern_edit.setText(pattern)
                self.input_folder_chosen(folder)

    def input_folder_chosen(self, folder):
        self.suggest_output("centered", NAMES)

    def browse_output(self):
        source = self.image_path_edit.text().strip()
        # (nothing is written yet: the run asks before it replaces a file)
        path, _ = QFileDialog.getSaveFileName(
            self, "Save the output as", self.output_for(source) if source else "", "FITS files (*.fits)",
            options=QFileDialog.DontConfirmOverwrite,
        )
        if path:
            self.output_path_edit.setText(path if is_fits(path) else f"{path}.fits")

    # ------------------------------------------------------------- outputs
    def output_for(self, path):
        if self.batch_mode():
            return super().output_for(path)
        # (a name alone is one beside the image)
        name = os.path.expanduser(self.output_path_edit.text().strip()) or output_name(NAMES, path)
        return os.path.join(os.path.dirname(path), name if is_fits(name) else f"{name}.fits")

    def _images(self):
        if self.batch_mode():
            return self.matching_files()
        path = self.image_path_edit.text().strip()
        return [path] if path else []

    # ------------------------------------------------------------- summary
    def summary(self):
        images = self._images()
        reference = self.reference_image_edit.text().strip()
        if self.batch_mode():
            info = self.images_summary(images, "Shift")
            if reference:
                info["rows"]["Reference"] = _escape(_base(reference))
                info["tips"]["Reference"] = reference
            if not reference:
                info["problem"] = "Choose the reference image the shift is worked out from"
            elif not os.path.exists(reference):
                info["problem"] = "The reference image does not exist"
        else:
            problem = None
            if not images:
                problem = "Choose the image to shift"
            elif not os.path.exists(images[0]):
                problem = "The image does not exist"
            info = self.outputs_summary([] if problem else images, problem)
            info["count"] = (len(images), "image" if images else "images")
            info["verb"] = "Shift the image"
            if images:
                info["rows"]["Image"] = _escape(_base(images[0]))
                info["tips"]["Image"] = images[0]
        info["sub"] = "with the Sun at its true position" + (
            ", moved to the centre" if self.visual_center_check.isChecked() else ""
        )
        info["rows"]["Method"] = (
            "Gaussian fit" if self.use_gaussian() else f"Centre of mass above {self.sigma_spinbox.value():g} × RMS"
        )
        plane = self._plane_of(self._reference(images))
        if plane is not None:
            info["rows"]["Method"] += f", in {plane.name}"
            info["tips"]["Method"] = f"The Sun is found in {plane.label}, and all the planes are shifted as it is"
        return info

    def _reference(self, images):
        """The image the Sun is measured in, "" before one is chosen."""
        return self.reference_image_edit.text().strip() if self.batch_mode() else (images or [""])[0]

    def _plane_of(self, path):
        """The plane on screen of the cube ``path``, None of another image."""
        return self._shown[1] if self._shown is not None and path == self._shown[0] else None

    # ------------------------------------------------------------- running
    def run(self):
        """Work out the shift from the reference image, then shift each image
        in worker processes."""
        if not self.ready():
            return
        images = self._images()
        tasks = self.outputs_to_make(images)
        if not tasks:
            return
        reference = self._reference(images)
        plane = self._plane_of(reference)
        name = _base(reference) + (f" ({plane.name})" if plane is not None else "")
        # Named so that a leftover goes with the session's other temporary files
        export = os.path.join(tempfile.gettempdir(), f"temp_hpc_phase_{os.getpid()}.fits")
        try:
            shift = run_in_background(
                self,
                f"Measuring the Sun in {name}…",
                measure_reference,
                reference,
                self.use_gaussian(),
                self.sigma_spinbox.value(),
                export,
                None if plane is None else plane.index,
            )
        except Cancelled:
            _remove(export)
            self.say("Cancelled")
            return
        except Exception as e:
            show_error(
                self,
                "Not started",
                f"The Sun could not be measured in {name}.\n\n{reason(e)}",
                traceback.format_exc(),
            )
            return
        if not self._agreed(shift, name):
            return
        centre = self.visual_center_check.isChecked()
        self.log(f"{how_many({image for image, *_ in tasks})} to shift")
        self.start_images(shift_image, [(*task, shift, centre) for task in tasks])

    def _agreed(self, shift, name):
        """Log the ``shift`` measured in the image ``name``. Whether to go on
        with it: not without a Sun, and as the user says if it looks wrong or
        needless."""
        if shift["is_hpc"]:
            self.log("Helioprojective image: the Sun goes to (0, 0)")
        elif not shift.get("assumed"):
            self.log(
                f"Sun at {_position(shift)}, as seen from "
                f"{shift.get('seen_from') or 'the centre of the Earth'}"
            )
        if shift.get("gaussian_failed"):
            self.log("Warning: the Gaussian fit failed, the centre of mass is taken")
        if shift.get("apparent_pix_x") is None or shift.get("apparent_pix_y") is None:
            # (not "no shift needed": there is nothing to tell it by, and every image would fail)
            why = f": {shift['not_found']}" if shift.get("not_found") else ""
            self.log(f"The Sun was not found in {name}{why}", "failed")
            self.say("Not shifted: the Sun was not found")
            show_error(
                self,
                "The Sun was not found",
                f"The Sun could not be found in {name}{why}.\n\n"
                + (
                    "Use an image that shows the Sun, or find it by Centre of mass."
                    if self.use_gaussian()
                    else "Lower the threshold, or use an image that shows the Sun."
                ),
            )
            return False
        if shift.get("assumed"):
            unknown = f"Where the Sun was in {name} is not known: {shift['assumed']}"
            self.log(f"Warning: {unknown}")
            answer = QMessageBox.question(
                self,
                "Where was the Sun?",
                f"{unknown}.\n\nTake the image's phase centre, {_position(shift)}, for the Sun's position?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                self.say("Not shifted: where the Sun was is not known")
                return False
            self.log(f"Sun taken to be at {_position(shift)}")
        warning = shift.get("warning")
        if warning:
            # (found by the Gaussian fit: a burst, or a region far brighter than the disk)
            from ..coordinates.sun_centre import BURST_ADVICE

            self.log(f"Warning: {warning}")
            answer = QMessageBox.warning(
                self,
                "The reference image may show a burst",
                f"{warning}\n\n{BURST_ADVICE}\n\nShift anyway?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                self.say("Not shifted: the reference image may show a burst")
                return False
        if not shift.get("needs_shift", False):
            self.log("No significant shift needed")
            answer = QMessageBox.question(
                self,
                "No shift needed",
                "The Sun already looks centred. Shift anyway?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                self.say("Not shifted: no shift needed")
                return False
        return True


def _position(shift):
    """Where the Sun is to go, in words. (With the minus sign, not a hyphen,
    after which the log may break a line.)"""
    return f"RA {shift['true_ra'] % 360:.4f}°, Dec {shift['true_dec']:.4f}°".replace("-", "−")


def measure_reference(reference, use_gaussian, sigma, export, plane=None):
    """The shift the image ``reference`` shows (of a cube its first plane, or
    the ``plane`` with that number), as cal_solar_phaseshift gives it, for
    the worker process. A CASA image, or a plane, is read as the FITS file
    ``export``: Cancel kills this process, and the caller knows that name and
    can remove the file, unlike the one cal_solar_phaseshift would write next
    to the image."""
    from ..coordinates.move_phasecenter import NO_SKY, SolarPhaseCenter

    try:
        with as_fits(reference, export, plane) as image:
            if sky_frame(image) is None:
                raise ValueError(NO_SKY)
            return SolarPhaseCenter(msname=None).cal_solar_phaseshift(
                imagename=image, fit_gaussian=use_gaussian, sigma=sigma
            )
    except Exception as e:
        raise ValueError(reason(e, reference)) from e


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


def shift_image(task):
    """Worker: write an image, or its Stokes plane ``stokes`` alone, with the
    Sun at its true position to a FITS file (see write_shifted)."""
    from ..coordinates.move_phasecenter import write_shifted

    image, output, stokes, shift, centre = task
    with complete(output) as part:
        write_shifted(image, part, shift, stokes, centre)
    return ""
