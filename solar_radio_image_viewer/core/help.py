"""
The Help menu's windows: About, the tutorial, the keyboard shortcuts and
checking for updates.
"""

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QKeySequence

from ..dialogs import AboutDialog, ShortcutsDialog, UpdateDialog
from ..dialogs.whats_new import WhatsNewDialog
from ..ui.messages import notice_of


class HelpMixin:
    """Shows the Help menu's windows, and the first steps on the window itself.

    Mixed into :class:`SolarRadioImageViewerApp`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_commands``, ``_open_dialogs``, ``connect_remote_act``, ``menuBar``,
    ``refresh_welcome``, ``theme_action``, ``update_btn``
    """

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
        if dialog.isMinimized():
            dialog.showNormal()
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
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

    first_steps = None  # the cards that are on the window (ui/first_steps.py)

    def show_first_steps(self, *_checked):
        """Cards on this window itself that show its main things, one after the other;
        asked for again, from the first one."""
        from ..ui.first_steps import FirstSteps

        if self.first_steps is not None:
            self.first_steps.end()
        notice_of(self).hide()  # (what offered them)
        self.first_steps = FirstSteps(self)
        self.first_steps.ended.connect(self._first_steps_over)

    def _first_steps_over(self):
        self.first_steps = None

    def show_whats_new(self):
        """What is new in this version, beside this window."""
        self._show_one(WhatsNewDialog)
        self.refresh_welcome()  # (which points to it till it has been opened)

    def show_keyboard_shortcuts(self):
        """The keys of the image and of the menus, with what they do."""
        self._show_one(ShortcutsDialog, lambda: ShortcutsDialog(self._shortcut_columns(), self))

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

    # Keys and mouse gestures of the image, which no menu shows. Handled by
    # handle_view_key (R, 1, +, -, arrows, the tools' keys), the regions'
    # keys (roi_stats.py _on_region_key), the annotations' (annotations.py
    # _annot_key), the ruler's and the profile's (measuring.py
    # _on_measure_key), keyPressEvent below (Space, Enter, Esc), the file
    # navigation shortcuts ([ ] { }), the overview's (ui/picture_grid.py) and
    # the window's tab keys (menus.py _create_tab_keys); keep this list in step
    # with them.
    VIEW_KEYS = [
        ("R", "Reset the view"),
        ("1", "Zoom to 1° × 1°"),
        ("C", "Composite of several images; with one, the image alone or the composite again"),
        ("D", "Difference from the image before (or the one shown last), or the image itself"),
        ("+  or  =", "Zoom in"),
        ("-", "Zoom out"),
        ("Arrow keys", "Move the view; while the whole image is shown, Left and Right go to the one before and after"),
        ("Enter", "Redraw the image"),
    ]

    TOOL_KEYS = [
        ("H", "Move tool"),
        ("B", "Region tool, for a rectangle"),
        ("E", "Region tool, for an ellipse"),
        ("L", "Ruler tool (measure a distance)"),
        ("P", "Profile tool (the values along a line)"),
        ("A", "Annotate tool (text, arrows and shapes on the image)"),
        ("Delete  or  Backspace", "Delete what is selected: a region, a measured line, annotations"),
        ("Enter", "Change the selected annotation"),
        ("Arrow keys", "With the tool that drew it, move what is selected by one pixel; with Shift by ten"),
        (
            "Esc",
            "Stop the images that play; leave a text field (the keys above then work again); drop what is "
            "being drawn, or end the tool; with the Move tool, deselect",
        ),
    ]

    FILE_KEYS = [
        ("Space", "Play the images of the folder, or the cube, or stop"),
        ("[  or  ]", "Previous / next file in the folder"),
        ("{  or  }", "First / last file in the folder"),
        ("Ctrl+V", "Open the copied file, or the path copied as text"),
        ("Ctrl+Tab  or  Ctrl+Shift+Tab", "Next / previous tab"),
        ("Ctrl+PgDown  or  Ctrl+PgUp", "Next / previous tab"),
    ]

    OVERVIEW_KEYS = [
        ("Arrow keys  or  Home, End, Page", "Go from picture to picture; with Shift, select them on the way"),
        ("Scroll", "Go through the pictures; in a table the way it is longer, with Shift the other way"),
        ("Enter  or  Double-click", "Show that image"),
        ("Esc", "Go back to the image it was opened from"),
        ("Ctrl+Space  or  Ctrl+Click", "Select one more, or one less"),
        ("Ctrl+A  or  Drag", "Select all of them, or those the box touches"),
        ("Ctrl+C", "Copy the names of the selected images"),
        ("Ctrl+Scroll", "Larger or smaller pictures"),
    ]

    IMAGE_KEYS = VIEW_KEYS + TOOL_KEYS + FILE_KEYS

    MOUSE_GESTURES = [
        ("Scroll  or  Pinch", "Zoom about the pointer (View > Scroll to zoom turns this off)"),
        ("Middle-drag", "Move the picture (left-drag too, with the Move tool)"),
        ("Right-drag", "Zoom to the box drawn"),
        ("Double-click", "Zoom in (with the Move tool); Shift: zoom out. On an annotation, change it"),
        ("Shift+Drag", "A square or a circle; a level or upright line; 15° steps when turning"),
        ("Shift+Click", "Select one annotation more, or one less"),
        ("Right-click", "What can be done at that spot, or with the region or the annotation there"),
    ]

    TIMELINE_GESTURES = [
        ("Click  or  Drag", "Go to that image; the images pass while it is dragged"),
        ("Scroll", "Step from image to image"),
        ("Shift+Drag", "Mark a part to play alone; a double-click takes the marking away"),
    ]

    def _shortcut_columns(self):
        """What the shortcuts window shows: the keys and gestures of the
        image, then those of the menus, read from the menus themselves."""
        return [
            [
                ("Moving in the image", self.VIEW_KEYS),
                ("Tools", self.TOOL_KEYS),
                ("Files and tabs", self.FILE_KEYS),
                ("In the overview", self.OVERVIEW_KEYS),
                ("With the mouse", self.MOUSE_GESTURES),
                ("With the mouse on the timeline", self.TIMELINE_GESTURES),
            ],
            self._menu_shortcuts(),
        ]

    def _menu_shortcuts(self):
        """(title, [(keys, what it does, more)]) for each menu with actions
        that have a shortcut; ``more`` is the action's status tip."""
        # (their text changes with the theme, and with the connection)
        named = {
            self.theme_action: "Switch between dark and light theme",
            self.connect_remote_act: "Connect…",
        }

        def rows_of(menu, prefix=""):
            rows = []
            for action in menu.actions():
                text = prefix + named.get(action, action.text().replace("&", ""))
                if action.menu() is not None:
                    # e.g. "AIA presets: 171 Å"
                    rows += rows_of(action.menu(), f"{text}: ")
                elif action.shortcuts():
                    keys = "  or  ".join(
                        k.toString(QKeySequence.NativeText) for k in action.shortcuts()
                    )
                    # (a greyed command's status tip says what it lacks)
                    tip = self._commands[action][1] if action in self._commands else action.statusTip()
                    rows.append((keys, text, tip))
            return rows

        menus = [
            (top.text().replace("&", "") + " menu", rows_of(top.menu()))
            for top in self.menuBar().actions()
            if top.menu() is not None
        ]
        return [(title, rows) for title, rows in menus if rows]
