"""
Batch coordinate transformation: images between RA/Dec and helioprojective
(HPC) coordinates.
"""

from ..processing.image_meta import sky_frame
from ..processing.outputs import complete
from ..ui.batch import BatchWindow, beside, how_many

# Name, sky frame (see image_meta.sky_frame), and the folder and names
# suggested for the images converted to it
SYSTEMS = (
    ("Helioprojective", "solar", "hpc", "hpc_*.fits"),
    ("RA/Dec", "radec", "radec", "radec_*.fits"),
)


class CoordinateTransformationDialog(BatchWindow):
    """Converts a folder of images to helioprojective or RA/Dec coordinates."""

    VERB = "Convert"
    RUNNING = "Converting"
    DONE = "Converted"
    NOUN = ("image", "images")
    SUMMARY_ROWS = ("From", "To", "Stokes", "Output", "Speed")

    def __init__(self, parent=None, current_file=None):
        super().__init__(parent, "Transform coordinates")
        self.input_block(*beside(current_file))
        layout, _ = self.block("Convert to")
        row, self.system_buttons, _ = self.choice_row(
            "System",
            [name for name, *_ in SYSTEMS],
            (
                "Solar X and Solar Y, as seen from the observatory, solar north up",
                "Right ascension and declination, celestial north up",
            ),
            then=self._system_changed,
        )
        layout.addLayout(row)
        layout.addLayout(self.stokes_row())
        self.output_block()
        self.parallel_block()
        self.footer_note.setText("Writes FITS · Images already in the system are copied")
        if current_file and sky_frame(current_file) == "solar":
            self.set_chosen(self.system_buttons, 1)  # (the one the image is not in)
        self._system_changed()
        self.finish_form()

    def _system_changed(self):
        """Keep the suggested output folder and names in step with the system."""
        *_, sub, names = SYSTEMS[self.chosen(self.system_buttons)]
        self.suggest_output(sub, names)

    def input_folder_chosen(self, folder):
        self._system_changed()

    def summary(self):
        name = SYSTEMS[self.chosen(self.system_buttons)][0]
        info = self.images_summary(self.matching_files())
        info["sub"] = f"in {name if name == 'RA/Dec' else name.lower()} coordinates, as FITS"
        info["rows"]["To"] = name
        return info

    def run(self):
        if not self.ready():
            return
        tasks = self.outputs_to_make(self.matching_files())
        if tasks:
            name, frame, *_ = SYSTEMS[self.chosen(self.system_buttons)]
            images = {image for image, *_ in tasks}
            self.log(f"{how_many(images)} to {name if name == 'RA/Dec' else name.lower()} coordinates")
            self.start_images(convert_image, [(*task, frame) for task in tasks])


def convert_image(task):
    """Worker: write an image, or its Stokes plane ``stokes`` alone, in the
    sky ``frame`` "solar" or "radec" to a FITS file."""
    from ..processing.image_parts import write_as_fits

    image, output, stokes, frame = task
    with complete(output) as part:
        if sky_frame(image) == frame:
            write_as_fits(image, part, stokes)
            return "copied"
        from ..coordinates import helioprojective

        if frame == "radec":
            helioprojective.convert_hpc_to_radec(image, part, stokes=stokes)
        elif stokes is None:
            helioprojective.convert_and_save_hpc_all_stokes(image, part)
        else:
            helioprojective.convert_and_save_hpc(image, part, Stokes=stokes)
    return ""
