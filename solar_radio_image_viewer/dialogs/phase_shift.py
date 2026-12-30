"""
Tools > Move the Sun to its place…: new files of images whose coordinates are moved so
that the Sun is where it was in truth (its phase centre is shifted). The ionosphere, or a
calibration without a good position, leaves it beside that.

The window shows the Sun of one image and a ring, its disk at its place (ui/sun_preview.py),
and how far one is from the other. Where the Sun is seen is found as soon as there is an
image, by a fit or as the middle of its emission, or the user drags it into the ring. All
the images move by what the one shows, or each by its own shift. What is worked out and
written is in processing/sun_shift.py.
"""

import math
import os
import re
from functools import partial

import matplotlib
import numpy as np
from PyQt5 import sip
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QCheckBox, QGridLayout, QHBoxLayout, QSizePolicy, QToolButton, QVBoxLayout, QWidget

from ..processing import sun_shift
from ..processing.norms import stretch_norm
from ..processing.ranges import compute_range, display_range
from ..processing.series_pool import series_pool
from ..processing.sun_shift import shift_by_itself, shift_image, way_of
from ..processing.temp_files import session_folder
from ..remote.browser_parts import elide_name, where_it_differs, where_they_differ
from ..ui.activity import Spinner
from ..ui.batch import processes_at_once
from ..ui.batch_window import APART, SMALL, TOGETHER, BatchWindow, FittedText, Waits, with_short_path
from ..ui.download_parts import LinkText, ask_in_background, escaped, role_label
from ..ui.files_table import MADE
from ..ui.geometry import bring_forward
from ..ui.icons import set_icon
from ..ui.images_choice import ONE, base
from ..ui.looks import usual_look
from ..ui.open_image import choose_image
from ..ui.styles import SPACE_L, SPACE_M, SPACE_S, SPACE_XL, SPACE_XS, set_tone, theme_manager, themed
from ..ui.sun_preview import SunPreview
from ..ui.widgets import DecimalSpinBox, ElidedLabel, as_typed, hint, joined, link_button, segmented
from ..ui.work_window import NAMES, set_role
from ..utils.words import counted

NAME = "Move the Sun to its place"
NAMED = "centered_*.fits"  # suggested for the moved images
FIT, MASS, HAND = range(3)  # how the Sun is found
BEFORE, AFTER = range(2)
THIS, EACH = range(2)  # by which shift the images move
MOST_SAID = 8  # images of which the tooltip says why they cannot be moved


def far(arcsec):
    """"1.2°", "5.2′", "38″"."""
    if not math.isfinite(arcsec):  # (what was found is beside the sky: in a corner of an image that has all of it)
        return "a long way"
    if arcsec >= 60:
        return f"{arcsec / 3600:.1f}°" if arcsec >= 7200 else f"{arcsec / 60:.1f}′"
    return f"{arcsec:.0f}″" if arcsec >= 10 else f"{arcsec:.1f}″"


def along(way, is_solar):
    """The ``way`` of the Sun (arcsec to the east and to the north, or along Solar X
    and Solar Y) in words."""
    if not np.isfinite(way).all():
        return far(math.nan)
    if is_solar:
        return " and ".join(f"{size:.0f}″ in {axis}".replace("-", "−") for size, axis in zip(way, ("Solar X", "Solar Y")))
    sides = ("west", "east"), ("south", "north")
    said = [f"{far(abs(size))} {forth if size > 0 else back}" for size, (back, forth) in zip(way, sides) if abs(size) >= 0.05]
    return " and ".join(said) or far(0)


def coloured(values):
    """``values`` [row, column] in the colours that images open in, [row, column, RGBA]."""
    stretch, cmap, gamma = usual_look()
    norm = stretch_norm(stretch, *display_range(*compute_range(values, "minmax")), gamma, values)
    return matplotlib.colormaps[cmap](norm(np.ma.masked_invalid(values)), bytes=True)


class ImageName(ElidedLabel):
    """The name of an image, of which one sees what ``tells`` it from the others of its
    folder (elide_name) where there is no room for all of it."""

    tells = 0, 0

    def elided(self, mode, width):
        return elide_name(self.fullText(), self.fontMetrics(), max(0, width - 2), self.tells)


class SunPage(QWidget):
    """The Sun of one image and its place, in a picture and in words, and in a line what a
    run makes (it is a page of a BatchWindow: see FilesPage)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._column = column = QVBoxLayout(self)
        column.setSpacing(SPACE_M)
        head = QHBoxLayout()
        head.setSpacing(SPACE_S)
        self.title = ElidedLabel(role="Title", mode=Qt.ElideRight)
        self.title.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        self.spinner = Spinner(16)
        head.addWidget(self.title)
        head.addWidget(self.spinner, 0, Qt.AlignVCenter)
        head.addStretch()
        words = QVBoxLayout()
        words.setSpacing(SPACE_XS)
        words.addLayout(head)
        self.said = LinkText()
        words.addWidget(self.said)
        column.addLayout(words)
        self.preview = SunPreview()
        self.preview.setToolTip("Drag the image to put the Sun into the ring by hand")
        self.sides = segmented(("Before", "After"))
        self.sides.setAccessibleName("The image before and after")
        self.sides.hide()  # (until there is one)
        for at, tip in enumerate(("The image as it is", "The image as it will be")):
            self.sides.layout().itemAt(at).widget().setToolTip(tip)
        over = QVBoxLayout(self.preview)
        over.setContentsMargins(SPACE_S, SPACE_S, SPACE_S, SPACE_S)
        over.addWidget(self.sides, 0, Qt.AlignRight | Qt.AlignTop)
        column.addWidget(self.preview, 1)

        self._grid = grid = QGridLayout()
        grid.setVerticalSpacing(0)  # (the space is above and below the words: rows with buttons and without are of one height)
        grid.setColumnStretch(1, 1)
        self.image = ImageName()
        self.back_button, self.on_button = self._step("chevron-left", "The image before"), self._step("chevron-right", "The next image")
        self.other_link = link_button("Another…", flush=True)
        self.other_link.setToolTip("Find the Sun in another image, which need not be one of these")
        self._image_row = QWidget()
        shown = QHBoxLayout(self._image_row)
        shown.setContentsMargins(0, 0, 0, 0)
        shown.setSpacing(SPACE_XS)
        shown.addWidget(self.image, 1)
        for button in (self.back_button, self.on_button, self.other_link):
            shown.addWidget(button)
        self.place, self.files = FittedText(), FittedText()
        self._names = []
        for row, (name, value) in enumerate((("Image", self._image_row), ("Its place", self.place), ("New files", self.files))):
            label = role_label(name, "Label")
            for one in (label, value)[: 2 if row else 1]:  # (the buttons have that height)
                one.setContentsMargins(0, SPACE_XS, 0, SPACE_XS)
            self._names.append(label)
            grid.addWidget(label, row, 0, Qt.AlignTop)
            grid.addWidget(value, row, 1)
        column.addLayout(grid)
        column.addStretch()  # (the picture takes all there is, while there is one)
        self._sun = "", ""  # what is said of the Sun, and the link after it
        self._place = "…", ""  # (its row has its place from the beginning)
        self._put = {}  # name -> (what is said of the new files, what is said beside it, its tone)
        self._cannot = {}  # image -> why there will be no new file of it
        self._count = self._more = ""
        self._tone = None  # of the count
        self._beside = False  # whether there is one new file, beside its image
        self._small = None  # whether there is room for a part of it only
        themed(self, self._write)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        small = self.width() < SMALL[0] or self.height() < SMALL[1]
        if small == self._small:
            return
        self._small = small
        beside, above = (SPACE_L, SPACE_M) if small else (SPACE_XL, SPACE_L)
        self._column.setContentsMargins(beside, above, beside, above)
        self._grid.setHorizontalSpacing(0 if small else SPACE_M)
        self._grid.setColumnMinimumWidth(0, 0 if small else NAMES)
        set_role(self.title, "Heading" if small else "Title")
        self._write()

    @staticmethod
    def _step(name, tip):
        button = QToolButton()
        button.setObjectName("RowButton")
        button.setFixedSize(24, 24)
        button.setToolTip(tip)
        button.setAccessibleName(tip)
        set_icon(button, name, 16)
        return button

    # ------------------------------------------------------------------- the Sun
    def say_sun(self, title, said, tone=None, busy=False, link=""):
        """``link``: words after what is ``said``, to press (``said.linkActivated``)."""
        self.title.setFullText(title)
        self.spinner.setVisible(busy)
        set_tone(self.said, tone)
        self._sun = said, link
        self._write()
        self.said.setVisible(bool(said))

    def say_image(self, name, steps, another, tells):
        """The image shown is called ``name`` ("": the head of the window says it already):
        there are others to step to, back and on (``steps``, None: none), from which one sees
        what ``tells`` it (elide_name), and ``another`` can be chosen."""
        self.image.tells = tells
        self.image.setFullText(name)
        self._image_row.setVisible(bool(name))
        self._write()
        for button, can in zip((self.back_button, self.on_button), steps or (False, False)):
            button.setVisible(steps is not None)
            button.setEnabled(can)
        self.other_link.setVisible(another)

    def say_place(self, text, aside=""):
        self._place = text, aside
        self._write()

    def show_sun(self, seen):
        """``seen`` is the Sun of the image, None if there is none to show."""
        self.preview.show_sun(seen, None if seen is None else coloured(seen.picture))
        for widget in (self.preview, self.sides):
            widget.setVisible(seen is not None)
        if seen is None:
            self.say_place("")

    # -------------------------------------------------------------- the new files
    def say_ready(self, count, said, tasks, _reading):
        image, output, *_ = tasks[0]
        self._count = base(output) if len(tasks) == 1 else count
        self._beside = len(tasks) == 1 and os.path.dirname(output) == os.path.dirname(image)
        self._more = f"{said[:1].lower()}{said[1:]}"
        self._names[2].setText("New file" if len(tasks) == 1 else "New files")
        self._tone = None
        self._write()

    def say_done(self, moved):
        """The one new file is there."""
        self.say_sun("The Sun is at its place now", moved)
        self._more, self._put = "", {"Folder": (self._put["Folder"][0], "", None)}
        self._write()

    def say_problem(self, _count, said, tone):
        self._count, self._more, self._beside, self._tone = said, "", False, tone
        self._write()

    def say_waits(self, count, said, tone, busy):
        self._count = self._more = ""
        self.say_sun(count, said, tone, busy)
        self._write()

    def say_cannot(self, cannot):
        self._cannot = cannot
        self._write()

    def put(self, name, text="", aside="", tone=None):
        self._put[name] = text, aside, tone
        self._write()

    def _write(self, palette=None):
        palette = palette or theme_manager.palette
        said, link = self._sun
        self.said.setTextFormat(Qt.RichText if link else Qt.PlainText)
        look = f"color: {palette['accent_text']}; text-decoration: none"
        self.said.setText(f'{escaped(said)} <a href="#" style="{look}">{link}</a>' if link else said)
        place, seen_from = self._place
        self.place.say(place, [(seen_from, None)], palette)
        folder, aside, tone = self._put.get("Folder", ("", "", None))
        there, left = (self._put.get(name, ("",))[0] for name in ("There already", "Left out"))
        refused = bool(tone and not aside)  # (nothing can be written there, and ``folder`` says why)
        where = "" if self._beside or not self._count else base(folder)  # (its path stands under Save in)
        asides = []
        if tone or not self._small:
            asides.append((aside, tone))
        if not self._small:
            asides += [("beside the image" if self._beside else "", None), (self._more, None)]
        if there:
            asides.append(("there already" if there == "The file" else f"{there[0].lower()}{there[1:]} there already", None))
        if left:
            asides.append((f"{left} left out, made by an earlier run", None))
        if self._cannot:
            asides.append((f"{counted(len(self._cannot), 'image')} cannot be moved", "warning"))
        tone = tone if refused else self._tone
        set_tone(self.files, tone)
        self.files.warn(tone == "warning")
        said = [f"{base(image)}: {why}" for image, why in self._cannot.items()]
        more = [f"… and {len(said) - MOST_SAID:,} more"] if len(said) > MOST_SAID else []
        self.files.setToolTip(as_typed("\n".join(filter(None, (folder, *said[:MOST_SAID], *more)))))
        count = self._count

        def shortened(metrics, room):
            within = metrics.elidedText(where, Qt.ElideMiddle, room - metrics.horizontalAdvance("in "))
            return elide_name(count, metrics, room) + (f" in\u00a0{joined(within, at='…-')}" if where else "")

        if refused:  # (a sentence, which takes its lines)
            self.files.say(partial(with_short_path, folder), (), palette)
        else:
            self.files.say(count if self._tone else shortened, asides, palette)
        self._names[0].setVisible(bool(self.image.fullText()) and not self._small)
        for label, value, shown in zip(self._names[1:], (self.place, self.files), (self._place[0] and not self._small, self._count)):
            label.setVisible(bool(shown) and not self._small)
            value.setVisible(bool(shown))


class PhaseShiftDialog(BatchWindow):
    """The window. ``plane`` is the Plane (processing.planes) of ``image`` that is on
    screen: of a cube the Sun is found in that one, and the whole of it is moved."""

    NAME = NAME
    VERB, DOING, DONE = "Move the Sun", "Moving the Sun", "moved"
    AGAIN, GO_ON = "Move it again", "Move the rest"
    LACKS = False
    WHAT_FOR = (
        "The ionosphere, or a calibration without a good position, leaves the Sun beside its place.\n"
        "Here new files are made of your images, with the Sun where it was in truth"
    )

    def __init__(self, parent=None, image=None, note="", plane=None):
        self._plane = plane
        self._seen = None  # the Sun of the image shown (a Seen), or why there is none (an exception)
        self._asked = None  # what that is, or will be, the answer to
        self._other = None  # the image to show, if not the one on screen or the first: (for which images, its path)
        self._warning = ""  # what the banner said last
        self._by_hand = 0.0, 0.0  # how far the user has moved the Sun, in pixels
        self._at_place = False  # the shift found is less than a pixel
        self._ways = {}  # of a run in which each image has its own shift: output -> how far, in arcsec
        super().__init__(parent, image, "move the sun", note)

        self.method = segmented(("Gaussian fit", "Centre of mass", "By hand"), stretch=True)
        self.method.setAccessibleName("Find the Sun by")
        self.method_note = hint()
        found = QWidget()
        both = QVBoxLayout(found)
        both.setContentsMargins(0, 0, 0, 0)
        both.setSpacing(SPACE_XS)
        both.addWidget(self.method)
        both.addWidget(self.method_note)
        self.add_row("Find the Sun by", found, wide=True)
        self.sigma_spinbox = DecimalSpinBox()
        self.sigma_spinbox.setRange(1.0, 20.0)
        self.sigma_spinbox.setDecimals(1)
        self.sigma_spinbox.setValue(10.0)
        self.sigma_spinbox.setSingleStep(0.5)
        self.sigma_spinbox.setSuffix(" × the noise")
        self.sigma_spinbox.setKeyboardTracking(False)
        self.sigma_spinbox.setToolTip("What is brighter than this is taken for the Sun. The noise is measured away from it (its RMS)")
        self._sigma_label = self.add_row("Threshold", self.sigma_spinbox)
        self.x_spinbox, self.y_spinbox = self._pixel("x"), self._pixel("y")
        centre = QWidget()
        pair = QHBoxLayout(centre)
        pair.setContentsMargins(0, 0, 0, 0)
        pair.setSpacing(SPACE_S)
        pair.addWidget(self.x_spinbox, 1)
        pair.addWidget(self.y_spinbox, 1)
        self._centre_label = self.add_row("Its centre", centre)
        self.measured_in = segmented(("The one shown", "Each image"), stretch=True)
        self.measured_in.setAccessibleName("Find it in")
        self.measured_in.layout().itemAt(THIS).widget().setToolTip(
            "The Sun is found in the image shown, and the others move as far as that one. This is for images\n"
            "of one frequency and about the same time: how far the ionosphere shifts the Sun changes with both")
        self.measured_note = hint()
        self._measured_label = self.add_row("Find it in", self.measured_in, note=self.measured_note)
        self.add_stokes()
        self.visual_center_check = QCheckBox("Put the Sun in the middle")
        self.visual_center_check.setChecked(True)
        self.middle_note = hint()
        self.add_row("", self.visual_center_check, note=self.middle_note)
        self.add_places()

        page = self.sun_page
        page.back_button.clicked.connect(partial(self._step, -1))
        page.on_button.clicked.connect(partial(self._step, 1))
        page.other_link.clicked.connect(self.browse_reference_image)
        page.said.linkActivated.connect(lambda _to: self._find_in_each())
        page.sides.chosen.connect(lambda _side: self._slide())
        page.preview.dragged.connect(self._dragged)
        self.method.chosen.connect(self._method_chosen)
        self.sigma_spinbox.valueChanged.connect(self.refresh)
        self.measured_in.chosen.connect(self.refresh)
        self.visual_center_check.toggled.connect(self.refresh)
        page.sides.layout().itemAt(AFTER).widget().setChecked(True)
        self.refresh()

    def _pixel(self, axis):
        box = DecimalSpinBox()
        box.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)  # (two share the place of one)
        box.setRange(-99999.0, 99999.0)
        box.setDecimals(2)
        box.setPrefix(f"{axis}  ")
        box.setKeyboardTracking(False)
        box.setAccessibleName(f"The Sun's centre, {axis}")
        box.setToolTip(f"The {axis} of the Sun's centre in the image, in pixels, the first of which is 0")
        box.valueChanged.connect(self._centre_typed)
        return box

    def make_ready_page(self):
        self.sun_page = SunPage(self.pages)
        return self.sun_page

    def page_of_run(self, lines):
        return self.files_page if len(lines) > 1 else self.sun_page

    # ----------------------------------------------------------------- what is chosen
    def each(self):
        """Whether each image moves by what it shows itself."""
        return self.measured_in.index() == EACH and self.method.index() != HAND and len(self.images.files()) > 1

    def _finds_by(self):
        """(Gaussian fit, threshold), as cal_solar_phaseshift takes them."""
        return self.method.index() != MASS, self.sigma_spinbox.value()

    def find_by(self, method):
        """Find the Sun by FIT or MASS, or have it where it is and moved by HAND."""
        self.method.choose(method)
        self._method_chosen(method)

    def _find_in_each(self):
        self.measured_in.choose(EACH)
        self.refresh()

    def _method_chosen(self, method):
        if method == HAND and isinstance(self._seen, sun_shift.Seen) and self._seen.place:  # from where it was found
            self._by_hand = tuple(a - b for a, b in zip(self._seen.found or self._seen.place, self._seen.place))
        self.refresh()

    def _dragged(self, x, y):
        """The user has moved the image under the ring: the pixel (x, y) is there now."""
        if not isinstance(self._seen, sun_shift.Seen) or self._seen.place is None:
            return
        self.method.choose(HAND)
        self.sun_page.sides.choose(AFTER)
        self._by_hand = x - self._seen.place[0], y - self._seen.place[1]
        self.refresh()

    def _centre_typed(self, _value):
        if isinstance(self._seen, sun_shift.Seen) and self._seen.place is not None:
            self._by_hand = self.x_spinbox.value() - self._seen.place[0], self.y_spinbox.value() - self._seen.place[1]
            self.refresh()

    def reference(self):
        """The image that is shown: by its Sun all are moved, if not each by its own."""
        files = self.images.files()
        if self.images.which != ONE and self._other and self._other[0] == self._among():
            return self._other[1]
        return self.images.image if self.images.image in files else (files or [""])[0]

    def _among(self):
        """What the images are chosen as: an image looked at is that of these."""
        return self.images.which, self.images.folder, tuple(self.images.chosen)

    def _look_at(self, path):
        self._other = self._among(), path
        self.refresh()

    def _step(self, by, _checked=False):
        files = self.images.files()
        at = files.index(self.reference()) + by if self.reference() in files else 0
        if 0 <= at < len(files):
            self._look_at(files[at])

    def browse_reference_image(self):
        path = choose_image(self, "Choose the image to find the Sun in")
        if path:
            self._look_at(path)

    # ------------------------------------------------------------------ finding the Sun
    def _look_for_sun(self):
        """Have the Sun found in the image shown, unless it was."""
        image, plane = self.reference(), self._plane
        index = plane.index if plane is not None and plane.name and image == self.images.image and not self.each() else None
        by_hand = self.method.index() == HAND and self._asked is not None  # (from where it was found in the last way)
        asked = (image, *(self._asked[1:3] if by_hand else self._finds_by()), index)
        if asked == self._asked or not image:
            return
        self._asked = asked
        self._seen = None
        ask_in_background(asked, partial(_see, *asked), self._take_seen)

    def _take_seen(self, asked, seen):
        if asked != self._asked:
            return  # (another image is shown by now, or it is looked for in another way)
        self._seen = seen
        if self._nothing_to_show():
            self.sun_page.show_sun(None)
        else:
            self.sun_page.show_sun(seen)
            self.sun_page.preview.go_to(seen.place or seen.found, slide=False)  # as the image is...
        if self._runner is None and not self._ran:
            self.refresh()  # ...from where it slides to its place

    def _nothing_to_show(self):
        """The image could not be read, or neither the Sun nor its place is in it."""
        seen = self._seen
        return isinstance(seen, Exception) or seen is not None and not (seen.place or seen.found)

    def _centre(self):
        """The pixel at which the Sun is seen, None if it was not found."""
        if self.method.index() == HAND and self._seen.place:
            return tuple(a + b for a, b in zip(self._seen.place, self._by_hand))
        return self._seen.found

    def shift(self):
        """The shift by which the images are moved, as write_shifted takes it."""
        if self.method.index() != HAND:
            return self._seen.shift
        x, y = self._centre()
        return {**self._seen.shift, "apparent_pix_x": x, "apparent_pix_y": y}

    def _slide(self):
        """The image slides to where it is, or to where it will be."""
        if self._seen is not None and not self._nothing_to_show():
            centre, place = self._centre(), self._seen.place
            self.sun_page.preview.leave_room(self._seen.found)
            at = place if self.sun_page.sides.index() == BEFORE or centre is None else centre
            self.sun_page.preview.go_to(at or centre)

    # ------------------------------------------------------------- what BatchWindow asks
    def begin_with(self, image, plane=None):
        self._plane = plane
        super().begin_with(image)

    def why_not(self, kind):
        by_one = not self.each() and isinstance(self._seen, sun_shift.Seen)
        return sun_shift.why_not_moved(kind, self._seen.shift if by_one else None)

    def _look_at_main_window(self):
        plane = getattr(self.parent(), "plane_on_screen", None)
        if plane is not None and self._runner is None and not self.made_images:
            self._plane = plane()
        super()._look_at_main_window()

    def follow(self, kinds):
        self.follow_stokes(kinds)
        method, several = self.method.index(), len(self.images.files()) > 1
        self.method_note.setText((
            "Fits a Gaussian to the whole Sun. A burst pulls it aside.", "The middle of all that is brighter than the noise",
            "Drag the Sun into the ring, or press the arrow keys",
        )[method])
        self.show_row(self._sigma_label, method == MASS)
        self.show_row(self._centre_label, method == HAND)
        self.show_row(self._measured_label, several)
        by_itself = self.measured_in.layout().itemAt(EACH).widget()
        by_itself.setEnabled(method != HAND)
        by_itself.setToolTip(
            "The Sun is found in each of them, which takes longer" if method != HAND else "By hand there is one shift, for all of them")
        self.measured_note.setText("Each moves by its own shift" if self.each() else "The others move as this one does")
        self.middle_note.setText(
            "The pixels move, an edge stays blank" if self.visual_center_check.isChecked() else "Every pixel stays where it is")
        self._look_for_sun()
        self._say_sun(several)

    def suggested(self):
        return ("" if self.images.which == ONE else "centered"), NAMED

    def _what_waits(self, found, files, kinds, tasks):
        waits = super()._what_waits(found, files, kinds, tasks)
        self._only_the_sun = waits is None and not self.each()  # (whatever may be missing yet)
        return self._sun_waits() if self._only_the_sun else waits

    def _sun_waits(self):
        """Why it is not known yet how far the Sun is to be moved."""
        if self._seen is None:
            return Waits("Finding the Sun…", busy=True)
        if isinstance(self._seen, Exception):
            return Waits("The Sun cannot be found", f"{self._seen}", "Choose another image")
        if self._centre() is None:
            why = sun_shift.why_not_found(self._seen.shift)
            why = f"{why[:1].upper()}{why[1:]}"
            if self._nothing_to_show():  # (there is no ring to put it into)
                return Waits("The Sun was not found", f"{why}, and its place is not in this image", "Choose another image")
            return Waits("The Sun was not found", f"{why}. Drag it into the ring", "Show where the Sun is")
        return None

    def _say_ready(self, files, tasks, kinds, waits, cannot):
        known = self._only_the_sun and tasks and not self._nothing_to_show()  # which new files there will be
        super()._say_ready(files, tasks, kinds, None if known else waits, cannot)
        if known and waits is not None:
            self.sun_page.say_sun(waits.count, waits.said, waits.tone, waits.busy)

    def _say_sun(self, several):
        """The page and the banner say what is known of the Sun and of its place."""
        page, seen, shown = self.sun_page, self._seen, self.reference()
        files = self.images.files()
        at = files.index(shown) if shown in files else -1
        steps = (at > 0, at + 1 < len(files)) if several else None
        name, beside = base(shown), [base(path) for path in files[max(at - 1, 0):at + 2]]
        tells = where_they_differ([base(path) for path in files]), where_it_differs(name, beside)
        page.say_image("" if self.images.which == ONE else name, steps, several and not self.each(), tells)
        known = isinstance(seen, sun_shift.Seen)
        page.sides.setEnabled(known and self._centre() is not None and seen.place is not None)
        by_hand, no_ring = self.method.layout().itemAt(HAND).widget(), known and seen.place is None
        by_hand.setEnabled(not no_ring)
        by_hand.setToolTip("The Sun's place is not in this image: there is no ring to drag it into" if no_ring else "")
        self._warn(seen if known else None)
        self._at_place = False
        if not known:
            waits = self._sun_waits()
            page.say_sun(waits.count, waits.said, waits.tone, waits.busy)
            return
        shift, centre = seen.shift, self._centre()
        self._say_where(shift)
        self._slide()
        if centre is None:
            return
        for box, value in zip((self.x_spinbox, self.y_spinbox), centre):
            was = box.blockSignals(True)
            box.setValue(value)
            box.blockSignals(was)
        way = seen.way(centre) if seen.place else way_of(shift)
        size, words = math.hypot(*way), along(way, shift["is_hpc"])
        self._at_place = size <= 3600 * seen.shift["grid"][2]
        cannot = self.cannot_be()
        moved = [path for path in self.files() if path not in cannot]
        number, others = len(moved), len(moved) - (shown in moved)
        title, link = f"The Sun is {far(size)} from its place", ""
        if self._at_place:
            title = "The Sun is at its place in this image" if number > 1 else "The Sun is at its place"
            if number > 1 and not self.each() and self.method.index() != HAND:
                link = "Find the Sun in each"
        page.say_sun(title, self._moves(size, words, number, others), link=link)

    def _moves(self, size, words, number, others):
        said = f"{far(size)} from it, less than a pixel" if self._at_place else f"It moves into the ring, by {words}"
        if self.each() and number > 1:
            said = f"Each of the {number:,} images moves by its own shift, this one by {words}"
        elif number > 1 and self._at_place:  # (the Sun was looked for in one image, not in the others)
            said += f". The other{f' {others:,}' if others > 1 else ''} may be further off."
        elif number > 1:
            said = f"{'Both' if number == 2 else f'All {number:,}'} images move by {words}"
        return said

    def _warn(self, seen):
        """The banner says what tells against the shift that was found. (Once: the user
        may have closed it.)"""
        text, link = "", None
        shift, fitted = seen.shift if seen else {"assumed": None}, seen and self.method.index() == FIT
        if shift["assumed"]:
            why = re.sub("^it ", "the image ", shift["assumed"])
            if "Input values did not match" in why:  # (astropy of a date that is none, and then two lines for programmers)
                why = "the image's date cannot be read"
            text = f"Where the Sun was is not known: {why}. The middle of its coordinates is taken for the Sun's place."
        elif fitted and shift["gaussian_failed"] and seen.found:
            text = "No Gaussian could be fitted: the centre of mass is taken."
        elif fitted and not seen.stands_out:
            text = "Nothing in this image stands out from the noise. What was found may be the noise and not the Sun."
            link = ("Show it by hand", partial(self.find_by, HAND)) if seen.place else None
        elif fitted and shift["warning"]:
            text, link = shift["warning"], ("Take the centre of mass", partial(self.find_by, MASS))
        if text != self._warning:
            self._warning = text
            self.banner.say(text, "warning", link) if text else self.banner.hide()

    def _say_where(self, shift):
        if shift["is_hpc"]:
            self.sun_page.say_place("Solar X 0″, Solar Y 0″")
            return
        place = f"RA {shift['true_ra'] % 360:.4f}°, Dec {shift['true_dec']:.4f}°".replace("-", "−")
        if shift["assumed"]:
            self.sun_page.say_place(place)
        else:
            self.sun_page.say_place(f"{place} (J2000)", f"as seen from {shift['seen_from'] or 'the centre of the Earth'}")

    def verb(self, files):
        return f"{self.VERB} in {counted(len(files), 'image')}" if len(files) > 1 else self.VERB

    def will(self, text):
        super().will(text)
        # (as far as is known there is nothing to move: the window does not ask for it)
        set_role(self.main_button, "" if self._at_place and not self.each() else "PrimaryButton")

    def bytes_made(self, kinds, files):
        alone = self.stokes() not in (TOGETHER, APART)
        each = [kind.bytes / (len(kind.stokes) if alone else 1) for kind in kinds if not kind.trouble]
        return sum(each) / len(each) * len(files) if each else None

    def seconds(self, kinds, files):
        return (5 if self.each() else 1) + (1 if self.each() else 0.3) * len(files) / min(processes_at_once(), len(files))

    # ------------------------------------------------------------------------ the run
    def run(self, tasks):
        centre = self.visual_center_check.isChecked()
        self._ways = {}
        if self.each():
            self.start_batch(shift_by_itself, [(*task, *self._finds_by(), centre) for task in tasks])
        else:
            shift = self.shift()
            self.start_batch(shift_image, [(*task, shift, centre) for task in tasks])

    def _on_result(self, index, value):
        if isinstance(value, tuple):
            size, said = value
            self._ways[self.table.lines()[self._rows_of[index]].output] = size
            value = f"{far(size)} · {said}" if said else far(size)
        super()._on_result(index, value)

    def facts(self, files, tasks):
        return ""

    def way_on(self):
        """In a composite one wants to see the Sun of that at its place: it takes the new file."""
        window = self.parent()
        pane = window.tab_widget.currentWidget() if hasattr(window, "tab_widget") else None
        if pane is None or pane.shown_composite() is None or pane.own_number() is None:
            return super().way_on()
        image = pane.source_path()
        moved = next((line.output for line in self.table.lines() if line.state == MADE and line.image == image), None)
        return ("Show it in the composite", partial(self._show_in, pane, image, moved)) if moved else super().way_on()

    def _show_in(self, pane, image, moved):
        """The composite of ``pane`` has the file ``moved`` in the place of its ``image``. (In a
        tab of its own, if the pane has gone on to something else by now.)"""
        if sip.isdeleted(pane) or pane.page.closed or pane.shown_composite() is None or pane.source_path() != image:
            self.open_in_viewer(moved)
            return
        self.parent().tab_widget.setCurrentWidget(pane.page)
        pane.take_moved(moved)
        bring_forward(self.parent(), stays=True)

    def _done(self):
        if self._ways:
            sizes = sorted(filter(math.isfinite, self._ways.values())) or [math.nan]
            self._facts = f"Moved by {far(sizes[0])}" + (f" to {far(sizes[-1])}" if far(sizes[0]) != far(sizes[-1]) else "")
        else:
            seen = self._seen
            way = along(seen.way(self._centre()) if seen.place else way_of(seen.shift), seen.shift["is_hpc"])
            self._facts = f"Moved by {way}"
        super()._done()
        self.sun_page.say_done(self._facts)


def _see(image, use_gaussian, sigma, plane):
    """The Seen of ``image``, from a worker process, which is waited for."""
    with session_folder("export") as folder:
        copy = os.path.join(folder, "reference.fits")
        return series_pool.submit(sun_shift.__name__, "see_sun", image, use_gaussian, sigma, copy, plane).result()
