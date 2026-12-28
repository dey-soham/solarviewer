"""
"Try it": links in a window beside the main window that do what the main
window has (the tutorial's, and What's new's).
"""

import re

from PyQt5.QtWidgets import QAbstractButton, QAction, QSizePolicy

from ..ui.widgets import link_button

ARROW = "→"  # between a menu and what is in it: "Image → Fit 2D Gaussian"
_CACHE_SIZE = re.compile(r" \([\d.,]+ ?[KMGT]?i?B\)(?=…$)")
_ALIASES = {"Switch to dark mode": "Switch to light mode"}


def action_name(action):
    """``action``'s text as it is written about: no mnemonic, no changing
    parts (the cache's size; the theme's name; a connection)."""
    text = _CACHE_SIZE.sub("", action.text().replace("&", ""))
    if text.startswith("Connected: "):
        return "Connect…"
    return _ALIASES.get(text, text)


def find_action(window, path):
    """The QAction at menu ``path`` ("Image → Fit 2D Gaussian") of
    ``window``'s menu bar, hidden or not, or None."""
    if window is None or not hasattr(window, "menuBar"):
        return None
    names = [name.strip() for name in path.split(ARROW)]
    actions = window.menuBar().actions()
    for depth, name in enumerate(names):
        found = next((a for a in actions if not a.isSeparator() and action_name(a) == name), None)
        if found is None:
            return None
        if depth == len(names) - 1:
            return found
        if found.menu() is None:
            return None
        actions = found.menu().actions()
    return None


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
    "button": "the {} button of the inspector",
    "switch": "the {} switch of the inspector",
    "tool": "the {} button under the image",
}


def find_target(window, target):
    """The QAction or button ``target`` names, or None: a menu path, or one of
    _PLACES with its name."""
    return find_button(window, target[1]) if isinstance(target, tuple) else find_action(window, target)


def _target_words(target):
    if isinstance(target, tuple):
        kind, name = target
        return _PLACES[kind].format(name.lower() if kind == "button" else name)
    return target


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
