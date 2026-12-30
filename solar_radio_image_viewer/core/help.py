"""
The Help menu's windows: the keyboard shortcuts, where the commands of 1.4 are
now, What's new, About, checking for updates; and the tutorial, which no menu has.
"""

from PyQt5.QtCore import Qt

from ..dialogs import AboutDialog, ShortcutsDialog, UpdateDialog, whats_new
from ..dialogs.whats_new import WhatsNewDialog
from ..dialogs.where_is_it import WhereIsItDialog
from ..ui.errors import IMAGE_NEEDED, ONE_IMAGE_NEEDED
from ..ui.geometry import bring_forward
from ..ui.messages import notice_of, toast
from ..utils.saved_settings import saved
from .full_screen import HIDES
from .keys_card import KeysCard
from .moved import Now
from .places import COMMANDS
from .pointing import TO_THE_LIST, Pointer, part_of

KEYS_ON_PICTURE = "keys/on_the_picture"  # the setting


class HelpMixin:
    """Shows the Help menu's windows, and the first steps on the window itself.

    Mixed into :class:`SolarRadioImageViewerApp`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_open_dialogs``, ``activity_area``, ``banner``, ``commands``, ``full_screen``, ``look_up_commands``,
    ``pane_changed``, ``refresh_welcome``, ``settings``, ``tab_widget``, ``update_btn``, ``why_not``
    """

    keys_card = None  # the few keys on the picture, while they are there
    _pointer = None  # what points at a place, once something was asked for

    def _show_one(self, kind, make=None):
        """Show the window of the class ``kind``: the one open, brought to
        the front, else a new one (``make()``, or ``kind`` on this window),
        kept until it is closed. Returns it."""
        dialog = next((d for d in self._open_dialogs if isinstance(d, kind)), None)
        if dialog is None:
            dialog = make() if make is not None else kind(self)
            dialog.setAttribute(Qt.WA_DeleteOnClose)
            dialog.destroyed.connect(
                lambda: (
                    self._open_dialogs.remove(dialog)
                    if dialog in self._open_dialogs
                    else None
                )
            )
            self._open_dialogs.append(dialog)
        bring_forward(dialog)
        return dialog

    def show_update_dialog(self):
        """Look for a newer version, and offer to install it."""

        def make():
            dialog = UpdateDialog(self)
            # Installed, or not wanted: the note in the status bar goes
            for signal in (dialog.updated, dialog.skipped):
                signal.connect(lambda *_: self.update_btn.setVisible(False))
            return dialog

        self._show_one(UpdateDialog, make)

    def show_about_dialog(self):
        self._show_one(AboutDialog)

    def show_report(self):
        from ..dialogs.report import report_problem

        report_problem(self)

    first_steps = None  # the cards that are on the window (ui/first_steps.py)

    def show_first_steps(self, *_checked):
        """Cards on this window itself that show its main things, one after the other;
        asked for again, from the first one."""
        from ..ui.first_steps import FirstSteps

        if self.first_steps is not None:
            self.first_steps.end()
        if self.full_screen.on:
            self.full_screen.toggle()  # (which hides most of what they show)
        notice_of(self).hide()  # (what offered them)
        self.first_steps = FirstSteps(self)
        self.first_steps.ended.connect(self._first_steps_over)

    def _first_steps_over(self):
        self.first_steps = None

    def tell_who_comes_back(self):
        """Somebody who used an earlier version hears once, as the first image is there, that
        the menus are others, with the way to what they look for."""
        if whats_new.untold():
            self.pane_changed.connect(self._tell_of_the_menus)

    def _tell_of_the_menus(self):
        pane = self.tab_widget.currentWidget()
        if pane is None or pane.current_image_data is None or self.first_steps is not None or self.full_screen.on:
            return
        if whats_new.untold():  # (not read since on the start page, nor said by another window)
            if self.banner.isVisible():
                return  # (what is wrong comes first)
            self.settings.setValue(whats_new.TOLD, whats_new.VERSION)
            self.banner.say(
                f"New in {whats_new.VERSION}: the menus and many names have changed, and Space plays the images.",
                "info", ("Where is it now?", self.show_where_is_it))
        self.pane_changed.disconnect(self._tell_of_the_menus)

    def show_whats_new(self):
        """What is new in this version, beside this window."""
        self._show_one(WhatsNewDialog)
        self.refresh_welcome()  # (which points to it till it has been opened)

    def show_keyboard_shortcuts(self, words=""):
        """Every key and mouse gesture, or those for ``words``; while all images are shown those of that first."""
        pane = self.tab_widget.currentWidget()
        first = "All images" if pane is not None and pane.overview_open() else ""
        dialog = self._show_one(ShortcutsDialog, lambda: ShortcutsDialog(
            self, first, (saved(KEYS_ON_PICTURE, False), self.show_keys_card), self.find_command))
        if words:
            dialog.search.setText(words)

    def show_where_is_it(self, words=""):
        """What the versions before had beside what it is called now, and where; or
        what there is of it for ``words``."""
        dialog = self._show_one(WhereIsItDialog)
        if words:
            dialog.search.setText(words)

    @property
    def pointer(self):
        """What points at a place in this window (core/pointing.py)."""
        if self._pointer is None:
            self._pointer = Pointer(self)
        return self._pointer

    def show_place(self, one, back=None, returns=TO_THE_LIST):
        """Point at where ``one``, a record of core.moved, is now; ``back`` is the
        way back to where that was asked, which the link ``returns`` names. False if
        it is not to be seen now."""
        pane = self.tab_widget.currentWidget()
        self.look_up_commands()
        for what in one.shown_by:
            words = one.new_name, one.new_place, one.keys, one.remark or ("" if what in one.itself else _there_for(one))
            if what in COMMANDS:
                action = self.commands.get(what)
                shown = action is not None and self.pointer.point_at_command(action, *words, back, returns)
            else:
                part = part_of(pane, what)
                shown = part is not None and self.pointer.point_at_part(part, *words, back, returns)
            if shown:
                return True
        return False

    def why_no_place(self, one):
        """Why the place of ``one`` cannot be shown now."""
        if self.full_screen.on:
            return HIDES
        command = one.window or (None if isinstance(one.now, Now) else one.now)
        action = self.commands.get(command)
        if action is not None and action.isVisible() and self.menuBar().isNativeMenuBar():  # (as on a Mac: nothing is drawn over that)
            opens = COMMANDS[command].place
            return f"{opens} opens that window" if one.window else "It is in the menu bar, at the top of the screen"
        why = "" if action is None else self.why_not(command)
        if why:
            return f"Not in the menu now. {why}"
        return _there_for(one) or self._in_its_place() or "It is not to be seen just now"

    def _in_its_place(self):
        """What there is instead of the picture of one image, or of its colours, and
        what brings those; "" if nothing is."""
        pane = self.tab_widget.currentWidget()
        if pane is None or pane.current_image_data is None:  # (the start page)
            return IMAGE_NEEDED
        if pane.overview_open():
            return "All images hides it: O or Esc goes back to the picture"
        return ONE_IMAGE_NEEDED if pane.composite_is_on() else ""

    def say_place(self, one):
        """Point at where ``one`` is, or say in words where, and why it is not
        to be seen: what the finder does with what is no command."""
        if not self.show_place(one):
            toast(self, f"{one.new_name}: {one.new_place}", f"{self.why_no_place(one)}.")

    def show_keys_card(self, on):
        """Have a few keys on the picture, or not; kept for the next start."""
        self.settings.setValue(KEYS_ON_PICTURE, on)
        self.place_keys_card()
        for dialog in self._open_dialogs:
            if isinstance(dialog, ShortcutsDialog):
                dialog.on_picture.setChecked(on)  # (its own cross may have put it away)

    def place_keys_card(self):
        """Have the card where it belongs: over the picture of the page shown,
        and nowhere without one."""
        wanted = saved(KEYS_ON_PICTURE, False)
        if wanted and self.keys_card is None:
            self.keys_card = KeysCard(self, lambda: self.show_keys_card(False))
        if self.keys_card is not None:
            pane = self.tab_widget.currentWidget()
            there = wanted and pane is not None and pane.current_image_data is not None
            self.keys_card.stand_over(self.activity_area() if there else None)

    def show_tutorial(self, section=None):
        """Show the tutorial (not in the Help menu for now), beside the main
        window and not modal, so that its steps can be followed here: the one window
        of it, brought to the front if it is open already. ``section``, a
        section's id ("contours"), opens it there (a menu's ``checked``
        is ignored). Returns the tutorial's window."""
        from ..tutorial import TutorialDialog

        if not isinstance(section, str):
            section = None
        dialog = self._show_one(TutorialDialog, lambda: TutorialDialog(self, section))
        if section:
            dialog.show_section(section)
        return dialog


def _there_for(one):
    """What brings ``one``, a record of core.moved, "" if that is always there."""
    if one.window:
        return "It is in the window that this opens"
    return f"It is there for {one.there_for}" if one.there_for else ""
