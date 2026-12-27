"""
How a composite (core/composite.py) is begun and changed: the button under the
image and the card over it, and the commands of Image > Composite.

What belongs with the image on screen is looked for on a thread. The card is
there at once and says so; what it is asked for meanwhile is made when that is
known.
"""

import logging
import threading

from PyQt5.QtCore import QObject, Qt, pyqtSignal
from PyQt5.QtWidgets import QAction, QFileDialog

from ..processing.companions import HERE, Away, look
from ..processing.composite_choices import (
    ROWS,
    TITLES,
    Open,
    Shown,
    choices,
    layers_of,
    made_of,
    to_remember,
)
from ..processing.composite_sorting import composite_of, in_files, kind_of
from ..processing.instruments import short_name
from ..ui.background import Cancelled, run_in_thread
from ..ui.errors import COMPOSITE_NEEDED, ITSELF_NEEDED, say_image_needed
from ..ui.icons import launcher_icon
from ..ui.open_image import choose_image, choose_images
from ..ui.styles import themed
from ..ui.widgets import segmented

logger = logging.getLogger(__name__)

# What the commands of Image > Composite do, by the kind of row they make
COMMANDS = {
    "frequencies": "Every frequency of the folder at the time of the image, each in a colour of its own",
    "contours": "The 50% contour of every frequency at the time of the image, over the image",
    "euv": "An image of the extreme ultraviolet under the image: one that is open, the nearest from Helioviewer, a file",
    "corona": "A coronagraph's image round the image: one that is open, the nearest from Helioviewer, a file",
    "radio": "A radio image over an image of the extreme ultraviolet or of a coronagraph: one that is open, or a file",
    "channels": "An image of the extreme ultraviolet and two at other wavelengths in red, green and blue",
    "times": "The image and two others of its series in red, green and blue: grey is what stayed the same",
    "stokes": "Stokes I as brightness and Stokes V as colour: red where it is above 0, blue where it is below",
    "page": "The images side by side on this page, together in the active pane",
    "files": "Several files with the image: frequencies, times or channels in colours, over pictures of the Sun",
}
ASK = "euv", "corona", "radio"  # which image it is to be, is asked with the card
# ... and what is said of them where the image shown is not one they are made of
_MADE_OF = {
    "frequencies": "a radio image",
    "contours": "a radio image",
    "stokes": "a radio image with Stokes I and V",
    "euv": "a radio image, or one of a coronagraph,",
    "radio": "an image of the extreme ultraviolet, or of a coronagraph,",
    "channels": "an image of the extreme ultraviolet",
}
NOT_OF_THIS = {
    **{kind: f"Not of this image: show {what} first" for kind, what in _MADE_OF.items()},
    "page": "Show several images side by side on this page first, with the layout buttons under the image",
}
BUTTON_TIP = "Composite (C): several images in one picture"


def needs_of(kind):
    """Whether a pane has an image that the composite ``kind`` is made of."""
    if kind == "page":
        return lambda pane: pane.compared is None and len(pane.images_beside()) > 1
    planes = {"I", "V"} if kind == "stokes" else set()
    return lambda pane: (
        pane.compared is None and kind in ROWS[pane.image_kind()] and planes <= set(pane._available_stokes)
    )


class _Look(QObject):
    """What there is around the image ``path``, looked for on a thread while its
    pane goes on: ``ended(self)`` on the window's thread, with ``around`` (a
    companions.Around) or ``why`` there is none."""

    ended = pyqtSignal(object)
    _running: set = set()  # kept from the garbage collector until they end

    def __init__(self, path, files, folder=None, known=None):
        super().__init__()
        self.path, self.files, self.folder, self.known = path, files, folder, known
        self.around, self.why, self._stop = None, "", threading.Event()

    def start(self):
        _Look._running.add(self)
        self.ended.connect(_Look._running.discard)
        threading.Thread(target=self._run, name="look-around", daemon=True).start()

    def stop(self):
        self._stop.set()

    def _run(self):
        try:
            self.around = _look_around(self.path, self.files, self.folder, self.known, self._stop.is_set)
        except Exception as e:
            logger.exception("The images of the other frequencies could not be looked for")
            self.why = f"The folder could not be read: {e}"
        self.ended.emit(self)


def _look_around(path, files, folder=None, known=None, cancelled=None):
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


class CompositeControlsMixin:
    """The controls of a pane's composite.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_available_stokes``, ``call_later``, ``canvas_bar``, ``compared``, ``composite``, ``composite_around``,
    ``composite_files``, ``current_header``, ``current_image_data``, ``fetch_images``, ``_fetching``,
    ``image_frequency``, ``_is_remote_mode``, ``own_name``, ``page``, ``_place_of_axes``, ``plane``, ``planes``,
    ``set_composite``, ``show_status_message``, ``shown_composite``, ``source_folder``, ``source_path``,
    ``stokes_combo``, ``_time_of_image``, ``_tool_button``, ``_view_kind``, ``window``
    """

    _picked: dict = {}  # what was chosen the last time in the rows of the card, by their kind (to_remember)
    _composite_card = None
    _composite_look = None  # a _Look that runs
    _composite_found = None  # the Around found last

    # ------------------------------------------------------- the button
    def setup_composite_button(self):
        """The button that starts a composite, in a group of its own. Returns
        that."""
        action = self.composite_action = QAction("Composite", self)
        action.setToolTip(BUTTON_TIP)
        action.triggered.connect(lambda: self.offer_composites())  # (not with its state for a folder)
        button = self.composite_button = self._tool_button(action)
        themed(button, lambda _palette: action.setIcon(launcher_icon("composite.svg")))
        return segmented([button])

    # --------------------------------------------------------- the card
    def offer_composites(self, folder=None, kind=""):
        """The card with what can be made of the image on screen, and of those
        in ``folder`` if it is not to be those beside it. The keys are on the row
        of this ``kind``, if one is asked for."""
        if self.current_image_data is None:
            say_image_needed(self)
            return
        if self.compared is not None:
            self.show_status_message(ITSELF_NEEDED)
            return
        from ..ui.composite_card import CompositeCard

        self.page.player.stop()  # (it is about the image on screen)
        card = self._composite_card = CompositeCard(self.window())
        card.setAttribute(Qt.WA_DeleteOnClose)
        # (once the card has gone and its key press is over)
        card.chosen.connect(lambda choice: self.call_later(0, lambda: self.make_choice(choice)))
        card.elsewhere.connect(lambda: self.call_later(0, self._look_elsewhere))
        card.files_wanted.connect(lambda: self.call_later(0, lambda: self.make_composite("files")))
        card.closed.connect(self._card_closed)
        known = None if folder else self._around_known()
        self._fill_card(known)
        bar = self.canvas_bar
        card.show_above(self.composite_button if self.composite_button.isVisibleTo(bar) else bar, kind)
        self._look_around(folder, known)

    def _card_closed(self):
        self._composite_card = None

    def _look_around(self, folder, known):
        """Find out what is around the image: the card, if it is open, then
        shows that."""
        self._end_look()
        files, path = self.composite_files()
        look = self._composite_look = _Look(path, files, folder or self.composite_folder, known)
        look.ended.connect(self._looked, Qt.QueuedConnection)
        look.start()

    def _end_look(self):
        """What is still looked for is wanted no more."""
        if self._composite_look is not None:
            self._composite_look.stop()
            self._composite_look = None

    def _looked(self, look):
        if look is not self._composite_look:
            return  # (nobody waits for it any more)
        self._composite_look = None
        self._composite_found = look.around
        if self._composite_card is not None:
            self._fill_card(self._around_known(), look.why)

    def _look_elsewhere(self):
        """The images of the other frequencies are in another folder, which the
        user chooses."""
        files, path = self.composite_files()
        if isinstance(files, Away):
            self.show_status_message(files.why)
            return
        start = files.path.dirname(path)
        if files is HERE:
            folder = QFileDialog.getExistingDirectory(self, "Folder with the images of the other frequencies", start)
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

    def _around_known(self):
        """The companions.Around of the image shown, None if it is not known:
        that which was found last, or the composite's."""
        path = self.composite_files()[1]
        known = self._composite_found, self.composite_around
        around = next((around for around in known if around is not None and around.path == path), None)
        return around and around.of_plane(self.planes(), self.plane)

    def _fill_card(self, around, why=""):
        """The rows of the card, with what is ``around`` the image: None while
        it is looked for, or if it was not found and ``why``."""
        shown = self._shown_image()
        subject = ", ".join(filter(None, (self.own_name(), shown.clock)))
        rows = choices(shown, around, self._picked, why)
        self._composite_card.show_choices(f"of {subject}", rows, self._kinds_there(), shown.no_place)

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
        return Shown(
            path=path,
            kind=kind,
            name=self._name_of_kind(kind),
            time=self._time_of_image(),
            frequency=hertz,
            plane=self.plane,
            product=self.stokes_combo.currentText(),
            stokes=tuple(self._available_stokes),
            no_place=no_place,
            beside=tuple(pane.as_open() for pane in self.images_beside() if pane is not self),
            open=tuple(self._images_open()),
            under=tuple(self._kinds_there()),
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

    def _images_open(self):
        """The images of the other panes of the window, each file once, as
        composite_choices.Open."""
        others = [pane for pane in self.window().all_panes() if pane.current_image_data is not None]
        others = [pane for pane in others if pane.source_path() != self.source_path()]
        return {pane.source_path(): pane.as_open() for pane in others}.values()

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

    # ------------------------------------------------------- making one
    def make_composite(self, kind):
        """Make what the row ``kind`` of the card says, as it stands there; if
        that is a question of which image, the card asks it."""
        if self.current_image_data is None:
            say_image_needed(self)
            return
        if kind == "files":
            self._make_of_files()
            return
        if kind in ASK:
            self.offer_composites(kind=kind)
            return
        if not self._look_now():
            return
        rows = choices(self._shown_image(), self._around_known(), self._picked)
        choice = next(row for row in rows if row.kind == kind)
        if not choice.possible:
            self.show_status_message(f"{choice.title}: {choice.said}")
        elif choice.option and any(layer.source for layer in choice.option.layers):
            self.offer_composites(kind=kind)  # (which says that they are fetched)
        else:
            self.make_choice(choice)

    def _look_now(self):
        """Find out what is around the image, the window waiting for it. Returns
        whether that is known; the status bar says why not."""
        (files, path), stop = self.composite_files(), threading.Event()
        try:
            self._composite_found = run_in_thread(
                self, "Looking for the images of the same time…", _look_around,
                path, files, self.composite_folder, self._around_known(), stop.is_set,
            )
            return True
        except Cancelled:
            stop.set()
            self.show_status_message("Composite cancelled")
        except Exception as e:
            logger.exception("The images of the other frequencies could not be looked for")
            self.show_status_message(f"No composite: the folder could not be read: {e}")
        return False

    def make_choice(self, choice):
        """Make what a row of the card says, and have what it needs from
        Helioviewer fetched."""
        option = choice.option
        if option is not None and not (option.path or option.source or option.layers):  # (a file)
            path = choose_image(self, TITLES[choice.kind], self.source_folder())
            if not path:
                return
            choice = choice._replace(options=(option._replace(path=path),), chosen=(0,))
        remembered = to_remember(choice)
        if remembered is not None:
            self._picked[choice.kind] = remembered
        around, looked = self._around_known(), self._is_remote_mode or choice.kind == "page"
        if around is None and looked and self._look_now():  # (what is there has to be fetched, or may be of its series)
            around = self._around_known()
        if around is None and (choice.most or looked):
            return  # (the pane went to another image in between)
        shown = self._shown_image()
        if choice.kind == "page":
            self._make(choice.title, around, composite_of, shown.beside, shown, around)
        else:
            found, before = around.spectrum() if choice.most else (), self.composite
            self._make(choice.title, around, lambda: (made_of(choice, shown, found, before), 0))

    def _make_of_files(self):
        """The image with files that the user chooses."""
        paths = choose_images(self, "Images for a composite", self.source_folder())
        if paths:
            self.composite_with(paths)

    def composite_with(self, paths):
        """Make what the image and those in these files are together."""
        if self._around_known() is None and not self._look_now():
            return  # (that says which of them are of the image's series: these go along with it)
        shown, around = self._shown_image(), self._around_known()
        self._make("Composite", around, lambda: composite_of(in_files(paths), shown, around))

    def _make(self, title, around, work, *args):
        """The pane has the composite that ``work(*args)`` gives on a thread,
        with how many images have no place in it."""
        try:
            composite, left = run_in_thread(self, f"{title}…", work, *args)
        except Cancelled:
            self.show_status_message("Composite cancelled")
            return
        except ValueError as e:
            self.show_status_message(f"No composite: {e}")
            return
        turned = self._view_kind()[0]
        # (the window may have been closed while it was drawn: then there is none)
        if self.set_composite(composite, around) and self.composite is not None:
            self.fetch_images()
            self.show_status_message(self._said_of_composite(turned != self._view_kind()[0], left))

    def _said_of_composite(self, turned, left=0):
        """What the status bar says of a composite that was made. ``turned``: the
        pane went to Solar X/Y with it; ``left``: so many images have no place in
        it."""
        from ..processing.composite_words import source_name, what_it_is

        if self._fetching:
            names = " and ".join(map(source_name, self._fetching))
            return f"{names} {'is' if len(self._fetching) == 1 else 'are'} on the way from Helioviewer"
        facts = self.shown_composite().facts
        composite = facts.composite
        said = f"{'Composite' if composite.colour else 'Contours'} of {what_it_is(facts)}"
        missing = sum(bool(drawn.error) for drawn in (*facts.layers, *facts.pictures))
        if missing:
            said += f", {missing} not drawn"
        if left:
            said += f", {left} left out"
        return f"{said}{', in Solar XY' if turned else ''}: C shows the image alone"


class CompositeCommandsMixin:
    """Image > Composite in the main window: the rows of the card as commands of
    the active pane.

    Mixed into :class:`SolarRadioImageViewerApp`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_action``, ``tab_widget``
    """

    def setup_composite_menu(self, menu):
        """Fill Image > Composite."""
        for kind in COMMANDS:
            self._action(
                menu, f"{TITLES[kind]}…" if kind in ASK else TITLES[kind],
                lambda _on=False, kind=kind: self.tab_widget.currentWidget().make_composite(kind),
                COMMANDS[kind], needs=(ITSELF_NEEDED, NOT_OF_THIS.get(kind, ITSELF_NEEDED)))
        menu.addSeparator()
        self._action(
            menu, "Composite or one image", lambda: self.tab_widget.currentWidget().composite_or_image(),
            "Show the image of the tab alone, or the composite again (the C key)", needs=COMPOSITE_NEEDED)
        self._action(
            menu, "Close composite", self._close_composite,
            "The image of the tab alone from now on, as it was before the composite", needs=COMPOSITE_NEEDED)

    def _close_composite(self):
        pane = self.tab_widget.currentWidget()
        pane.set_composite(None)
        pane.show_status_message("Composite closed")
