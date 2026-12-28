"""
"Try it" and "Show me": links in a window beside the main window that do what
the main window has, or point at where it is (the tutorial's, and What's new's).
"""

import re

from PyQt5.QtWidgets import QAbstractButton, QAction, QSizePolicy

from ..core.moved import PAGE, THERE_FOR
from ..core.places import BETWEEN, COMMANDS
from ..core.pointing import part_of
from ..ui.widgets import link_button

_NAMES = {command.place: name for name, command in COMMANDS.items()}


def action_name(action):
    """``action``'s text as it is written about: without its mnemonic, and the
    key or the note after it."""
    return action.text().partition("\t")[0].replace("&", "")


def find_action(window, place):
    """The QAction of ``window`` at ``place``, hidden or not, or None: a command
    of core.places by its name there ("save figure") or by its place ("File >
    Save figure…"), or what a menu has that is made as it opens."""
    commands = getattr(window, "commands", {})
    known = commands.get(place) or commands.get(_NAMES.get(place))
    if known is not None or not hasattr(window, "menuBar"):
        return known
    names, actions, found = place.split(BETWEEN), window.menuBar().actions(), None
    for name in names:
        found = next((a for a in actions if not a.isSeparator() and action_name(a) == name), None)
        if found is None:
            return None
        actions = found.menu().actions() if found.menu() is not None else []
    return found


def find_button(window, name):
    """The button or switch of ``window``'s current image tab that is called
    ``name`` (a gear of the inspector by its accessible name), or None."""
    tabs = getattr(window, "tab_widget", None)
    tab = tabs.currentWidget() if tabs is not None else None
    if tab is None:
        return None
    # The tab's own controls, wherever they are shown: what is round the images
    # is the page's (a tool with several forms has an action for each)
    owned = [value for value in vars(tab).values() if isinstance(value, (QAbstractButton, QAction))]
    for place in tab.chrome():
        owned += place.findChildren(QAbstractButton)
    return next((control for control in owned if name in _names(control)), None)


def _names(control):
    """What a button, or the action of a tool, is called."""
    if isinstance(control, QAction):
        return control.text(), re.split(r" \(|:", control.toolTip())[0]
    return control.accessibleName(), control.text()


# A target that is no menu command: what it is, and where
_PLACES = {
    "button": "the {} button beside the picture",
    "switch": "the {} switch beside the picture",
    "tool": "the {} tool beside the picture",
}


def is_part(target):
    """Whether ``target`` is a part of a page of the panel ("Page Display > Range")."""
    return isinstance(target, str) and target.startswith(PAGE)


def find_target(window, target):
    """What ``target`` names in ``window``, or None: a command (see find_action),
    one of _PLACES with its name, or a part of a page of the panel."""
    if is_part(target):
        pane = window.tab_widget.currentWidget() if window is not None else None
        return None if pane is None or pane.current_image_data is None else part_of(pane, target)
    return find_button(window, target[1]) if isinstance(target, tuple) else find_action(window, target)


def _target_words(target):
    if isinstance(target, tuple):
        kind, name = target
        return _PLACES[kind].format(name.lower() if kind == "button" else name)
    return COMMANDS[target].place if target in COMMANDS else target


class TryIt:
    """The links of a window: ``_main`` is the main window (or None), and
    ``_try_links`` those there are, as (button, target)."""

    back_to = "the list"  # what the link beside a place leads back to

    def _link_to(self, target):
        """The link that does ``target``, or, of a part of a page, points at it."""
        return self._try_button(target, "Show me" if is_part(target) else "Try it")

    def _try_button(self, target, text="Try it"):
        button = link_button(text, lambda: self.run(target))
        button.setAutoDefault(False)  # (Enter in a search field is not a click)
        button.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self._try_links.append((button, target))
        return button

    def run(self, target):
        """Do ``target`` in the main window: trigger its menu action, click its
        button, or point at it."""
        found = find_target(self._main, target)
        if is_part(target):
            return found is not None and self._point_at(found, target)
        if found is None or not found.isEnabled():
            self.refresh_try_links()
            return False
        if isinstance(found, QAbstractButton):
            found.click()
        else:
            found.trigger()
        return True

    def _point_at(self, found, target):
        """Point at ``found``, a part of a page. This window, which may lie over it,
        goes out of the way, and is back with the link beside the place. False, and
        it stays, if the part is not to be seen."""
        page, _, part = target.partition(BETWEEN)
        if not self._main.pointer.point_at_part(
                found, part or page, part and page, back=self._come_back, returns=f"Back to {self.back_to}"):
            return False
        self.hide()
        self._main.activateWindow()
        return True

    def _come_back(self):
        self.show()
        self.raise_()
        self.activateWindow()

    def refresh_try_links(self):
        """Each Try it link is there if the main window has its command, and
        greyed while that cannot act, with the reason: the menus leave out what
        is about a cube while there is none, a text that speaks of it says so."""
        alive = []
        for button, target in self._try_links:
            try:
                found = find_target(self._main, target)
                if is_part(target):  # (it comes with an image, or with several)
                    button.setVisible(self._main is not None)
                    button.setEnabled(found is not None)
                    needs = next((THERE_FOR[place] for place in (target, target.partition(BETWEEN)[0]) if place in THERE_FOR), "an image")
                    button.setToolTip(f"Points at it in the main window: {target}" if found is not None else f"It is there for {needs}")
                    alive.append((button, target))
                    continue
                button.setVisible(found is not None)
                button.setEnabled(found is not None and found.isEnabled())
                # (a greyed menu command says in its status tip what it lacks)
                button.setToolTip(
                    f"Does it in the main window: {_target_words(target)}"
                    if button.isEnabled() or found is None
                    else found.statusTip() or found.toolTip()
                )
                alive.append((button, target))
            except RuntimeError:  # (its page was rebuilt)
                pass
        self._try_links = alive
