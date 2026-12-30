"""
The image of a pane together with others: the Combine card over the header's
button (ui/combine_card.py), and what its rows do. One in one picture is made in
composite_controls.py, a difference in difference.py; images side by side open
here.

What belongs with the image on screen is looked for on a thread. The card is
there at once; what it is asked for before that is known is made then.
"""

import logging
import os
import threading
from typing import NamedTuple, Optional

from PyQt5 import sip
from PyQt5.QtCore import QObject, QSettings, Qt, pyqtSignal

from ..processing.combine_choices import (
    BESIDE,
    COMPOSITE,
    DIFFERENCES,
    LESS,
    SIDE_BY_SIDE,
    Page,
    Stepped,
    ago_from,
    beside,
    less,
    offered,
)
from ..processing.companions import HERE, Away, look
from ..processing.composite_choices import Open, Shown, choices, layers_of, listed_clocks
from ..processing.composite_sorting import kind_of
from ..processing.composite_words import in_words
from ..processing.differences import Difference
from ..processing.image_meta import image_header, offset_text
from ..processing.instruments import short_name
from ..processing.nearest import nearest_to
from ..processing.planes import plane_to_show
from ..ui.background import Cancelled, run_in_thread
from ..ui.errors import say_image_needed
from ..ui.messages import THE_PICTURE, clear_fault, fault, toast
from ..ui.open_image import choose_folder, choose_image, choose_images
from ..utils.reasons import why_failed
from ..utils.saved_settings import saved
from ..utils.words import files_not_opened
from .compare import MAX_PANES
from .composite import NO_COMPOSITE
from .header import of_cube, without_spacecraft
from .session import Files
from .session_panes import without_fits

logger = logging.getLogger(__name__)

SOON = 0.15  # seconds the card waits at most for what is around the image: mostly that is known by then
MOMENT = 60  # seconds: images of two instruments that are no further apart are of one moment
PART = "main/combine_part", COMPOSITE  # the setting: from which part of the card something was made last


class Placed(NamedTuple):
    """An image that is to have a pane of its own."""

    path: str
    like: bool = False  # it is of the series of the pane it comes from, and shown as that is
    plane: Optional[int] = None  # of a cube; None: as that pane has it
    stokes: str = ""  # its Stokes product, likewise


class Look(QObject):
    """What there is around the image ``path`` of ``files``, looked for on a thread
    while its pane goes on: ``told`` (on the window's thread, with itself) once the
    images of other folders are known that are nearest to it in time (``near``, by the
    path of the one of ``others`` that is open), and ``ended`` with ``around`` (a
    companions.Around), or with ``why`` there is none."""

    told = pyqtSignal(object)
    ended = pyqtSignal(object)
    _running: set = set()  # kept from the garbage collector until they end

    def __init__(self, path, files, folder=None, known=None, when=None, others=()):
        super().__init__()
        self.path, self.files, self.folder, self.known = path, files, folder, known
        self.when, self.others = when, others
        self.near, self.around, self.why = None, None, ""
        self.done, self._stop = threading.Event(), threading.Event()

    def start(self):
        Look._running.add(self)
        self.ended.connect(Look._running.discard)
        threading.Thread(target=self._run, name="look-around", daemon=True).start()

    def stop(self):
        self._stop.set()

    def _run(self):
        self.near = nearest_of(self.when, self.others, self._stop.is_set)
        self.told.emit(self)
        try:
            self.around = look_around(self.path, self.files, self.folder, self.known, self._stop.is_set)
        except Exception as e:
            logger.exception("The images of the other frequencies could not be looked for")
            self.why = f"The folder could not be read: {why_failed(e)}"
        self.done.set()
        self.ended.emit(self)


def look_around(path, files, folder=None, known=None, cancelled=None):
    """The companions.Around of the image ``path`` of ``files``, the others in
    the ``folder`` if not beside it: from the one that is ``known`` if that is
    of its series."""
    if known is not None and known.files is files and folder in (None, known.folder) and known.holds(path):
        around = known.at(path, cancelled)
    else:
        around = look(path, files, folder, cancelled)
    if around is not None:
        around.wavelengths(cancelled)  # (it keeps them)
    return around


def nearest_of(when, others, cancelled=None):
    """{the path of each of ``others`` (composite_choices.Open): the nearest.Nearest
    to ``when`` of its folder}. One whose folder cannot be read is not in it."""
    near = {}
    for image in others:
        if cancelled is not None and cancelled():
            break
        try:
            near[image.path] = nearest_to(when, image.path, image.layers, cancelled)
        except Exception:
            logger.exception("The image nearest in time could not be looked for")
    return near


class CombineMixin:
    """The Combine card of a pane, and the images beside its own.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_available_stokes``, ``base_chosen``, ``_beside``, ``call_later``, ``compare_with``, ``compared``,
    ``composite``, ``composite_around``, ``composite_files``, ``composite_folder``, ``current_header``,
    ``current_image_data``, ``difference``, ``_file_list``, ``image_frequency``, ``imagename``,
    ``_is_remote_mode``, ``layer_files``, ``_make_choice``, ``_make_of_files``, ``own_name``, ``page``,
    ``_picked``, ``_place_of_axes``, ``plane``, ``planes``, ``range_rule``, ``running_over``,
    ``set_difference``, ``show_status_message``, ``shown_name``, ``source_folder``, ``source_path``,
    ``stokes_combo``, ``_time_of_image``, ``timeline``, ``toggle_overview``, ``use_as_base``, ``window``,
    ``why_no_overview``
    """

    _composite_card = None  # the CombineCard while it is open
    _composite_look = None  # a Look that runs
    _composite_found = None  # the Around found last
    _near_found = None, {}  # (of which image, when it was taken), what a Look found near it
    _peak_awaited = False  # the card has a row for the peak, which is not known yet

    # --------------------------------------------------------- the card
    def offer_composites(self, folder=None, kind=""):
        """The card with what can be made in one picture of the image on screen, and of
        those in ``folder`` if it is not to be those beside it. The keys are on the row
        of this ``kind``, if one is asked for."""
        self.open_combine_card(COMPOSITE, kind, folder)

    def open_combine_card(self, part="", kind="", folder=None, at=None):
        """The card with what the image on screen can be combined with, at the widget
        ``at``, the header's button if it is not said; ``part`` is one of
        combine_choices.PARTS, "" for the way it is combined now, or that used last if there
        is something in it. ``kind`` and ``folder`` as offer_composites has them."""
        if self.current_image_data is None:
            say_image_needed(self)
            return
        from ..ui.combine_card import CombineCard

        self.page.player.stop()  # (it is about the image on screen)
        if self._composite_card is not None:
            self._composite_card.close()
        card = self._composite_card = CombineCard(self.window())
        card.setAttribute(Qt.WA_DeleteOnClose)
        # (once the card has gone and its key press is over)
        card.chosen.connect(lambda choice: self.call_later(0, lambda: self.make_choice(choice)))
        card.elsewhere.connect(lambda: self.call_later(0, self._look_elsewhere))
        card.files_wanted.connect(lambda part: self.call_later(0, lambda: self._combine_files(part)))
        card.closed.connect(self._card_closed)
        self.timeline.measured.connect(card.measured)
        card.measured.connect(self._curve_grew)
        known = None if folder else self._around_known()
        look = self._look_around(folder, known)
        if look.done.wait(SOON) and self._take_look(look):
            known = self._around_known()
        offers = self._fill_card(known, look.why)
        if not part:
            part = {"Side by side": BESIDE, "Difference": LESS, "Composite": COMPOSITE}.get(self.page.combined(), saved(*PART))
            if part not in offers or not offers[part].rows:
                part = next((other for other, offer in offers.items() if offer.rows), COMPOSITE)
        card.show_part(part)
        for used in (card.chosen, card.files_wanted):
            used.connect(lambda _what: QSettings("SolarViewer", "SolarViewer").setValue(PART[0], card.part))
        card.open_at(at or self.page.header.combine_button, kind)

    def _card_closed(self):
        self._composite_card = None

    def _look_around(self, folder, known):
        """Find out what is around the image: the card, if it is open, then
        shows that. Returns the Look."""
        files, path = self.composite_files()
        folder, when = folder or self.composite_folder, self._time_of_image()
        others = [image for image in self._images_open() if image.path not in self._copies_open()]
        look = self._composite_look
        if look is not None and (look.path, look.files, look.folder, look.when, look.others) == (path, files, folder, when, others):
            return look  # (it is looked for already)
        self._end_look()
        look = self._composite_look = Look(path, files, folder, known, when, others)
        look.told.connect(self._near_told, Qt.QueuedConnection)
        look.ended.connect(self._looked, Qt.QueuedConnection)
        look.start()
        return look

    def _end_look(self):
        """What is still looked for is wanted no more."""
        if self._composite_look is not None:
            self._composite_look.stop()
            self._composite_look = None

    def _near_told(self, look):
        if look is self._composite_look:
            self._near_found = (look.path, look.when), look.near
            self.tell_the_card()

    def _looked(self, look):
        if self._take_look(look) and self._composite_card is not None:
            self._fill_card(self._around_known(), look.why)

    def _take_look(self, look):
        """Keep what a ``look`` has found. False if nobody waits for it any more."""
        if look is not self._composite_look:
            return False
        self._composite_look = None
        self._composite_found = look.around
        self._near_found = (look.path, look.when), look.near
        return True

    def _look_elsewhere(self):
        """The images of the other frequencies are in another folder, which the
        user chooses."""
        files, path = self.composite_files()
        if isinstance(files, Away):
            self.show_status_message(files.why)
            return
        start = files.path.dirname(path)
        if files is HERE:
            folder = choose_folder(self, "Choose the folder with the images of the other frequencies", start, within=True)
        else:
            folder = self._folder_on_server(files.files, start)
        if folder:
            self.offer_composites(folder)

    def _folder_on_server(self, files, start):
        """The folder the user chooses on the server of ``files``, from
        ``start`` on; "" if none."""
        from ..remote import RemoteFileBrowser

        RemoteFileBrowser._last_paths[files.host] = start
        picked = []
        browser = RemoteFileBrowser(files.connection, cache=files.cache, parent=self, pick="folder")
        browser.pathPicked.connect(picked.append)
        browser.exec_()
        return picked[0] if picked else ""

    def _look_now(self):
        """Find out what is around the image, the window waiting for it. Returns
        whether that is known; the status bar says why not."""
        (files, path), stop, when = self.composite_files(), threading.Event(), self._time_of_image()
        others = [image for image in self._images_open() if image.path not in self._copies_open()]

        def work(known):
            return nearest_of(when, others, stop.is_set), look_around(
                path, files, self.composite_folder, known, stop.is_set
            )

        try:
            near, self._composite_found = run_in_thread(
                self, "Looking for the images of the same time…", work, self._around_known()
            )
            self._near_found = (path, when), near
            clear_fault(self, THE_PICTURE)
            return True
        except Cancelled:
            stop.set()
            self.show_status_message(NO_COMPOSITE)
        except Exception as e:
            logger.exception("The images of the other frequencies could not be looked for")
            fault(self, "The images of the same time could not be looked for", e, about=THE_PICTURE)
        return False

    # ------------------------------------------------- what is known for it
    def _around_known(self):
        """The companions.Around of the image shown, None if it is not known:
        that which was found last, or the composite's."""
        path = self.composite_files()[1]
        known = self._composite_found, self.composite_around
        around = next((around for around in known if around is not None and around.path == path), None)
        return around and around.of_plane(self.planes(), self.plane)

    def tell_the_card(self):
        """More is known of the images there are: the card, if it is open, says it."""
        if self._composite_card is not None:
            self._fill_card(self._around_known())

    def _curve_grew(self):
        if self._peak_awaited and self._highest() is not None:
            self.tell_the_card()

    def _highest(self):
        """The image that the curve of the strip is highest at: "" without one, None
        while they are measured."""
        line, track = self.timeline, self.timeline.strip.track
        if line.along_planes:
            return ""
        if 0 <= track.highest < len(line.steps):
            return line.steps[track.highest]
        return None if line.strip.isVisible() and track.values is not None and track.measured < 1 else ""

    def _fill_card(self, around, why=""):
        """The rows of the card, with what is ``around`` the image: None while
        it is looked for, or if it was not found and ``why``. Returns the Offer of each
        part."""
        shown = self._shown_image()
        name = " · ".join(of_cube(part) or part for part in without_spacecraft(self.own_name()).split(" · "))
        subject = " · ".join(filter(None, (shown.clock, name)))
        one_by_one = not (self._is_remote_mode or self.why_no_overview())
        composite, peak = self.composite, self._highest()
        self._peak_awaited = peak is None
        apart = [name for name, _image in self.images_of_composite()] if composite is not None else ()
        offers = {
            COMPOSITE: offered(choices(shown, around, self._picked, why))._replace(no_files=shown.no_place),
            BESIDE: beside(
                shown, around, Page(len(self.page.panes), self.page.layout_size, tuple(apart)), peak,
                len(self._file_list) if one_by_one else 0,
            ),
            LESS: less(shown, self._stepped_through()),
        }
        self._composite_card.show_offers(subject, offers, {*self._kinds_there(), *self._differences_there()})
        return offers

    def _kinds_there(self):
        """The kinds of rows whose images are in the composite."""
        composite = self.composite
        if composite is None:
            return ()
        kinds = {"corona" if picture.ring[0] else "euv" for picture in composite.pictures}
        if composite.kind != "frequencies":
            kinds.add({"polarization": "stokes"}.get(composite.kind, composite.kind))
        elif len(composite.layers) > 1:
            kinds.add("frequencies" if composite.colour else "contours")
        return kinds

    def _differences_there(self):
        """The kind of row whose difference is on screen."""
        asked = self.difference
        if asked is None:
            return ()
        if asked.kind == "running":
            return ("running" if asked == Difference("running") else "over",)
        if asked.kind == "ratio":
            return ("ratio",)
        return ("base" if not asked.base else "this" if asked.base == self.source_path() else "other",)

    def _stepped_through(self):
        """The combine_choices.Stepped of the images one steps through."""
        path = self.source_path()
        found = self._beside.series_of(path) if self._beside is not None and not self._is_remote_mode else None
        series, index = found or (None, 0)
        base = self.base_chosen()[0]
        return Stepped(
            count=len(self._file_list),
            series=series,
            index=index,
            server=self._is_remote_mode,
            cube=any(axis.kind == "Time" and axis.size > 1 for axis in self.planes().axes),
            base=base,
            base_name=os.path.basename(base.rstrip("/")),
            ago=self.running_over,
        )

    def _shown_image(self):
        """The composite_choices.Shown of the image on screen."""
        try:
            self._place_of_axes()
            no_place = ""
        except ValueError as e:
            no_place = str(e)
        path, kind = self.composite_files()[1], self.image_kind()
        frequency = self.image_frequency()
        hertz = frequency and frequency * 1e6
        around = self._around_known() if self._is_remote_mode else None
        if around is not None and not around.own.channels:
            hertz = around.own.frequency or hertz  # (as its series has it: by the name, which may have it rounded)
        opened, when = tuple(self._images_open()), self._time_of_image()
        of, near = self._near_found
        copies = self._copies_open()
        known = of == (path, when) and all(image.path in near or image.path in copies for image in opened)
        return Shown(
            path=path,
            kind=kind,
            name=self._name_of_kind(kind),
            time=when,
            frequency=hertz,
            plane=self.plane,
            product=self.stokes_combo.currentText(),
            stokes=tuple(self._available_stokes),
            no_place=no_place,
            beside=tuple(pane.as_open() for pane in self.images_beside() if pane is not self),
            open=opened,
            under=tuple(self._kinds_there()),
            near=tuple(near.items()) if known or not opened else None,
        )

    def image_kind(self):
        """What the image shown is to a composite (composite_sorting.kind_of)."""
        return kind_of(self.current_header or {}, self.source_path(), self.image_frequency())

    def images_beside(self):
        """The panes of the page that have an image, this one too."""
        return [pane for pane in self.page.panes if pane.current_image_data is not None]

    def as_open(self):
        """The image of the pane as a composite_choices.Open."""
        kind = self.image_kind()
        layers = self.layers_to_give() if kind == "radio" else ()
        return Open(self.source_path(), self._name_of_kind(kind), kind, self._time_of_image(), layers)

    def _name_of_kind(self, kind):
        """What the image, of this ``kind``, is called among others."""
        return self.own_name() if kind == "radio" else short_name(self.current_header or {}, self.source_path())

    def _others_open(self):
        """The other panes of the window that have an image of another file."""
        others = [pane for pane in self.window().all_panes() if pane.current_image_data is not None]
        return [pane for pane in others if pane.source_path() != self.source_path()]

    def _images_open(self):
        """The images of the other panes of the window, each file once, as
        composite_choices.Open."""
        return {pane.source_path(): pane.as_open() for pane in self._others_open()}.values()

    def _copies_open(self):
        """Those of them that are copies of a server's: beside them are none of theirs."""
        return {pane.source_path() for pane in self._others_open() if pane._is_remote_mode}

    def layers_to_give(self):
        """What the radio image of the pane gives another composite: the layers
        of its own one, if that has several frequencies, or itself."""
        from ..processing.composite import Layer

        composite = self.composite
        if composite is not None and composite.kind == "frequencies" and all(layer.path for layer in composite.layers):
            return composite.layers
        frequency = self.image_frequency()
        product = layers_of(self.stokes_combo.currentText())
        return (Layer(self.source_path(), product, self.plane, frequency and frequency * 1e6),)

    def images_of_composite(self):
        """[(what it is called, its Placed)] of each image of the composite, the lowest
        frequency, or the first in time, first."""
        from ..processing.companions import of_channels
        from ..processing.composite_words import layer_row, picture_row

        drawing, images = self._composite_drawing, []
        if self.composite is None or drawing is None:
            return images
        facts = drawing.facts
        layers, files = facts.composite.layers, self.layer_files()
        cube, of_v = of_channels(layers), facts.composite.kind == "polarization"
        there = [number for number in range(len(layers)) if files[number] and not facts.layers[number].error]
        names, times = [layer_row(facts, number).name for number in there], [facts.layers[number].time for number in there]
        if facts.composite.kind == "times" and times and all(times):
            names = listed_clocks(*times)  # (as the other rows of the card have them)
        for name, number in zip(names, there):
            layer, plane = layers[number], layers[number].plane if cube else None
            images.append((name, Placed(files[number], not layer.like, plane, layer.stokes if of_v else "")))
        for number, picture in enumerate(facts.composite.pictures):
            if picture.path and not facts.pictures[number].error:
                images.append((picture_row(facts, number).name, Placed(picture.path)))
        return images

    # ----------------------------------------------------- what the rows do
    def make_choice(self, choice):
        """Do what a row of the card says."""
        if choice.kind in SIDE_BY_SIDE:
            self._put_beside(choice)
        elif choice.kind in DIFFERENCES:
            self._show_less(choice)
        elif self.difference is None or self.set_difference(None):  # (a composite is of the images themselves)
            self._make_choice(choice)

    def _combine_files(self, part):
        """Images that the user chooses, with that of the pane."""
        if part == COMPOSITE:
            self._make_of_files()
        else:
            self.choose_beside()

    def choose_beside(self):
        """Show images that the user chooses side by side with that of the pane."""
        paths = choose_images(self, "Images side by side with this one", self.source_folder(), "Add")
        if paths:
            self.window().open_beside(self, [Placed(path) for path in paths])

    # --- side by side
    def shows(self, image):
        """Whether the pane shows the ``image`` (a Placed)."""
        here = image.path in (self.source_path(), self.composite_files()[1])
        same = image.plane in (None, self.plane) and image.stokes in ("", self.stokes_combo.currentText())
        return here and same

    def _put_beside(self, choice):
        """Side by side with the image, or room for more."""
        window, option, page = self.window(), choice.option, self.page
        if choice.kind == "places":
            page.choose_layout(int(option.name))
        elif choice.kind == "pick":
            if not self.overview_open():
                self.toggle_overview()
        elif choice.kind == "next":
            window.open_beside(self, [Placed(option.path)])
        elif choice.kind == "apart":
            window.open_beside(self, [image for _name, image in self.images_of_composite()], anew=True)
        else:
            around = self._around_known()
            if around is None:
                return  # (the pane went to another image in between)
            found = [around.spectrum()[i] for i in choice.chosen] if choice.kind == "spectrum" else option.layers
            cube = len({one.path for one in found}) < len(found)
            count = window.open_beside(
                self, [Placed(one.path, True, one.plane if cube else None) for one in found],
                one_range=choice.kind != "spectrum", anew=True,
            )
            if count and choice.kind == "spectrum" and not cube:  # (one moment: they go on to the next one together)
                window.tab_widget.currentWidget().page.set_sync("frames", True)

    # --- a difference
    def _show_less(self, choice):
        """The image minus another one."""
        kind, option = choice.kind, choice.option
        self.page.player.hold()  # (a movie goes on once that is read)
        if kind == "running":
            self.set_difference(Difference("running"))
        elif kind == "over":
            self.running_over = ago_from(option.name)
            self.set_difference(self.running_over)
        elif kind == "base" or kind == "ratio" and option.title == DIFFERENCES["ratio"]:
            self.compare_with("", ratio=kind == "ratio")
        elif kind == "this" or option.path == self.source_path():
            self.use_as_base(ratio=kind == "ratio")
        else:
            asked = ("Minus which image?", "Subtract") if kind == "other" else ("Divided by which image?", "Divide")
            path = option.path or choose_image(self, asked[0], self.source_folder(), asked[1])
            if path:
                self.compare_with(path, ratio=kind == "ratio")

    # ------------------------------------- a file of another instrument (put_it.py)
    def put_on_top(self, path):
        """The image in the file ``path``, or the one of its folder that is nearest in
        time, and that of the pane in one picture. Returns whether that is shown."""
        was, path = self.composite, self.nearest_in_its_folder(path)
        if path:
            self.composite_with([path])
        done = not self._gone() and self.composite is not None and self.composite is not was
        if done:
            self._look_for_nearer(path)
        return done

    def put_beside(self, path):
        """The same in a pane beside this one."""
        path = self.nearest_in_its_folder(path)
        done = bool(path) and bool(self.window().open_beside(self, [Placed(path)]))
        if done:
            self._look_for_nearer(path)
        return done

    def nearest_in_its_folder(self, path):
        """The image of the folder of ``path`` that is nearest in time to that of the
        pane; "" if the user cancels."""
        when = self._time_of_image()
        try:
            return run_in_thread(self, "Looking for the image of the same time…", nearest_to, when, path).path
        except Cancelled:
            self.show_status_message("Stopped: nothing was changed")
            return ""

    def _look_for_nearer(self, path):
        """The image ``path`` was put with that of the pane, as near in time as its folder
        has one. If that is not of the same moment, the pane's own folder may have one that
        is: it is looked for on a thread, and offered."""
        own, when = os.path.abspath(self.source_path()), self._time_of_image()
        if when is None or self._is_remote_mode:  # (beside the copy of a server's image are none of its folder)
            return

        def nearer():
            taken = HERE.frames([path])[0].time
            if taken is None or abs((taken - when).total_seconds()) <= MOMENT:
                return None
            found = nearest_to(taken, own)
            if found.path == own or found.time is None or 2 * abs(found.time - taken) > abs(when - taken):
                return None
            return short_name(image_header(path), path) or "The other image", taken, found

        from ..ui.download_parts import ask_in_background

        ask_in_background((own, path), nearer, lambda _asked, answer: self._offer_nearer(own, when, answer))

    def _offer_nearer(self, own, when, answer):
        """Say what _look_for_nearer has found, unless the pane has gone on meanwhile."""
        if not isinstance(answer, tuple) or self._gone() or os.path.abspath(self.source_path()) != own:
            return
        name, taken, found = answer
        clock = listed_clocks(found.time)[0]
        apart = offset_text((found.time - taken).total_seconds())[1:]
        toast(
            self, f"{name} was taken {in_words(offset_text((taken - when).total_seconds()))} than this image",
            f"The image of {clock} in this folder is {f'{apart} from it' if apart else 'of its very moment'}",
            link=(f"Go to {clock}", lambda: None if self._gone() else self.go_to_file(found.path)), tone="warning",
        )

    def _gone(self):
        return sip.isdeleted(self) or self.page.closed


class CombineCommandsMixin:
    """The window's side of it: images that open beside one another.

    Mixed into :class:`SolarRadioImageViewerApp`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_before``, ``_open_pane``, ``_pane_state``, ``_renew_region_keys``, ``_restoring``, ``say_unopened``,
    ``session_state``, ``show_side_by_side``, ``statusBar``
    """

    def open_beside(self, pane, images, one_range=False, anew=False):
        """Show the ``images`` (Placed) side by side with that of ``pane``, in its tab;
        ``anew``: they are to be together by themselves, that of the pane among them in
        its order, and have a tab of their own where the pane has others beside it.
        ``one_range``: all in one range, else each has its own. Returns how many
        there are now, 0 if none came."""
        page = pane.page
        room = MAX_PANES - len(page.panes)
        own, wanted = next((n for n, image in enumerate(images) if pane.shows(image)), None) if anew else None, len(images)
        if anew:
            images, own = _at_most(MAX_PANES, images, own)
        if anew and len(page.panes) > 1:
            return self._open_in_new_tab(pane, images, one_range)
        pane.close_overview()  # (its image is to be seen beside the others)
        together = anew and pane.composite_is_on()
        if together:
            pane.show_composite(False)  # (each is to be seen by itself)
        if own is not None:
            slots = [own, *(n for n in range(len(images)) if n != own)]
            panes = page.arrange(max(len(images), page.layout_size), slots, page.full_axes, page.colorbar)
            others = [(images[slot], panes[slot]) for slot in slots[1:]]
        else:
            others = [(image, None) for image in images[:room]]
        with page.places_for(sum(place is None for _image, place in others)):
            there, note, refused = self._open_each(pane, others)
        if there and one_range:
            pane.keep_range_switch.setChecked(True)  # (of this page: the user's setting stays as it is)
        elif together and not there:
            pane.show_composite(True)
        left, count = wanted - len(others) - (own is not None), len(page.panes)
        if there:
            said = f"{count} images side by side" + (f", {note[:1].lower()}{note[1:]}" if note else "")
            self.statusBar().showMessage(said + (f", {left} left out: a tab has room for {MAX_PANES}" if left > 0 else ""))
        if refused:
            title = files_not_opened(len(refused), len(others), "images") if len(others) > 1 else None
            self.say_unopened(refused, len(others), title)
        return count if there else 0

    def _open_each(self, pane, others):
        """Open each image of ``others``, [(its Placed, the empty pane it is for, or None
        for a new one)], beside that of ``pane``: each has its place first, and says there
        what it waits for. Returns how many opened, what there is to say of how they are
        shown, and why some did not open (as say_unopened takes it). The user can cancel;
        panes without an image go again."""
        from ..ui.background import one_wait
        from ..ui.busy import busy

        page, files, refused, note = pane.page, Files(), [], ""
        came, strange = [], []
        state = self._pane_state(pane, files)
        self._restoring, self._before = True, self.session_state(Files())  # (a session kept now is of what was there)
        try:
            with busy("Opening the images…", self), one_wait(self) as work:
                others = [(image, place or page.new_pane(coming=True)) for image, place in others]
                for image, new in others:
                    new.linked = False  # (until it is there it follows nobody)
                    if not (image.like and "server" in state["file"]):  # (one of a server's says itself where it is)
                        new.await_image(image.path, at_once=True)
                for number, (image, new) in enumerate(others, 1):
                    came.append(new)
                    if not self._open_pane(new, state_of(image, state, files), files, refused, work, (number, len(others))):
                        break
                    if not image.like:
                        strange.append(new)
        finally:
            self._restoring, self._before = False, None
            for new in list(page.panes):
                if new is not pane and new.current_image_data is None and new.session_waiting is None:
                    page.remove_pane(new)
                elif new in came:  # (those that were there go on as the user has them)
                    new.linked = True
                    note = (page.sync.joined(new) if new in strange else page.sync.linked(new)) or note
            if len(page.panes) == 1:
                page.set_layout(1)
        page.set_active_pane(pane)
        self._renew_region_keys(page)
        page.refresh_sync()
        self.open_waiting_images()  # (those of a server come only now)
        return sum(new in page.panes for new in came), note, refused

    def _open_in_new_tab(self, pane, images, one_range):
        files = Files()
        state = self._pane_state(pane, files)
        page = self.show_side_by_side([state_of(image, state, files) for image in images], files)
        if page is None:
            return 0
        if one_range:
            page.active_pane.keep_range_switch.setChecked(True)
        return len(page.panes)


def _at_most(most, images, own):
    """(at most so many of the ``images``, evenly from the first to the last, that at the
    place ``own`` among them; its place then). None: none is to be among them."""
    if len(images) <= most:
        return images, own
    picked = {round(number * (len(images) - 1) / (most - 1)) for number in range(most)}
    if own is not None and own not in picked:
        picked = picked - {min(picked, key=lambda n: abs(n - own))} | {own}
    picked = sorted(picked)
    return [images[n] for n in picked], None if own is None else picked.index(own)


def state_of(image, state, files):
    """What a session would have of a pane with this ``image`` (a Placed), beside the
    pane of which it has the ``state``."""
    named = state["file"]
    named = {**named, "path": image.path} if "server" in named and image.like else files.name(image.path)
    if not image.like:
        return {"file": named}
    own = without_fits({name: kept for name, kept in state.items() if name != "composite"})
    own["file"] = named
    if own.get("display"):  # (in the range that its rule gives it)
        own["display"] = {**own["display"], "range": [None, None], "by_hand": None}
    if image.stokes and own.get("image"):
        own["image"] = {**own["image"], "stokes": image.stokes}
    if "plane" in own:
        number, of = own["plane"]["number"] if image.plane is None else image.plane, own["plane"]["of"]
        if "server" not in named:  # (of a cube with other planes it is the first)
            planes, number = plane_to_show(image.path, number, of)
            of = len(planes)
        own["plane"] = {"number": number, "of": of}
    return own
