"""
The regions of the active pane as a whole, and as files of CASA and SAOImage
DS9: File > Save regions, and the regions in the menu Measure.

What is in a file is the business of processing/region_files.py. Here it is
asked for, put on the image as one step that Ctrl+Z takes back, and what could
not be taken is counted and said, once.
"""

import os

import numpy as np
from PyQt5.QtCore import QSettings
from PyQt5.QtWidgets import QApplication, QFileDialog

from ..processing.fits_io import image_stem
from ..processing.layer_geometry import radec_system
from ..processing.region_files import CASA, DS9, FRAMES, Image, program_of, read_regions, region_text
from ..processing.regions import STATISTICS
from ..processing.series import RegionSpec
from ..processing.workers import reason
from ..tools.image_stats import FLUX, IN_A_REGION, NUMBERS, PEAK_AT
from ..tools.roi_stats import pixel_count
from ..ui.background import Cancelled, run_in_thread
from ..ui.errors import (
    IMAGE_NEEDED,
    REGION_NEEDED,
    REGIONS_NEEDED,
    SELECTION_NEEDED,
    say_image_needed,
    show_error,
)
from ..ui.messages import toast
from ..utils.saved_settings import saved
from ..utils.whole_files import whole_file
from ..version import __version__
from .exports import FileKind

REGIONS = "regions"  # what kind of file it is (file_navigation.what_to_open)
# What a file can be of: the program that reads it, and its coordinates
KINDS = {
    (CASA, "radec"): FileKind("CASA regions, in RA/Dec", (".crtf",)),
    (CASA, "pixels"): FileKind("CASA regions, in pixels of the image", (".crtf",)),
    (DS9, "radec"): FileKind("DS9 regions, in RA/Dec", (".reg",)),
    (DS9, "solar"): FileKind("DS9 regions, in Solar XY", (".reg",)),
    (DS9, "pixels"): FileKind("DS9 regions, in pixels of the image", (".reg",)),
}
TABLE = "table"  # beside them, where all the regions are saved: their numbers
CSV = FileKind("Table of their numbers (CSV)", (".csv",))
# The settings' names of the kind all regions were saved as last, and of
# whether the regions have their names on the image
LAST_KIND = "regions/file"
REGION_NAMES = "regions/names"
# More regions than anybody drew: the rest of a catalogue is left out
MOST = 1000


def region_image(pane):
    """The image ``pane`` shows, for region files (region_files.Image)."""
    place, why = None, "has no coordinates"
    try:
        place = pane.shown_place()
    except ValueError as e:
        if pane.current_wcs is not None:
            why = f"has coordinates that cannot be used: {e}"
    return Image(
        os.path.basename(pane.source_path().rstrip("/")),
        pane.current_image_data.shape,
        place,
        pane._cached_fits_header,
        pane._downsample or 1,
        why,
        pane.converted_to()[0] is not None,
    )


def spec_of(region):
    """The ``region`` of a pane as a RegionSpec."""
    return RegionSpec(region.shape, region.corners, region.angle, region.name)


def _image_words(pane):
    """What the numbers of a region are of: "sun.fits, Stokes I"."""
    return f"{pane.shown_title()}, Stokes {pane.stokes_combo.currentText()}"


def regions_sheet(pane):
    """All the regions of ``pane`` with where they are and what is in them:
    an analysis.output.Sheet, a row each."""
    from ..analysis.output import Column, Sheet

    image, unit = region_image(pane), pane.value_unit()
    found = [pane.measured(region) for region in pane.regions]
    x1, y1, x2, y2 = np.transpose([(np.nan,) * 4 if region.away else region.corners for region in pane.regions])
    x, y = (x1 + x2) / 2, (y1 + y2) / 2
    if image.place is None:
        names, steps, size, about = ("x", "y"), np.eye(2), "px", "X and Y are pixels of the image, counted from 0"
    elif image.place.kind == "solar":
        names, steps, size, about = ("solar_x", "solar_y"), image.steps("solar"), "arcsec", ""
        x, y = np.multiply(image.sky("solar", x, y), 3600)
    else:
        names, steps, size, about = ("ra", "dec"), image.steps(image.own_frame), "arcsec", "RA and Dec are of J2000"
        x, y = image.sky("radec", x, y)
        x = x % 360
    turn = np.radians([region.angle for region in pane.regions])
    width = (x2 - x1) * np.hypot(*(steps @ [np.cos(turn), np.sin(turn)]))
    height = (y2 - y1) * np.hypot(*(steps @ [-np.sin(turn), np.cos(turn)]))
    titles = {"ra": "RA", "dec": "Dec", "solar_x": "Solar X", "solar_y": "Solar Y", "rms": "RMS"}

    def column(name, values, unit=""):
        title = titles.get(name) or name.replace("_", " ").capitalize()
        return Column(name, f"{title} ({unit})" if unit else title, np.asarray(values, dtype=float)), unit

    columns = [
        *(column(name, v, "deg" if name in ("ra", "dec") else size) for name, v in zip(names, (x, y))),
        column("width", width, size), column("height", height, size), column("angle", np.degrees(turn), "deg"),
        column("pixels", [one.pixels for one in found]),
        *(
            column({"Max": "peak"}.get(name, name.lower().replace(" ", "_")), [one.statistics[name] for one in found], unit)
            for name in ("Max", *(name for name in STATISTICS if name != "Max"))
        ),
        column("flux_density", [one.flux for one in found], "Jy"),
    ]
    when, frequency = pane.observation_time, pane.image_frequency()
    head = [
        f"SolarViewer {__version__}: regions",
        f"Image: {_image_words(pane)}",
        when and f"Time: {when} UTC",
        frequency and f"Frequency: {frequency:.6g} MHz",
        "Units: " + ", ".join(f"{one.name} {unit}" for one, unit in columns if unit),
        about,
        "The width is measured along the region, turned by the angle, anticlockwise, from the x axis of the image",
    ]
    texts = [
        Column("region", "Region", [region.name for region in pane.regions]),
        Column("shape", "Shape", ["rectangle" if region.shape == "rect" else region.shape for region in pane.regions]),
    ]
    return Sheet(tuple(filter(None, head)), (*texts, *(one for one, _unit in columns)))


def regions(count):
    return f"{count:,} region{'s' * (count != 1)}"


def _left_out_words(left_out):
    """"2 points, 1 polygon": the most of them first."""
    return ", ".join(f"{count:,} {one if count == 1 else several}" for (one, several), count in left_out.most_common())


class RegionCommandsMixin:
    """The commands for the regions of the active pane.

    Mixed into :class:`SolarRadioImageViewerApp`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_action``, ``_saved``, ``_saving``, ``_switch``, ``_tab_to_export``,
    ``_tab_with_region``, ``ask_where_and_how``, ``needs``, ``statusBar``,
    ``tab_widget``, ``tabs``
    """

    def create_region_commands(self, menu):
        """Image > Regions, the submenu ``menu``."""
        self.needs(menu.menuAction(), IMAGE_NEEDED)
        self._action(menu, "Import…", lambda: self.choose_regions(),
                     "Put the regions of a CASA (.crtf) or DS9 (.reg) file on this image", needs=IMAGE_NEEDED)
        self._action(menu, "Export all…", self.export_all_regions,
                     "Save all the regions on this image in one file, for CASA or DS9", needs=REGIONS_NEEDED)
        menu.addSeparator()
        self._action(menu, "Edit…", self.show_region_editor,
                     "Type the name of the selected region, where it is, its size and its angle",
                     needs=SELECTION_NEEDED)
        self._action(menu, "Clear all", self.clear_regions,
                     "Delete every region on this image", needs=REGIONS_NEEDED)
        menu.addSeparator()
        self.region_names_action = self._switch(
            menu, "Names on the image", REGION_NAMES,
            "Write the names of the regions beside them where there are several, on the image and in its figures")
        self.region_names_action.toggled.connect(self._show_region_names)

    def create_region_file_commands(self, menu):
        """The region files of File > Export region as, in ``menu``."""
        self._action(menu, "CASA region file…", self.export_casa_region,
                     "Save the outline of the selected region, for CASA's tasks", "Ctrl+R", REGION_NEEDED)
        self._action(menu, "DS9 region file…", self.export_ds9_region,
                     "Save the outline of the selected region, for SAOImage DS9", needs=REGION_NEEDED)

    def _show_region_names(self):
        for page in self.tabs:
            for pane in page.panes:
                pane._region_layer.update()

    def _pane_with_regions(self):
        """The active pane, or None if there is no region on it, having said so."""
        pane = self._tab_to_export()
        if pane is not None and not pane.regions:
            self.statusBar().showMessage(REGIONS_NEEDED, 8000)
            return None
        return pane

    def _pane_with_selection(self):
        """The active pane, or None if none of its regions is selected, having
        said so (one off the image, or between its pixels, will do)."""
        pane = self._tab_to_export()
        if pane is not None and pane.selected_region is None:
            self.statusBar().showMessage(SELECTION_NEEDED, 8000)
            return None
        return pane

    # ---------------------------------------------------------- into a file
    def export_casa_region(self):
        """File > Save regions > The selected one, for CASA…"""
        self._export_one_region(CASA)

    def export_ds9_region(self):
        """File > Save regions > The selected one, for DS9…"""
        self._export_one_region(DS9)

    def _export_one_region(self, program):
        """The selected region, in a file for ``program``: for CASA in the
        pixels of the image unless another is chosen. For DS9 on the sky, but
        of an image in Solar X/Y, which it does not know, in its pixels."""
        pane = self._tab_with_region()
        if pane is None:
            return
        on_the_sky = program == DS9 and pane.native_view[0] != "solar"
        order = ("radec", "pixels", "solar") if on_the_sky else ("pixels", "radec", "solar")
        self._export_regions(
            pane, [pane.selected_region], [(program, frame) for frame in order],
            f"Save region for {program}", "region",
        )

    def export_all_regions(self):
        """File > Save regions > All regions…"""
        pane = self._pane_with_regions()
        if pane is None:
            return
        last = saved(LAST_KIND, "")
        kinds = sorted((*KINDS, (TABLE,)), key=lambda kind: " ".join(kind) != last)
        there = [region for region in pane.regions if not region.away]
        if not there:
            self.statusBar().showMessage(f"{pane.marks_note()}: there is none to save", 8000)
            return
        chosen = self._export_regions(pane, there, kinds, "Save regions", "regions")
        if chosen is not None:
            QSettings("SolarViewer", "SolarViewer").setValue(LAST_KIND, " ".join(chosen))

    def _export_regions(self, pane, these, kinds, title, suffix):
        """Ask for a file for ``these`` regions of ``pane``, of the first of
        ``kinds`` (keys of KINDS, or the TABLE) that its image can have, unless
        another is chosen, and write it. The kind it is of, or None."""
        image = region_image(pane)
        kinds = {
            CSV if kind == (TABLE,) else KINDS[kind]: kind
            for kind in kinds if kind == (TABLE,) or kind in KINDS and not image.without(kind[1])
        }
        name = f"{image_stem(pane.source_path())}_{suffix}{next(iter(kinds)).extensions[0]}"
        path, kind = self.ask_where_and_how(pane, title, name, *kinds)
        if path is None:
            return None
        if kinds[kind] == (TABLE,):
            return (TABLE,) if self._save_table(pane, path) else None
        program, frame = kinds[kind]
        specs = [spec_of(region) for region in these]
        with self._saving(pane, "the region" if len(specs) == 1 else "the regions"):
            text = run_in_thread(
                self, f"Writing {os.path.basename(path)}…", region_text, program, frame, specs, image
            )
            with whole_file(path) as partial, open(partial, "w", encoding="utf-8") as file:
                file.write(text)
            what = "It is" if len(specs) == 1 else "They are"
            left_out = len(pane.regions) - len(specs) if suffix == "regions" else 0
            self._saved(
                "Region" if len(specs) == 1 else regions(len(specs)),
                path,
                f"{what} in {'pixels of the image' if frame == 'pixels' else FRAMES[frame]}."
                + (f" Left out: {regions(left_out)} not on this image." if left_out else ""),
            )
            return program, frame
        return None

    # -------------------------------------------------------- out of a file
    def choose_regions(self):
        """Measure > Regions from a file…: choose a file, and put what is in it on
        the image."""
        pane = self._tab_to_export()
        if pane is None:
            return
        path, _filter = QFileDialog.getOpenFileName(
            self, "Regions from a file", pane.source_folder(), "Region files (*.crtf *.reg);;All files (*)"
        )
        if path:
            self.import_regions(path, pane)

    def import_regions(self, path, pane=None, refused=None):
        """Put the regions of the file ``path`` on the image of ``pane`` (the
        active one). Whether there were any (None if the user cancelled); of
        one of several files, ``refused`` takes why not."""
        pane = pane or self.tab_widget.currentWidget()
        name = os.path.basename(path)
        if pane is None or pane.current_image_data is None:
            say_image_needed(self)
            return False
        pane.page.player.stop()  # (they go on the image it leaves)
        try:
            found = run_in_thread(self, f"Reading {name}…", read_regions, path, region_image(pane), MOST)
        except Cancelled:
            self.statusBar().showMessage("Cancelled", 8000)
            return None
        except (OSError, ValueError) as e:
            why = f"{name}: {reason(e)}"
            if refused is None:
                show_error(self, "No region imported", why)
            else:
                refused.append((why, None))
            return False
        pane.add_regions(found.regions)
        count = len(found.regions)
        left_out = (
            f"Not taken: {_left_out_words(found.left_out)}. A region here is a rectangle or an ellipse, turned ones too."
            if found.left_out else ""
        )
        if count:
            pane.say_undoable(f"{regions(count)} from {name}", left_out)
        elif left_out:
            toast(self, f"No region from {name}", left_out, tone="warning")
        return bool(count)

    # ----------------------------------------------------- the numbers taken along
    def copy_region_numbers(self):
        """Copy, on the page Measure: the selected region, as a table of names,
        values and units."""
        pane = self._pane_with_selection()
        if pane is None:
            return
        region, found, unit = pane.selected_region, pane.measured(pane.selected_region), pane.value_unit()
        if not found.pixels:
            self.statusBar().showMessage(pane.info_label.text(), 8000)  # (why there are no numbers)
            return
        place, size = pane._region_place(region).splitlines()
        if "RA" in place:
            place += f" ({radec_system(pane._cached_fits_header, pane._cached_csys_record)})"
        lines = [f"{region.name} of {_image_words(pane)}", place, f"{size} · {pixel_count(found.pixels, found.values)}"]
        rows = [(key, found.statistics[key], unit) for key in IN_A_REGION if key in found.statistics]
        if np.isfinite(found.flux):
            rows.insert(0, (FLUX, found.flux, "Jy"))
        lines += [f"{NUMBERS[key][0]}\t{value:.9g}\t{unit}".rstrip() for key, value, unit in rows]
        if found.peak_at is not None:
            lines.append(f"{NUMBERS[PEAK_AT][0]}\t{pane.plain_place(*found.peak_at)}")
        QApplication.clipboard().setText("\n".join(lines) + "\n")
        toast(self, f"Numbers of {region.name} copied")

    def copy_regions_table(self):
        """Copy, over the table of the regions: all of them, for a spreadsheet."""
        pane = self._pane_with_regions()
        if pane is None:
            return
        from ..analysis.output import as_text

        QApplication.clipboard().setText(as_text(regions_sheet(pane)))
        toast(self, f"Table of {regions(len(pane.regions))} copied")

    def _save_table(self, pane, path):
        """Where all the regions of ``pane`` are and their numbers, as the CSV
        file ``path``. Whether it was written."""
        from ..analysis.output import write_csv

        sheet = regions_sheet(pane)
        with self._saving(pane, "the table"):
            with whole_file(path) as partial:
                write_csv(partial, sheet)
            self._saved("Table", path)
            return True
        return False

    # ------------------------------------------------------------ on the image
    def show_region_editor(self):
        """Type the name of the selected region, its place, its size and its angle."""
        pane = self._pane_with_selection()
        if pane is None:
            return
        if pane.selected_region.away:
            self.statusBar().showMessage(pane.info_label.text(), 8000)  # (it has no place to type)
            return
        pane.page.show_page("Measure")
        pane.measure_page.ensureWidgetVisible(pane.region_place)
        pane.region_place.begin()

    def clear_regions(self):
        """Measure > Delete all regions"""
        pane = self._pane_with_regions()
        if pane is not None:
            pane.clear_regions()


def is_region_file(path):
    """Whether ``path`` is named as a region file is."""
    return program_of(path) is not None
