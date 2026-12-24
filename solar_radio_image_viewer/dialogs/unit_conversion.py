"""
Batch unit conversion: images between flux density (Jy/beam) and
brightness temperature (K).
"""

from ..processing.image_meta import brightness_unit
from ..processing.outputs import complete
from ..ui.batch import BatchWindow, beside, how_many

# Name, unit, and the folder and names suggested for the images converted to it
UNITS = (
    ("Brightness temperature", "K", "temperature", "tb_*.fits"),
    ("Flux density", "Jy/beam", "flux", "flux_*.fits"),
)


class UnitConversionDialog(BatchWindow):
    """Converts a folder of FITS or CASA images to K or to Jy/beam."""

    VERB = "Convert"
    RUNNING = "Converting"
    DONE = "Converted"
    NOUN = ("image", "images")
    SUMMARY_ROWS = ("From", "To", "Output", "Speed")

    def __init__(self, parent=None, current_file=None):
        super().__init__(parent, "Convert units")
        self.input_block(*beside(current_file))
        layout, _ = self.block("Convert to")
        row, self.unit_buttons, _ = self.choice_row(
            "Unit",
            [f"{name} · {unit}" for name, unit, *_ in UNITS],
            ("From flux density, by each image's beam and frequency", "From brightness temperature, or mJy/beam"),
            then=self._unit_changed,
        )
        layout.addLayout(row)
        self.output_block()
        self.parallel_block()
        self.footer_note.setText("Writes FITS · Images already in the unit are copied")
        if current_file and _is_in_kelvin(current_file):
            self.set_chosen(self.unit_buttons, 1)
        self._unit_changed()
        self.finish_form()

    def unit(self):
        return UNITS[self.chosen(self.unit_buttons)][1]

    def _unit_changed(self):
        """Keep the suggested output folder and names in step with the unit."""
        *_, sub, names = UNITS[self.chosen(self.unit_buttons)]
        self.suggest_output(sub, names)

    def input_folder_chosen(self, folder):
        self._unit_changed()

    def summary(self):
        name, unit, *_ = UNITS[self.chosen(self.unit_buttons)]
        info = self.images_summary(self.matching_files())
        info["sub"] = f"in {name.lower()} ({unit}), as FITS"
        info["rows"]["To"] = f"{name} · {unit}"
        return info

    def run(self):
        if not self.ready():
            return
        tasks = self.outputs_to_make(self.matching_files())
        if tasks:
            self.log(f"{how_many(tasks)} to {self.unit()}")
            self.start_images(
                convert_image, [(image, output, self.unit()) for image, output, _ in tasks]
            )


def _is_in_kelvin(image):
    from ..processing.maps import is_kelvin

    try:
        return is_kelvin(brightness_unit(image))
    except Exception:  # (it cannot be read: the other images may be)
        return False


def convert_image(task):
    """Worker: write an image in ``unit``, "K" or "Jy/beam", to a FITS file."""
    from ..processing.image_parts import write_as_fits
    from ..processing.maps import convert_unit, in_unit

    image, output, unit = task
    was = brightness_unit(image)
    if not was:
        raise ValueError("The image does not say what unit it is in (it has no BUNIT)")
    with complete(output) as part:
        if in_unit(was, unit):
            write_as_fits(image, part)
            return "copied"
        convert_unit(image, part, unit)
    return ""
