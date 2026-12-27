"""
"Try it": links in a window beside the main window that do what the main
window has (the tutorial's, and What's new's).
"""

from PyQt5.QtWidgets import QAbstractButton, QSizePolicy

from ..core.places import BETWEEN, COMMANDS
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
    # The tab's own controls, wherever they are shown (the inspector of a
    # page of several images is the page's, not the tab's, as is the bar
    # under the image)
    owned = [value for value in vars(tab).values() if isinstance(value, QAbstractButton)]
    for place in (tab, getattr(tab, "canvas_bar", None)):
        owned += place.findChildren(QAbstractButton) if place is not None else []
    return next((button for button in owned if name in (button.accessibleName(), button.text())), None)


# A target that is no menu command: what it is, and where
_PLACES = {
    "button": "the {} button of the inspector",
    "switch": "the {} switch of the inspector",
    "tool": "the {} tool beside the image",
}


def find_target(window, target):
    """The QAction or button ``target`` names, or None: a command (see
    find_action), or one of _PLACES with its name."""
    return find_button(window, target[1]) if isinstance(target, tuple) else find_action(window, target)


def _target_words(target):
    if isinstance(target, tuple):
        kind, name = target
        return _PLACES[kind].format(name.lower() if kind == "button" else name)
    return COMMANDS[target].place if target in COMMANDS else target


class TryIt:
    """The links of a window: ``_main`` is the main window (or None), and
    ``_try_links`` those there are, as (button, target)."""

    def _try_button(self, target, text="Try it"):
        button = link_button(text, lambda: self.run(target))
        button.setAutoDefault(False)  # (Enter in a search field is not a click)
        button.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self._try_links.append((button, target))
        return button

    def run(self, target):
        """Do ``target`` in the main window: trigger its menu action, or
        click its button."""
        found = find_target(self._main, target)
        if found is None or not found.isEnabled():
            self.refresh_try_links()
            return False
        if isinstance(found, QAbstractButton):
            found.click()
        else:
            found.trigger()
        return True

    def refresh_try_links(self):
        """Each Try it link shown only if the main window has its command
        (and it is visible), greyed while that is disabled, with the reason."""
        alive = []
        for button, target in self._try_links:
            try:
                found = find_target(self._main, target)
                hidden = found is None or (not isinstance(found, QAbstractButton) and not found.isVisible())
                button.setVisible(not hidden)
                button.setEnabled(not hidden and found.isEnabled())
                # (a greyed menu command says in its status tip what it lacks)
                button.setToolTip(
                    f"Does it in the main window: {_target_words(target)}"
                    if button.isEnabled() or hidden
                    else found.statusTip() or found.toolTip()
                )
                alive.append((button, target))
            except RuntimeError:  # (its page was rebuilt)
                pass
        self._try_links = alive
