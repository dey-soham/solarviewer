"""
The image of a pane less another one (processing/differences.py), as Image >
Difference asks for it: which image it is compared with, what is said of it,
and its look.

What the pane reads is the difference itself, so that everything is of what is
seen: the value under the cursor, the statistics, the regions, a profile, the
figure saved. A difference has a look of its own, two colours about no change:
the range, stretch and colormap of the image wait until it is shown again, and
those of the differences until the next one.
"""

import os
from contextlib import contextmanager
from typing import NamedTuple, Optional

from PyQt5.QtCore import QSettings, QTimer
from PyQt5.QtWidgets import QAction, QActionGroup

from ..processing.combine_choices import LESS
from ..processing.differences import IS_BASE, WORDS, Against, Beside, Difference, NotAlike, in_words
from ..processing.image_meta import file_signature
from ..processing.image_parts import write_shown
from ..processing.radial_filter import range_through
from ..processing.ranges import about_no_change
from ..processing.temp_files import session_folder
from ..ui.background import Cancelled, run_in_background, run_in_thread
from ..ui.busy import busy
from ..ui.errors import IMAGE_NEEDED, say_image_needed
from ..ui.looks import (
    DIFFERENCE_CMAP,
    DIFFERENCE_COLORMAPS,
    DIFFERENCE_RANGE,
    RADIO_COLORMAPS,
    difference_look,
)
from ..ui.open_image import choose_image
from .file_navigation import images_beside
from .picture_notes import Note

# The kinds of look there are beside that of an image, as a range is kept by
# them (range_key)
DIFFERENCE, RATIO = "difference", "ratio"
# What "so many before it" is among the entries of the menu, beside the kinds of
# Difference
OVER = "running over"
# The base where none is chosen
FIRST = "the first image in time"


class Look(NamedTuple):
    """How the image was shown when a difference took its place, or a
    difference when the image did."""

    image: tuple  # which it was: (its file, its plane)
    controls: tuple  # stretch, colormap and gamma
    filters: tuple  # the radial filter, and whether its background was taken away
    rule: Optional[str]  # how its range was found (range_rule), and
    display: Optional[tuple]  # the range (_shown_display)
    by_hand: bool = False  # the user set the range (range_by_hand)


class DifferenceMixin:
    """The image shown less another one, or divided by it.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``apply_auto_range``, ``_arriving``, ``background_subtracted``,
    ``cmap_combo``, ``compared_on_screen``, ``_converting``, ``_current_gamma``,
    ``current_image_data``, ``current_rms_box``, ``_file_base_dir``,
    ``_file_filter_pattern``, ``_file_list``,
    ``imagename``, ``_is_remote_mode``, ``_load_remote_file``,
    ``_loaded_sun_limit``, ``_loaded_threshold``, ``_looks``,
    ``_notes_shown``, ``on_visualization_changed``, ``open_combine_card``,
    ``own_preset``, ``place_in_list``,
    ``_place_of``, ``plane``, ``plane_count``, ``planes``,
    ``_plane_read``, ``plot_from_controls``, ``_prefetch_neighbour_files``,
    ``radial_filter``, ``range_by_hand``, ``range_key``, ``range_locked``, ``range_rule``,
    ``_remote_base_dir``, ``roi_at_full_resolution``, ``_server_connection``, ``_server_image``,
    ``set_background_subtraction``, ``_set_look``, ``set_radial_filter``,
    ``show_range``, ``show_range_preset``, ``show_status_message``,
    ``_show_new_image``, ``_shown_display``, ``timeline``,
    ``shown_name``, ``source_folder``, ``source_path``, ``stokes_combo``,
    ``stretch_combo``, ``tell_the_card``
    """

    difference = None  # the processing.differences.Difference asked for; None: the image itself
    compared = None  # what the pixels shown are of (a Compared); None: the image itself
    saved_as = None  # ... and where that is itself a difference that was saved, of what
    not_compared = ""  # why they are, while a difference is asked for
    _compared_by = None  # what it was read against (an Against)
    base = "", 0  # the image chosen as the base, and of a cube its plane
    _base_folder = None  # ... for the images of which folder
    running_over = None  # the running Difference as "the image some time before" was last asked for
    _difference_left = Difference("running")  # what the key D brings back
    _beside = None  # what is known of the images stepped through (a Beside)
    _look_kind = None  # whose look the controls have: None (the image's), DIFFERENCE or RATIO
    _look_image = None  # ... and of which image, as Look has it

    def set_difference(self, difference):
        """Show the image as ``difference`` (a Difference) has it, or itself
        (None). Returns whether that is shown: if it cannot be read, or the
        user cancels (None), what was shown stays. An image that cannot be
        compared is shown itself, and ``not_compared`` says why."""
        if self.current_image_data is None:
            say_image_needed(self)
            return False
        before, self.difference = self.difference, difference
        with busy("Working out the difference…" if difference else "Loading the image…", self):
            shown = self.on_visualization_changed()
        if not shown:
            self.difference = before
            return shown
        if difference is None and before is not None:
            self._difference_left = before
        self.show_status_message(
            self.difference_title() or self.difference_note(f"Showing {self.shown_name()} itself")
        )
        self.timeline.show_place()  # (what is taken away is marked there)
        QTimer.singleShot(0, self._prefetch_neighbour_files)
        return True

    def show_difference(self, kind):
        """As Image > Difference asks: ``kind`` is that of a Difference, or
        "" for the image itself."""
        base, plane = self.base_chosen() if kind != "running" else ("", 0)
        return self.set_difference(Difference(kind, base=base, plane=plane) if kind else None)

    def difference_or_image(self):
        """The key D: the image itself, or the difference there was last (from
        the image before, if there was none)."""
        if self.difference is not None:
            return self.set_difference(None)
        last = self._difference_left
        return self.set_difference(last) if last.kind == "running" else self.show_difference(last.kind)

    def ask_running_over(self):
        """How many images, or how long, before the one on screen the other is to be:
        the Combine card asks, where there are some lengths of time to choose from."""
        self.open_combine_card(LESS, "over")

    def base_chosen(self):
        """The base the user chose for the images stepped through now, and of
        a cube its plane: ("", 0), the first of them in time, if none."""
        return self.base if self._base_folder == self._folder_stepped_through() else ("", 0)

    def base_in_words(self):
        """Which image that is, for a sentence of it."""
        base, plane = self.base_chosen()
        own = not base or base == self.source_path()
        name = self.planes()[plane].name if own and plane < self.plane_count > 1 else ""
        if base:
            return ", ".join(filter(None, [os.path.basename(base.rstrip("/")), name]))
        return name if name and len(self._file_list) < 2 else FIRST

    def _folder_stepped_through(self):
        folder = self._remote_base_dir if self._is_remote_mode else os.path.abspath(self._file_base_dir or ".")
        return self._is_remote_mode, folder

    def compare_with(self, path, plane=0, ratio=None):
        """Make the image ``path``, of a cube its ``plane``, the base of those
        stepped through ("": the first of them in time), and show the image minus
        it, or divided by it (``ratio``; None: if a ratio is shown). As
        set_difference returns."""
        if ratio is None:
            ratio = self.difference is not None and self.difference.kind == "ratio"
        before = self.base, self._base_folder
        self.base, self._base_folder = (path, plane), self._folder_stepped_through()
        shown = self.show_difference("ratio" if ratio else "base")
        if not shown:
            self.base, self._base_folder = before
        return shown

    def use_as_base(self, ratio=None):
        """Compare the images stepped through with the one shown now; ``ratio`` as
        compare_with has it."""
        if self.current_image_data is None:
            say_image_needed(self)
            return False
        shown = self.compare_with(self.source_path(), self.plane, ratio)
        if shown:
            how = WORDS[self.difference.kind]
            self.show_status_message(f"{self.shown_name()} is the base: the others are shown {how} it")
        return shown

    def choose_base(self):
        """Compare the images stepped through with one the user picks, of any
        folder."""
        if self.current_image_data is None:
            say_image_needed(self)
            return False
        path = choose_image(self, "Choose the base", self.source_folder())
        return self.compare_with(path) if path else False

    def base_shown(self):
        """The base that the image shown is compared with, or is itself (its
        path, and of a cube its plane); of any other the one chosen, "" for the
        first in time."""
        if self.compared is not None:
            return self.compared.other.path, self.compared.other.plane
        if self.not_compared.startswith(IS_BASE):
            return self.source_path(), self.plane
        return self.difference.base, self.difference.plane

    def base_place(self):
        """Where the base of what is shown is in the file list; -1 for none."""
        if self.difference is None or self.difference.kind == "running":
            return -1
        path, _plane = self.base_shown()
        if not self._is_remote_mode:
            return self._place_of(path)
        name = os.path.basename(path)  # (a copy has the name the image has on the server)
        return next((i for i, listed in enumerate(self._file_list) if os.path.basename(listed) == name), -1)

    # --------------------------------------------- what it is compared with
    def _against(self, imagename, plane, ahead=False):
        """What the ``plane`` of the image ``imagename`` (the tab's, one it
        is to go over to, or a converted copy) is compared with where it is
        read: an Against, or None for the image itself. Raises Cancelled.
        ``ahead``: it is to be read ahead, and nothing is waited for; of
        another image than the one shown, ask _known_beside first."""
        path = self.source_path(imagename)
        if self.difference is None or not self._keeps_difference(path):
            return None
        if ahead and self._is_compared(path):
            return self._compared_by._replace(source=self._source_of(imagename, plane))
        other = none = ""
        try:
            other = self._beside.image_for(path, self.difference) if ahead else self._image_beside(path)
        except NotAlike as e:
            none = str(e)
        signature = file_signature(other) if other else None
        return Against(self.difference, other, none, signature, self._source_of(imagename, plane))

    def _source_of(self, imagename, plane):
        """Of which file, and which plane of it, ``imagename`` is a converted
        copy (an Against's ``source``); None if it is none."""
        path = self.source_path(imagename)
        return None if path == imagename else (path, plane)

    def _keeps_difference(self, path):
        """Whether the image ``path`` is shown as a difference too: one of
        those stepped through is. Any other shows itself, unless the display
        is kept for the next images."""
        if not self.imagename:  # (an empty pane has one from a session alone)
            return True
        if self._arriving is not None:
            listed = self._arriving.path in self._file_list
        else:
            listed = path == self.source_path() or self.place_in_list(path) >= 0 or self._place_of(path) >= 0
        return listed or self.range_locked

    def _image_beside(self, path):
        """The image to compare the file ``path`` with. Raises NotAlike if
        there is none, and Cancelled."""
        if self._is_remote_mode or self._arriving is not None:
            return self._image_on_server(path)
        elsewhere = path != self.source_path() and self._place_of(path) < 0
        if elsewhere or not self._file_list:  # (the images of a session are listed after they open)
            pattern = "" if self._file_list else self._file_filter_pattern
            self._beside = Beside(run_in_thread(self, "Listing the folder…", images_beside, path, pattern))
        elif self._beside is None or self._beside.files is not self._file_list:
            self._beside = Beside(self._file_list)
        if self._beside.knows(path):
            return self._beside.image_for(path, self.difference)
        return run_in_thread(
            self, "Reading when the images were taken…", self._beside.image_for, path, self.difference
        )

    def _image_on_server(self, path):
        """The same of the copy ``path`` of a server's image. When those are
        of is known only of the ones fetched: the one before it in the list
        is, or the first. Without the server its copy will do, if there is one."""
        asked = self.difference
        if asked.base:
            return asked.base
        if asked.seconds:
            raise NotAlike("when the images on a server were taken is not known before they are fetched")
        image = self._arriving or self._server_image
        if image.path not in self._file_list:
            raise NotAlike("it is not among the images listed on the server")
        place = self._file_list.index(image.path) - asked.steps if asked.kind == "running" else 0
        if place < 0:
            raise NotAlike("there is no image before this one in the list")
        other = self._file_list[place]
        copy = self._server_connection() is not None and self._load_remote_file(other)
        if copy is None:
            raise Cancelled()
        if not copy and self._server_connection() is None:
            copy = self.window().remote_cache.copy_of(image.server, other)
            if copy is None:
                raise NotAlike(f"{os.path.basename(other)} is on {image.account}, which is not connected")
        if not copy:
            raise NotAlike(f"{os.path.basename(other)} could not be fetched")
        return Beside([copy, path]).image_for(path, asked._replace(steps=1))

    def know_beside(self, files, series):
        """The headers of all ``files``, those stepped through, are read, and
        ``series`` is what they say: what each is compared with can be told
        ahead."""
        self._beside = Beside(files, series)
        self.tell_the_card()

    def _known_beside(self, path):
        """Whether what the image ``path`` is compared with can be told
        without reading anything first (to read it ahead)."""
        if self.difference is None or self._is_compared(path):
            return True
        return self._beside is not None and self._beside.knows(path)

    def _is_compared(self, path):
        """Whether ``path`` is the file of the image shown, and that has been
        read as the difference asked for: so are the other planes of a cube."""
        by = self._compared_by
        return by is not None and by.difference == self.difference and path == self.source_path()

    def _take_comparison(self, read, against):
        """``read``, an ImageRead made ``against`` another image or None, is
        what the pane shows from now on."""
        self.difference = against.difference if against is not None else None
        self._compared_by = against
        made = against is not None and not read.refused
        self.compared, self.saved_as = (read.compared, None) if made else (None, read.compared)
        self.not_compared = read.refused

    def forget_difference(self):
        """There is no image any more, nor what it was compared with."""
        self.difference = self.compared = self.saved_as = self._compared_by = None
        self.not_compared = ""

    def difference_of(self):
        """What the pixels shown are the difference of (a Compared): of the
        images compared here, or of those a file was saved as the difference
        of. None of any other image."""
        return self.compared or self.saved_as

    # ----------------------------------------------------- what is said of it
    def difference_title(self):
        """What the difference shown is, in words: "2023-03-10 13:25:05.6
        minus 13:25:00.3 UTC". "" of the image itself."""
        if self.compared is None:
            return ""
        words = in_words(self.compared)
        return " · ".join(filter(None, [words.times, words.frequencies, words.planes, words.files]))

    def difference_name(self):
        """What it is, for a sentence of it: "difference" or "ratio"."""
        return RATIO if self.is_ratio() else DIFFERENCE

    def difference_words(self):
        """The same behind the name of the image: "minus 13:25:00.3 UTC"."""
        return "" if self.compared is None else in_words(self.compared).short

    def difference_on_picture(self):
        """What the picture says of the difference on screen, with the way back
        to the image itself (a Note); None of an image."""
        of, asked = self.compared_on_screen(), self.difference
        if asked is None:  # (a file can be one itself)
            return Note(in_words(of).short) if of is not None else None
        if of is not None:
            words, tip = in_words(of).short, "Take another image away, or divide by one…"
            words = words, words.removesuffix(" UTC")
        elif self.not_compared.startswith(IS_BASE):  # (else nothing would say what the next step does)
            tip = "Step to another image to see the difference, or take another one away…"
            words = f"The base: the others are shown {WORDS[asked.kind]} it", "The base"
        elif self.not_compared:
            words, tip = (f"No difference: {self.not_compared}", "No difference"), "Take another image away…"
        else:
            return None
        return Note(
            *words, run=self._compare_otherwise, tip=tip,
            end=self.leave_difference, end_tip="Show the image itself (D)",
        )

    def _compare_otherwise(self):
        """The card with what can be taken away, at what the picture says of it."""
        self.open_combine_card(LESS, at=self._notes_shown.get("difference"))

    def leave_difference(self):
        """Show the image itself (a movie goes on once that is read)."""
        self.page.player.hold()
        self.set_difference(None)

    def difference_suffix(self):
        """What the name of a file of the difference gets after the image's."""
        kind = self.compared.kind if self.compared is not None else ""
        return {"": "", "ratio": "_ratio"}.get(kind, f"_{kind}_difference")

    def difference_note(self, message=""):
        """``message`` with why the image itself is shown while a difference
        is asked for, if it is."""
        return " · ".join(filter(None, [message, self.not_compared and f"no difference: {self.not_compared}"]))

    # ------------------------------------------------------- a file of it
    def write_difference(self, outfile):
        """Write the difference shown, all its pixels, to the FITS file
        ``outfile``; a worker process does. Raises Cancelled."""
        run_in_background(
            self,
            f"Writing {os.path.basename(outfile)}…",
            write_shown,
            self.imagename,
            outfile,
            self.stokes_combo.currentText(),
            self._loaded_threshold,
            self.roi_at_full_resolution(self.current_rms_box),
            self._loaded_sun_limit,
            self._plane_read[1],
            Against(self.difference, self.compared.other.path, source=self._source_of(self.imagename, self.plane)),
        )

    @contextmanager
    def image_file(self):
        """The file of the image shown, for what works on a file: the tab's
        own, or of a difference one of that, gone afterwards."""
        if self.compared is None:
            yield self.imagename
            return
        with session_folder("export") as folder:
            path = os.path.join(folder, "difference.fits")
            self.write_difference(path)
            yield path

    # ------------------------------------------------------------- its look
    def is_ratio(self):
        """Whether what is shown is one image divided by another."""
        return self._kind_shown() == RATIO

    def _kind_shown(self):
        """Whose look what is shown has: DIFFERENCE, RATIO, or None of the
        image itself."""
        of = self.difference_of()
        return None if of is None else RATIO if of.kind == "ratio" else DIFFERENCE

    def look_to_come(self):
        """The (stretch, colormap, gamma) of the next image, where its look
        is another than that of the one shown: this one is shown itself, as
        there is nothing to compare it with. None where it is the same (as
        it is taken to be beside a difference that was saved)."""
        if self.difference is None and self.saved_as is not None:
            return None
        kind = None if self.difference is None else RATIO if self.difference.kind == "ratio" else DIFFERENCE
        if kind == self._look_kind:
            return None
        look = self._looks.get(kind)
        return look.controls if look is not None else difference_look(kind == RATIO)

    def controls_of_image(self):
        """The (stretch, colormap, gamma) the image had when a difference took
        its place, or None."""
        look = self._looks.get(None)
        return look.controls if look is not None else None

    def usual_range(self):
        """The rule for the range of what is drawn, where nothing is kept:
        numbers where the filter on has its own, or the preset of the
        image's instrument."""
        if self.radial_filter != "off" or self.background_subtracted:
            return range_through(self.radial_filter)
        if self.difference_of() is not None:
            return DIFFERENCE_RANGE
        own = self.own_preset()
        return "minmax" if own is None else own.range

    def range_unit(self, unit):
        """``unit`` as a range is kept by it: that of an image is of no
        difference, though both are in Jy/beam."""
        return " ".join(filter(None, [unit, self._kind_shown()]))

    @staticmethod
    def look_of(display):
        """Which kind of look a ``display`` (_shown_display) is of."""
        kind = display[0][1].rpartition(" ")[2]
        return kind if kind in (DIFFERENCE, RATIO) else None

    def go_over_to_look(self, kept):
        """After a read: where a difference took the place of an image, or an
        image that of a difference, the controls take the look of that.
        ``kept`` is the display (_shown_display) a new image was to keep.
        Returns whether the look changed, and the display to be kept now."""
        image = self.source_path(), self.plane
        before, self._look_image = self._look_image, image
        kind = self._kind_shown()
        if kind == self._look_kind:
            if kept is not None and self.look_of(kept) != kind:
                # (a step that passes through the file as it is, on its way
                # to a converted view, began with a difference)
                kept = self._converting.display if self._converting is not None else None
            return False, kept
        self._looks[self._look_kind] = Look(
            before,
            (self.stretch_combo.currentText(), self.cmap_combo.currentText(), self._current_gamma()),
            (self.radial_filter, self.background_subtracted),
            self.range_rule,
            self._shown_display(),
            self.range_by_hand,
        )
        self._look_kind = kind
        look = self._looks.get(kind)
        self._set_look(*(look.controls if look is not None else difference_look(kind == RATIO)))
        self.cmap_combo.offer(DIFFERENCE_COLORMAPS if kind else RADIO_COLORMAPS)
        stays = look is not None and (look.image == image or self.range_locked)
        radial, background = look.filters if stays else ("off", False)
        self.set_background_subtraction(background, redraw=False)
        self.set_radial_filter(radial, redraw=False)
        if not stays or look.display is None or look.display[0] != self.range_key():
            return True, None
        self.show_range_preset(look.rule)
        return True, look.display

    def show_in_its_look(self, kept):
        """Draw the image read again, which go_over_to_look gave another look
        and the display ``kept``: as it was shown last, or as a new one opens."""
        look = self._looks.get(self._look_kind)
        same = look is not None and look.image == self._look_image
        if same and look.rule:
            self.apply_auto_range(look.rule)
        elif kept is not None:
            self.show_range(*kept[1:])
            self.show_range_preset(None, by_hand=same and look.by_hand)
            self.plot_from_controls()
        else:
            self._show_new_image(
                self.stretch_combo.currentText(), self.cmap_combo.currentText(), self._current_gamma(),
                preserve_view=True,
            )

    def _on_colormap_chosen(self, name):
        """The colormap the user chooses for a difference is that of the next
        ones too."""
        if self._look_kind is not None:
            QSettings("SolarViewer", "SolarViewer").setValue(DIFFERENCE_CMAP[0], name)

    def about_the_middle(self, low, high):
        """The range ``low`` to ``high``, of a difference made to reach as
        far to both sides of no change."""
        if self.difference_of() is None:
            return low, high
        return about_no_change(low, high, self.is_ratio(), self.stretch_combo.currentText())


class DifferenceMenuMixin:
    """The main window's menu Image > Difference.

    Mixed into :class:`SolarRadioImageViewerApp`; relies on its attributes via
    ``self``.

    Host attributes/methods used:

    ``needs``, ``tab_widget``
    """

    def _add_difference_menu(self, image_menu):
        menu = self.difference_menu = image_menu.addMenu("Difference")
        self.needs(menu.menuAction(), IMAGE_NEEDED)
        group = QActionGroup(self)
        self.difference_actions = {}
        for kind, text, tip in (
            ("", "Off", "Show the image itself"),
            ("running", "Running", "Show each image minus the one before it in time, at the same frequency"),
            (OVER, "Running over…", "Show each image minus the one so many images, or seconds, before it"),
            ("base", "Base", "Show each image minus the base: {}"),
            ("ratio", "Ratio to base", "Show each image divided by the base: {} (blank where the base is only noise)"),
        ):
            action = QAction(text, self, checkable=True)
            action.setStatusTip(tip)
            action.triggered.connect(lambda _=False, k=kind: self._show_difference(k))
            group.addAction(action)
            menu.addAction(action)
            self.difference_actions[kind] = action
        menu.addSeparator()
        for text, choose, tip in (
            ("Use this image as the base", "use_as_base", "Show the other images minus the one shown now"),
            ("Choose the base…", "choose_base", "Show the images minus one you pick, such as a mean of quiet times"),
        ):
            action = QAction(text, self)
            action.setStatusTip(tip)
            action.triggered.connect(lambda _=False, c=choose: getattr(self._pane_to_compare(), c)())
            menu.addAction(action)
        self._base_tips = {kind: self.difference_actions[kind].statusTip() for kind in ("base", "ratio")}
        menu.aboutToShow.connect(self._check_difference_action)

    def _pane_to_compare(self):
        """The active pane, gone over to the image on its screen (a movie
        goes on once the user is done)."""
        pane = self.tab_widget.currentWidget()
        pane.page.player.hold()
        return pane

    def _show_difference(self, kind):
        pane = self._pane_to_compare()
        if kind == OVER:
            pane.ask_running_over()
        else:
            pane.show_difference(kind)

    def difference_or_image(self):
        """The key D, for the active pane."""
        self._pane_to_compare().difference_or_image()

    def _check_difference_action(self):
        """The Difference menu marks what the current tab shows, and says
        which image is the base."""
        pane = self.tab_widget.currentWidget()
        difference = getattr(pane, "difference", None)
        kind = difference.kind if difference is not None else ""
        if kind == "running" and difference != Difference("running"):
            kind = OVER
        self.difference_actions[kind].setChecked(True)
        base = pane.base_in_words() if pane is not None else FIRST
        for kind, tip in self._base_tips.items():
            self.difference_actions[kind].setStatusTip(tip.format(base))
