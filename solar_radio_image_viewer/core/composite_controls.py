"""
How a composite (core/composite.py) is begun: from a row of the Combine card
(core/combine.py), a command of the menu Combine, or files that are chosen.
"""

from PyQt5.QtWidgets import QAction

from ..processing.composite_choices import ROWS, TITLES, choices, made_of, to_remember
from ..processing.composite_sorting import composite_of, in_files
from ..ui.background import Cancelled, run_in_thread
from ..ui.errors import COMPOSITE_NEEDED, ITSELF_NEEDED, say_image_needed
from ..ui.open_image import choose_image, choose_images
from .combine import CombineCommandsMixin, CombineMixin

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


class CompositeControlsMixin(CombineMixin):
    """What makes a composite of a pane's image and others.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``composite``, ``current_image_data``, ``difference``, ``fetch_images``, ``_fetching``, ``_is_remote_mode``,
    ``set_composite``, ``set_difference``, ``show_status_message``, ``shown_composite``, ``source_folder``,
    ``_view_kind``, and those of :class:`CombineMixin`
    """

    _picked: dict = {}  # what was chosen the last time in the rows of the card, by their kind (to_remember)

    # ------------------------------------------------------- the command
    def setup_composite_action(self):
        """What starts a composite."""
        action = self.composite_action = QAction("Composite", self)
        action.setToolTip(BUTTON_TIP)
        action.triggered.connect(lambda: self.offer_composites())  # (not with its state for a folder)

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

    def _make_choice(self, choice):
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


class CompositeCommandsMixin(CombineCommandsMixin):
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
