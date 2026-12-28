"""
What a video is of: the line at the head of the window, and the card that its
"Change…" opens, with the folder, the files and their Stokes product.
"""

import os
import posixpath

from PyQt5.QtWidgets import QButtonGroup, QComboBox, QLabel, QLineEdit, QPushButton

from ...core.file_navigation import _own_pattern
from ...processing.planes import cube_of
from ...processing.stokes import SUN_RADIUS_ARCMIN, uses_rms
from ...ui.activity import ActivityLabel
from ...ui.card import Card
from ...ui.geometry import fit_width_to_text
from ...ui.open_image import choose_folder, choose_image
from ...ui.product_names import product_words
from ...ui.recent_files import in_own_cache
from ...ui.stokes_picker import StokesPicker
from ...ui.widgets import NumberEdit, PathEdit, inline_unit, link_button, segmented
from ...utils.words import counted
from ..frame_data import THRESHOLD, why_no_product
from ..titles import file_name, span_text
from .composite_source import OWN_PRODUCTS
from .helpers import beside, is_image, offer, set_item_enabled

NO_IMAGES = "No images yet"
CARD_WIDTH = 400


class ImagesMixin:
    """What the video is of. Mixed into VideoCreationDialog."""

    def _make_images_card(self):
        card = self.images_card = Card("Images", self, width=CARD_WIDTH)

        # A series of files, or one image for every frame, or the composite of
        # each time (the names are the keys of saved settings files)
        self.image_series_radio = QPushButton("A folder")
        self.image_single_radio = QPushButton("One image")
        self.image_composite_radio = QPushButton("The composite")
        self.image_series_radio.setToolTip("Images of a folder, one after another")
        self.image_single_radio.setToolTip(
            "The same image in every frame, under contours that go on in time:\n"
            "those of a folder, chosen under Contours"
        )
        self.image_composite_radio.setToolTip(
            "The composite of the main window: each image of a folder with the others of its time"
        )
        source_group = QButtonGroup(self)
        sources = [self.image_series_radio, self.image_single_radio, self.image_composite_radio]
        for button in sources:
            button.setCheckable(True)
            source_group.addButton(button)
        self.image_series_radio.setChecked(True)
        card.add_row("Video of", segmented(sources, stretch=True))
        self.composite_label = QLabel()
        self.composite_label.setObjectName("Label")
        self.composite_label.setWordWrap(True)
        self._composite_words = card.add_row("Composite", self.composite_label)

        self._images_on_row = self._make_images_on_row()  # (ui.remote_source)
        words = card.add_row("On", self._images_on_row)
        for widget in (words, self._images_on_row):
            widget.setVisible(self._main_window is not None)

        self.input_directory_edit = PathEdit()
        self.input_directory_edit.setToolTip("The folder of the images: type, paste or choose it")
        self.input_directory_edit.setAccessibleName("Folder")
        self.browse_button = link_button("Choose…", lambda: card.ask(self.browse_input_directory), flush=True)
        self.browse_button.setToolTip("Choose the folder of the images")
        folder_row = beside((self.input_directory_edit, 1), self.browse_button)
        folder = card.add_row("Folder", folder_row), folder_row

        self.input_pattern_edit = QLineEdit()
        self.input_pattern_edit.setAccessibleName("Files")
        self.input_pattern_edit.setPlaceholderText("*.fits, *_171*.fits or *.image (CASA)")
        self.input_pattern_edit.setToolTip(
            "Which files of the folder: * stands for any letters, ? for one"
        )
        files = card.add_row("Files", self.input_pattern_edit), self.input_pattern_edit
        for edit in (self.input_directory_edit, self.input_pattern_edit):
            edit.returnPressed.connect(self.preview_input_files)
        self.input_directory_edit.editingFinished.connect(
            lambda: self._suggest_pattern(self.input_directory_edit.text().strip())
        )

        self.sort_combo = QComboBox()
        offer(self.sort_combo, (
            ("Time", "date/time", "Date/Time"), ("Name", "filename", "Filename"),
            ("Kind of file", "extension", "Extension"),
        ))
        self.sort_combo.setAccessibleName("In order of")
        self.sort_combo.setToolTip(
            "The order of the images in the video: when each was observed, or\n"
            "by name, numbers in it as numbers (2 before 10)"
        )
        order = card.add_row("In order of", self.sort_combo), self.sort_combo

        self.single_image_edit = PathEdit()
        self.single_image_edit.setAccessibleName("Image")
        self.single_image_edit.setPlaceholderText("FITS or CASA image")
        self.single_image_edit.setToolTip("The image of every frame: type, paste or choose it")
        self.browse_single_button = link_button("Choose…", lambda: card.ask(self._browse_single_image), flush=True)
        self.browse_single_button.setToolTip("Choose a FITS file or CASA image")
        self.single_image_row = beside((self.single_image_edit, 1), self.browse_single_button)
        single_words = card.add_row("Image", self.single_image_row)

        # What was found, and what of it is worth knowing
        self.files_found_label = ActivityLabel("No files found yet")
        self.files_found_label.label.setObjectName("Hint")
        self.files_found_label.label.setWordWrap(True)
        self._found_in = None  # (server, folder, pattern) that it is about
        self.scan_button = link_button("Read again", self.preview_input_files, flush=True)
        self.scan_button.setToolTip(
            "Read the folder and every header again: for images changed in place\n"
            "(files that come or go are noticed by themselves)"
        )
        found_row = beside((self.files_found_label, 1), self.scan_button)
        found = card.add_row("", found_row), found_row

        self._make_stokes_rows(card)

        def show_image_source(*_):
            single = self.image_single_radio.isChecked()
            if single and not self.single_image_edit.text().strip():
                self.single_image_edit.setText(self.reference_image or "")  # (the frame shown)
            for widget in (*folder, *files, *order, *found):
                widget.setVisible(not single)
            for widget in (single_words, self.single_image_row):
                widget.setVisible(single)
            for widget in (self._composite_words, self.composite_label):
                widget.setVisible(self.image_composite_radio.isChecked())

        show_image_source()
        for button in sources:
            for follow in (show_image_source, self._follow_composite, self.schedule_preview):
                button.toggled.connect(lambda on, follow=follow: on and follow())

    def _open_images_card(self):
        self._update_images_on()
        self.images_card.open_at(self.head.change_button, "below")
        self.input_directory_edit.setCursorPosition(0)

    # ---------- What the head of the window says ----------

    def _say_folder(self, spec, where):
        """Until the headers of another folder are read, the head says which it is."""
        if self._found_in and self._found_in[:2] == (spec.remote, spec.folder) or spec.single or not spec.folder:
            return
        name = os.path.basename(spec.folder.rstrip("/"))
        self.set_subject(f"{name}{where}", self._open_images_card)
        self.setWindowTitle(f"{name} — {self.TITLE}")

    def _say_subject(self, plan):
        """The head says which images the video is of: how many, from when to when,
        where they are from, and what of them is shown."""
        files, name = plan.input_files, os.path.basename(self.input_directory_edit.text().strip().rstrip("/"))
        span = plan.span
        if self.image_single_radio.isChecked():
            path = self.single_image_edit.text().strip()
            facts = [f"{file_name(path)} in every frame"] if path else []
            name = file_name(path) if path else ""
        else:
            facts = [counted(len(files), "image")] if files else []
            used = [path for path in files if path not in self._excluded_frames]
            if 0 < len(used) < len(files):  # (those that were selected in All images, say)
                facts, span = [f"{len(used):,} of {facts[0]}"], plan.updates.get("frame_times") or span
        if facts:
            facts.append(span_text(span))
            if self._paints_composite():  # (of more than its images' own frequency)
                facts.append(self.viewer_composite["name"])
            else:
                facts += [plan.source, product_words(self.stokes_combo.currentText())]
            if self.remote is not None:
                facts.append(f"on {self.remote.label}")
        else:
            facts = [NO_IMAGES]
        self.set_subject(
            " · ".join(filter(None, facts)), self._open_images_card, "Change…" if files or plan.files else "Choose images…"
        )
        self.head.change_button.setToolTip("The folder and the files, on this computer or a server, and what of them is shown")
        self.setWindowTitle(f"{name} — {self.TITLE}" if name else self.TITLE)

    # ---------- The Stokes product ----------

    def _make_stokes_rows(self, card):
        """The product shown, with what the ratios need, as in the main window."""
        self.stokes_picker = StokesPicker()
        self.stokes_combo = self.stokes_picker.combo
        self.rms_box = None  # (x1, x2, y1, y2), or None: along the bottom
        card.add_row("Stokes", self.stokes_picker)

        self.threshold_edit = NumberEdit(THRESHOLD)
        fit_width_to_text(self.threshold_edit, "000σ")
        inline_unit(self.threshold_edit, "σ")
        self.sun_radius_edit = NumberEdit(SUN_RADIUS_ARCMIN)
        fit_width_to_text(self.sun_radius_edit, "0000′")
        inline_unit(self.sun_radius_edit, "′")
        self._ratio_rows = []
        for words, edit in (
            ("Blank where weaker than", self.threshold_edit),
            ("Blank further from the Sun than", self.sun_radius_edit),
        ):
            edit.setAccessibleName(words)
            row = beside(words, "", edit)
            row.layout().setStretch(1, 1)
            self._ratio_rows.append(card.add_wide(row))
        self.stokes_picker.productShown.connect(self._follow_stokes)
        self._follow_stokes()

    def _follow_stokes(self, *_):
        """What is blank matters to the ratios and the angle only."""
        for row in self._ratio_rows:
            row.setVisible(uses_rms(self.stokes_combo.currentText()) and not self._paints_composite())
        box = "along the bottom of the image"
        if self.rms_box:
            box = "x {}–{}, y {}–{} px, as in the main window".format(*self.rms_box)
        self.threshold_edit.setToolTip(
            "Ratios (L/I, V/I…) and the angle are left blank where what they are\n"
            f"made from is below this many times the noise (σ), measured in a box\n({box})"
        )
        self.sun_radius_edit.setToolTip(
            "How far from the Sun's centre ratios (L/I, V/I…) and the angle are\n"
            "shown, in arcminutes; 0 for the whole image"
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
        of ``paths``, the frame shown, the folder of the images, the main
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
        """Choose the folder of the images."""
        if self.remote is not None:
            folder = self._pick_remote("folder", self.input_directory_edit.text())
            if folder:
                self.input_directory_edit.setText(folder)
                self.preview_input_files()
            return
        start = self.get_smart_start_directory(self.input_directory_edit.text().strip())
        folder = choose_folder(self, "Choose the folder of the images", start)
        if folder:
            self._show_folder(folder)
            self.preview_input_files()

    def _show_folder(self, folder):
        """The video is of the images of ``folder``."""
        self.input_directory_edit.setText(folder)
        self._suggest_pattern(folder)

    def _suggest_pattern(self, folder):
        """Without any Files said, they are those named as the first image in
        ``folder``."""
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
        """Find the images and preview them: reads the folder again, on the
        planner's thread (see _on_scanned)."""
        self.files_found_label.start(
            f"Reading the folder on {self.remote.label}…" if self.remote is not None else "Reading the folder…"
        )
        self._planner.forget()
        self._preview_renderer.forget()
        self.schedule_preview(delay=0)

    def _on_scanned(self, plan):
        """Say what a plan found in the folder."""
        label = self.files_found_label
        self._found_in = self.remote, self.input_directory_edit.text().strip(), self.input_pattern_edit.text()
        if plan.input_problem:
            title, text = plan.input_problem
            label.stop(title if self.remote is not None else text.splitlines()[0])
            return
        if not plan.input_files:
            label.stop("")  # (a single image)
            return
        all_casa = plan.casa == len(plan.input_files)
        text = f"{counted(len(plan.input_files), 'CASA image' if all_casa else 'image')} found"
        if self.remote is not None:
            text += f" on {self.remote.label}"
        notes = [f"{plan.casa:,} of them CASA"] if plan.casa and not all_casa else []
        if plan.others:
            notes.append(f"{counted(plan.others, 'other file')} left out")
        text = ", ".join([text, *notes])
        if plan.planes:
            text += f": {plan.planes}"
        if plan.out_of_order:
            text += ". Their times go back and forth: take them in order of time"
        label.stop(text)

    def _browse_single_image(self):
        if self.remote is not None:
            path = self._pick_remote("file", posixpath.dirname(self.single_image_edit.text()))
        else:
            path = choose_image(
                self,
                "Choose the image",
                self.get_smart_start_directory(self.single_image_edit.text().strip()),
            )
        if path:
            self.single_image_edit.setText(path)
