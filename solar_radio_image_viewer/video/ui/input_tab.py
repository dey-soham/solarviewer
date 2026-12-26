"""
Input tab: the images (a series or one image) and their Stokes product.
"""

import os
import posixpath

from PyQt5.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QFileDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
)

from ...core.file_navigation import _own_pattern
from ...processing.planes import cube_of
from ...processing.stokes import SUN_RADIUS_ARCMIN, uses_rms
from ...ui.activity import ActivityLabel
from ...ui.geometry import fit_width_to_text
from ...ui.open_image import choose_image
from ...ui.recent_files import in_own_cache
from ...ui.stokes_picker import StokesPicker
from ...ui.widgets import NumberEdit, PathEdit, inline_unit, segmented
from ..frame_data import THRESHOLD, why_no_product
from .composite_source import NONE_TAKEN, OWN_PRODUCTS
from .helpers import (
    controls_row,
    enable_with_reason,
    form_group,
    hint,
    is_image,
    set_item_enabled,
    tab_page,
)


class InputTabMixin:
    """Input tab: the images (a series or one image) and their Stokes product. Mixed into VideoCreationDialog."""

    def _create_input_tab(self):
        """Input tab: folder, file pattern, sorting, Stokes. Returns the tab's scroll area."""
        scroll, layout = tab_page()
        _, form = form_group("Images", layout)
        layout.addStretch()

        # On this computer or on a server (ui.remote_source), and starting
        # from the main window's view
        use_view_btn = QPushButton("Use current view")
        use_view_btn.setEnabled(self._main_window is not None)
        use_view_btn.setToolTip(
            "Take the files, Stokes, colormap, stretch, range, coordinates, unit,\n"
            "visible area, overlays and contours of the image open in the main window,\n"
            "and its composite"
            if self._main_window is not None
            else "There is no main window to take it from"
        )
        use_view_btn.clicked.connect(self._use_current_view)
        images_on_row = self._create_images_on_row()
        images_on_row.layout().addWidget(use_view_btn)
        form.addRow(hint("Images on"), images_on_row)

        # A series of files, or one image for every frame, or the composite of
        # each time (the names are the keys of saved settings files)
        self.image_series_radio = QPushButton("Image series")
        self.image_single_radio = QPushButton("Single image")
        self.image_composite_radio = QPushButton("Composite")
        self.image_series_radio.setToolTip(
            "A folder and a file pattern: one frame for each image found"
        )
        self.image_single_radio.setToolTip(
            "The same image in every frame; the frames then follow the first\n"
            "contour layer that is a series"
        )
        enable_with_reason(self.image_composite_radio, False, "", NONE_TAKEN)
        source_group = QButtonGroup(self)
        sources = [self.image_series_radio, self.image_single_radio, self.image_composite_radio]
        for button in sources:
            button.setCheckable(True)
            source_group.addButton(button)
        self.image_series_radio.setChecked(True)
        form.addRow(hint("Show"), controls_row(segmented(sources, role="HeaderSegmented"), stretch=True))
        self.composite_label = QLabel()
        self.composite_label.setObjectName("SecondaryText")
        self.composite_label.setWordWrap(True)
        form.addRow(hint("Composite"), self.composite_label)

        self.input_directory_edit = PathEdit()
        self.input_directory_edit.setToolTip("The folder of the images: type, paste or choose it")
        self.input_directory_edit.setAccessibleName("Folder")
        browse = QPushButton("Browse…")
        browse.setToolTip("Choose the folder of the images")
        browse.clicked.connect(self.browse_input_directory)
        folder_row = controls_row((self.input_directory_edit, 1), browse)
        form.addRow(hint("Folder"), folder_row)

        self.input_pattern_edit = QLineEdit()
        self.input_pattern_edit.setAccessibleName("Pattern")
        self.input_pattern_edit.setPlaceholderText("For example *.fits, *_171*.fits or *.image (CASA)")
        self.input_pattern_edit.setToolTip(
            "Which files of the folder: * stands for any letters, ? for one"
        )
        scan = QPushButton("Scan")
        scan.setToolTip(
            "Read the folder and every header again: for images changed in place\n"
            "(files that come or go are noticed by themselves)"
        )
        scan.clicked.connect(self.preview_input_files)
        pattern_row = controls_row((self.input_pattern_edit, 1), scan)
        form.addRow(hint("Pattern"), pattern_row)
        for edit in (self.input_directory_edit, self.input_pattern_edit):
            edit.returnPressed.connect(self.preview_input_files)
        self.input_directory_edit.editingFinished.connect(
            lambda: self._suggest_output(self.input_directory_edit.text().strip())
        )

        self.sort_combo = QComboBox()
        self.sort_combo.addItems(["Filename", "Date/Time", "Extension"])
        self.sort_combo.setAccessibleName("Sort by")
        self.sort_combo.setToolTip(
            "The order of the frames\n"
            "Filename: by name, numbers in it as numbers (2 before 10)\n"
            "Date/Time: when each image was observed\n"
            "Extension: the kinds of file one after the other"
        )
        form.addRow(hint("Sort by"), self.sort_combo)

        self.single_image_edit = PathEdit()
        self.single_image_edit.setPlaceholderText("FITS or CASA image shown in every frame")
        self.single_image_edit.setToolTip("The image shown in every frame: type, paste or choose it")
        single_browse = QPushButton("Browse…")
        single_browse.setToolTip("Choose a FITS file or CASA image")
        single_browse.clicked.connect(self._browse_single_image)
        self.single_image_row = controls_row((self.single_image_edit, 1), single_browse)
        form.addRow(hint("Image"), self.single_image_row)

        # What was found: a line of muted text (a framed status line would
        # read as one more field)
        self.files_found_label = ActivityLabel("No files found yet")
        self.files_found_label.label.setObjectName("SecondaryText")
        self.files_found_label.label.setWordWrap(True)
        self._found_in = None  # (server, folder, pattern) that it is about
        form.addRow(hint(""), self.files_found_label)

        form.addRow(hint("Stokes"), self._create_stokes_row())

        def show_image_source(*_):
            single = self.image_single_radio.isChecked()
            if single and not self.single_image_edit.text().strip():
                self.single_image_edit.setText(self.reference_image or "")  # (the frame shown)
            for controls in (folder_row, pattern_row, self.sort_combo, self.files_found_label):
                form.show_row(controls, not single)
            form.show_row(self.single_image_row, single)
            form.show_row(self.composite_label, self.image_composite_radio.isChecked())

        show_image_source()
        for button in sources:
            for follow in (show_image_source, self._follow_composite, self.schedule_preview):
                button.toggled.connect(lambda on, follow=follow: on and follow())
        return scroll

    # ---------- The Stokes product ----------

    def _create_stokes_row(self):
        """The product shown, with what the ratios need, as in the main
        window's bar."""
        self.stokes_picker = StokesPicker()
        self.stokes_combo = self.stokes_picker.combo
        self.rms_box = None  # (x1, x2, y1, y2), or None: along the bottom

        self.threshold_edit = NumberEdit(THRESHOLD)
        fit_width_to_text(self.threshold_edit, "000σ")
        inline_unit(self.threshold_edit, "σ")
        self.sun_radius_edit = NumberEdit(SUN_RADIUS_ARCMIN)
        fit_width_to_text(self.sun_radius_edit, "0000′")
        inline_unit(self.sun_radius_edit, "′")
        self._ratio_words = hint("Threshold"), hint("Within")
        for words, edit in zip(self._ratio_words, (self.threshold_edit, self.sun_radius_edit)):
            edit.setAccessibleName(words.text())
        row = controls_row(
            self.stokes_picker, self._ratio_words[0], self.threshold_edit,
            self._ratio_words[1], self.sun_radius_edit, stretch=True,
        )
        self.stokes_picker.productShown.connect(self._follow_stokes)
        self._follow_stokes()
        return row

    def _follow_stokes(self, *_):
        """Threshold and Within are for the ratios and the angle only."""
        used = uses_rms(self.stokes_combo.currentText())
        box = "along the bottom of the image"
        if self.rms_box:
            box = "x {}–{}, y {}–{} px, as in the main window".format(*self.rms_box)
        for widget in (self._ratio_words[0], self.threshold_edit):
            enable_with_reason(
                widget,
                used,
                "Lfrac, Vfrac, Q/I, U/I, U/V and PANG are left blank where what they are\n"
                f"made from is below this many times the RMS (σ), measured in a box\n({box})",
                "Used by Lfrac, Vfrac, Q/I, U/I, U/V and PANG only",
            )
        for widget in (self._ratio_words[1], self.sun_radius_edit):
            enable_with_reason(
                widget,
                used,
                "How far from the Sun's centre Lfrac, Vfrac, Q/I, U/I, U/V and PANG are\n"
                "shown, in arcminutes; 0 for the whole image",
                "Used by Lfrac, Vfrac, Q/I, U/I, U/V and PANG only",
            )

    def _show_product(self, stokes):
        """Choose the Stokes product ``stokes``, a correlation (RR, XX...) too,
        which are offered once the images are known to have them."""
        if self.stokes_combo.findText(stokes) < 0:
            self.stokes_picker.offer_correlations([stokes])
        self.stokes_combo.setCurrentText(stokes)

    def _set_rms_box(self, box):
        self.rms_box = tuple(int(v) for v in box) if box else None
        self._follow_stokes()

    def _offer_products(self, facts):
        """Offer the Stokes products that some of the images have, and grey
        the others. ``facts``: a frame_data.ImageFacts for each kind of image
        there is (none: not known yet)."""
        if self._paints_composite():
            self.stokes_picker.offer_none(OWN_PRODUCTS)
            return
        combo, shown = self.stokes_combo, self.stokes_combo.currentText()
        planes = list(dict.fromkeys(plane for one in facts for plane in one.stokes))
        # (the product shown stays, also when these images do not have it)
        self.stokes_picker.offer_correlations([*planes, *({shown} - set(planes))])
        was_blocked = combo.blockSignals(True)
        combo.setCurrentText(shown)
        combo.blockSignals(was_blocked)
        for index in range(combo.count()):
            reasons = [why_no_product(combo.itemText(index), one.stokes) for one in facts]
            why = reasons[0] if reasons and all(reasons) else ""
            set_item_enabled(combo, index, not why, f"The image {why}")

    # ---------- The files ----------

    def get_smart_start_directory(self, *paths):
        """The folder a file dialog starts in: the first there is among those
        of ``paths``, the frame shown, the Input tab's folder, the main
        window's image and the working folder; else the home folder. Never
        one of the application's cache, which clearing the cache empties."""
        candidates = [*paths, self.reference_image, self.input_directory_edit.text().strip(), self.current_file]
        for path in candidates:
            if not path:
                continue
            path = cube_of(path)[0]
            folder = os.path.dirname(path) if os.path.isfile(path) or is_image(path) else path
            if os.path.isdir(folder) and not in_own_cache(folder):
                return folder
        try:
            return os.getcwd()
        except OSError:  # (it is gone)
            return os.path.expanduser("~")

    def browse_input_directory(self):
        """Browse for input directory"""
        if self.remote is not None:
            folder = self._pick_remote("folder", self.input_directory_edit.text())
            if folder:
                self.input_directory_edit.setText(folder)
            return
        folder = QFileDialog.getExistingDirectory(
            self,
            "Select input folder",
            self.get_smart_start_directory(self.input_directory_edit.text().strip()),
        )
        if folder:
            self.input_directory_edit.setText(folder)
            self._suggest_pattern(folder)
            self._suggest_output(folder)

    def _suggest_pattern(self, folder):
        """Fill an empty Pattern with that of the images in ``folder``, by the
        names there."""
        if self.input_pattern_edit.text().strip():
            return
        try:
            names = sorted(os.listdir(folder))
        except OSError:
            return  # (the preview says why)
        for extension in (".fits", ".fts", ".fit", ".fits.gz", ".fits.fz", ".image"):
            name = next((name for name in names if name.lower().endswith(extension)), None)
            if name:
                self.input_pattern_edit.setText(_own_pattern(name))
                return

    def preview_input_files(self):
        """Find the images matching the input pattern and preview them: reads
        the folder again, on the planner's thread (see _on_scanned)."""
        if self.remote is not None:
            self.files_found_label.start(f"Reading the folder on {self.remote.label}…")
        elif not self.input_directory_edit.text() or not self.input_pattern_edit.text():
            QMessageBox.warning(
                self,
                "Incomplete input",
                "Enter both a folder and a file pattern.",
            )
            return
        else:
            self.files_found_label.start("Scanning the folder…")
        self._scanning = True
        self._planner.forget()
        self.schedule_preview(delay=0)

    def _on_scanned(self, plan):
        """Say what a plan found in the Input tab's folder; after a Scan, in a
        box if it found nothing."""
        scanning, self._scanning = self._scanning, False
        label = self.files_found_label
        self._found_in = self.remote, self.input_directory_edit.text().strip(), self.input_pattern_edit.text()
        if plan.input_problem:
            title, text = plan.input_problem
            if scanning and self.remote is None:
                label.stop(title)
                self.create_btn.setEnabled(False)
                self.create_btn.setToolTip(text)
                QMessageBox.warning(self, title, text)
            else:
                label.stop(title if self.remote is not None else text.splitlines()[0])
            return
        if not plan.input_files:
            label.stop("")  # (a single image)
            return

        def counted(number, what):
            return f"{number:,} {what}{'' if number == 1 else 's'}"

        text = f"Found {counted(len(plan.input_files), 'image')} matching the pattern"
        if self.remote is not None:
            text += f" on {self.remote.label}"
        notes = [f"{plan.casa:,} CASA"] if plan.casa else []
        unticked = sum(path in self._excluded_frames for path in plan.input_files)
        if unticked:
            notes.append(f"{len(plan.input_files) - unticked:,} ticked on the Frames tab")
        if plan.others:
            notes.append(f"{counted(plan.others, 'other file')} left out")
        if notes:
            text += f" ({', '.join(notes)})"
        if plan.planes:
            text += f": {plan.planes}"
        if plan.out_of_order:
            text += ". Their times go back and forth: sort by Date/Time to have them in order"
        label.stop(text)

    def _browse_single_image(self):
        if self.remote is not None:
            path = self._pick_remote("file", posixpath.dirname(self.single_image_edit.text()))
        else:
            path = choose_image(
                self,
                "Select the image",
                self.get_smart_start_directory(self.single_image_edit.text().strip()),
            )
        if path:
            self.single_image_edit.setText(path)
