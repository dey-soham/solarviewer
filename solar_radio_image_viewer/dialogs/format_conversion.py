"""
Batch format conversion: images between CASA image folders and FITS files.
"""

import os
import shutil

from ..processing.fits_io import is_casa_image, is_fits, readable_image_path
from ..processing.image_meta import fits_header, sky_frame
from ..processing.outputs import complete
from ..ui.batch import BatchWindow, beside, how_many

# Name, and of the images converted to it: how the inputs are named, and the
# folder and names suggested for the results
FORMATS = (
    ("FITS", "*.image", "converted_fits", "*.fits"),
    ("CASA image", "*.fits", "converted_casa", "*.image"),
)


class FormatConversionDialog(BatchWindow):
    """Converts a folder of images to FITS or to CASA images."""

    VERB = "Convert"
    RUNNING = "Converting"
    DONE = "Converted"
    NOUN = ("image", "images")
    SUMMARY_ROWS = ("From", "To", "Output", "Speed")

    def __init__(self, parent=None, current_file=None):
        super().__init__(parent, "Convert image format")
        self.input_block(*beside(current_file, FORMATS[0][1]))
        layout, _ = self.block("Convert to")
        row, self.format_buttons, _ = self.choice_row(
            "Format",
            [name for name, *_ in FORMATS],
            (
                "A FITS file of each CASA image",
                "A CASA image, which is a folder, of each FITS file. One in Solar X/Y is converted "
                "to RA/Dec: a CASA image cannot be in Solar X/Y",
            ),
            then=self._format_changed,
        )
        layout.addLayout(row)
        self.output_block()
        self.parallel_block()
        self.footer_note.setText("Images already in the format are copied")
        if current_file and is_fits(current_file):
            self.set_chosen(self.format_buttons, 1)  # (the one the image is not in)
        self._format_changed()
        self.finish_form()

    def makes_casa_images(self):
        return self.chosen(self.format_buttons) == 1

    def _format_changed(self):
        """Suggest the input pattern, the output folder and names that go
        with the format, leaving ones the user gave alone."""
        _, inputs, sub, names = FORMATS[self.chosen(self.format_buttons)]
        if self.pattern_edit.text() in ("", *(suggested for _, suggested, *_ in FORMATS)):
            self.pattern_edit.setText(inputs)
        self.suggest_output(sub, names)

    def input_folder_chosen(self, folder):
        self._format_changed()

    def summary(self):
        info = self.images_summary(self.matching_files())
        info["sub"] = "as CASA images" if self.makes_casa_images() else "as FITS files"
        info["rows"]["To"] = FORMATS[self.chosen(self.format_buttons)][0]
        return info

    def run(self):
        if not self.ready():
            return
        tasks = self.outputs_to_make(self.matching_files())
        if tasks:
            to_casa = self.makes_casa_images()
            self.log(f"{how_many(tasks)} to {'CASA images' if to_casa else 'FITS'}")
            self.start_images(convert_image, [(image, output, to_casa) for image, output, _ in tasks])


def convert_image(task):
    """Worker: write an image to a CASA image, or to a FITS file."""
    from ..processing.casa_tasks import run_casa_task
    from ..processing.image_parts import write_as_fits

    image, output, to_casa = task
    with complete(output) as part:
        if not to_casa:
            write_as_fits(image, part)
            return "" if is_casa_image(image) else "copied"
        if is_casa_image(image):
            shutil.copytree(image, part)
            return "copied"
        fits_header(image)  # (says what is wrong with a file CASA only cannot open)
        source, in_solar = image, sky_frame(image) == "solar"
        if in_solar:
            # CASA would take Solar X/Y for the sky near RA 0, Dec 0
            from ..coordinates.helioprojective import convert_hpc_to_radec

            source = os.path.join(os.path.dirname(part), "radec.fits")
            convert_hpc_to_radec(image, source)
        run_casa_task(
            "importfits",
            fitsimage=os.path.abspath(readable_image_path(source)),
            imagename=os.path.abspath(part),
            overwrite=True,
        )
    return "in RA/Dec" if in_solar else ""
