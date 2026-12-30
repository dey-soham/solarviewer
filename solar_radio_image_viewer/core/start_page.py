"""
The page a pane shows before an image: what one can start with.
"""

import logging
import os
from pathlib import Path

from PyQt5.QtWidgets import QMenu

from ..dialogs import whats_new
from ..processing.example_data import FREQUENCIES, example_folder, is_of_example, make_example
from ..ui.background import Cancelled, run_in_thread
from ..ui.empty_canvas import EmptyCanvas, Recent, Small, Start, about_file, picture_of
from ..ui.file_facts import facts_of, folder_text, joined
from ..ui.messages import THE_IMAGE, fault, toast
from ..ui.recent_files import remember_image
from ..ui.saving import not_written
from .places import COMMANDS
from .session import SUFFIX, SessionError, images_in, read_session, summary

logger = logging.getLogger(__name__)

SENTENCE = (
    "Look at images of the Sun at radio and other wavelengths, measure them, "
    "and go through a burst in time and frequency."
)


def _about(path):
    """What the page says of the recent file ``path``, a saved session among them.
    (On a thread.)"""
    if not path.endswith(SUFFIX):
        return about_file(path)
    name, folder = os.path.basename(path)[: -len(SUFFIX)], folder_text(path)
    try:
        session = read_session(path)
    except SessionError as e:  # (opening it says so)
        logger.info(f"The session {path}: {e}")
        return Recent(name, "Session", folder, icon="app-window")
    first = next((str(image.get("path", "")) for image in images_in(session) if not image.get("server")), "")
    picture = picture_of(first) if first else None
    return Recent(name, joined("Session", summary(session)), folder, picture, "app-window", first)


def images_elsewhere(window, but=()):
    """(path, what it is) of each image that is open in a pane, not one of those in
    ``but``, and not of a server's. Of a folder of which those have none the image
    nearest in time to theirs is meant, and there is one of each kind."""
    seen = {pane.source_path() for pane in but if pane.imagename}
    folders = {os.path.dirname(path) for path in seen}
    for pane in window.all_panes() if hasattr(window, "all_panes") else ():
        path = pane.source_path() if pane.imagename else None
        if not path or path in seen or pane._is_remote_mode:
            continue
        seen.add(path)
        facts, folder = facts_of(path), os.path.dirname(path)
        if folders and facts.clock and facts.source and folder not in folders:
            words = f"{facts.source}, nearest in time"
            if (folder, words) not in seen:
                seen.add((folder, words))
                yield path, words
        else:
            yield path, joined(facts.clock, facts.source) or os.path.basename(path)


class StartPageMixin:
    """Builds the page before an image.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.
    """

    def create_empty_canvas(self):
        """What the canvas shows before an image: the start page. Returns the
        widget."""
        self.empty_canvas = EmptyCanvas(
            self._starts,
            "Or drop a file or a folder anywhere",
            title="SolarViewer",
            sentence=SENTENCE,
            about=_about,
            sessions=lambda: self.window().sessions_offered() if hasattr(self.window(), "sessions_offered") else (),
            helps=self._helps,
            small=self._one_thing,
            paste_keys="Ctrl+V",
        )
        self.empty_canvas.pathRequested.connect(lambda path: self.open_path(path, chosen=True))
        self.empty_canvas.sessionRequested.connect(lambda path: self.window().reopen_session(Path(path)))
        self.empty_canvas.allRecentRequested.connect(self._show_recent_menu)
        self.empty_canvas.pasteRequested.connect(lambda: self.window().paste_path())
        return self.empty_canvas

    def _starts(self):
        """The ways in (the page's cards)."""
        window, server = self.window(), self._connected_to()
        starts = [Start(
            "folder-open", "Open…", "Images, CASA images and dynamic spectra", self.select_file_or_directory, "Ctrl+O")]
        if not hasattr(window, "choose_session"):
            return starts  # (not in the application's window: only that)
        return [
            *starts,
            Start("server", f"Open from {server.partition('@')[2]}…" if server else COMMANDS["connect"].name,
                  f"{server.partition('@')[2]} is connected" if server else "Over SSH, without copying them first",
                  window.open_from_server, "Ctrl+Shift+R"),
            Start("cloud-download", "Get data…", "Images and spectra from public archives",
                  self._choose_data),
            Start("images", "Try an example", "Images of a made-up burst, and its spectrum",
                  self.open_example),
        ]

    def _helps(self):
        """The words under the recent files."""
        window = self.window()
        if not hasattr(window, "choose_session"):
            return []
        news = f"What's new in {whats_new.VERSION}" if whats_new.unread() else "What's new"
        old = Start("", "Where is it now?", "Where what you know from an earlier version is now, by its old name",
                    window.show_where_is_it)
        return [
            Start("", "First steps", "Cards on the window itself show the main things, one after the other",
                  window.show_first_steps),
            Start("", "Keyboard shortcuts", "Every key and mouse gesture, with a field to find one (F1)",
                  window.show_keyboard_shortcuts),
            Start("", news, "The main new things, and where they are", window.show_whats_new),
            *[old] * whats_new.used_before(),
        ]

    def _connected_to(self):
        """The server the window is connected to, "" if to none."""
        connection = getattr(self.window(), "remote_connection", None)
        return connection.connection_info if connection is not None and connection.is_connected() else ""

    def _one_thing(self):
        """What the pane shows in place of the page: how to get the image it waits
        for, or, as one of several, how to put an image here. None: the page."""
        window, waiting, page = self.window(), self.session_waiting, getattr(self, "page", None)
        among_others = page is not None and page.layout_size > 1
        if self.no_image is not None:
            thing = self._its_image(among_others)
        elif waiting is not None:  # (an image of a session, on a server)
            its, name = waiting["file"]["server"], os.path.basename(waiting["file"]["path"])
            if self._connected_to() == its:  # (it did not come: the user cancelled, or it could not be had)
                start = Start("", "Fetch it", f"Get it from {its}", lambda: window.open_waiting_images(self))
                thing = Small("server", name, f"It is on {its}, and has not been fetched.", start)
            else:
                start = Start("", "Connect…", f"Connect to {its}", lambda: window.show_remote_connection_dialog(its))
                thing = Small("server", name, f"It is on {its}, and opens once SolarViewer is connected to it.", start)
        elif among_others:
            start = Start("", "Open…", "An image to show here", self.select_file_or_directory, "Ctrl+O")
            thing = Small(
                "image", "No image here yet", "", start, "or drop an image here", tuple(self._images_elsewhere()))
        else:
            return None
        return thing._replace(among_others=among_others)

    def _its_image(self, among_others):
        """What the pane says of the image it was to show (its ``no_image``)."""
        path, why, advice = self.no_image
        name = os.path.basename(path.rstrip("/"))
        if not why:
            return Small("image", name, "Loading…")
        links = [Start("", "Another file…", "Open another one", self.select_file_or_directory, "Ctrl+O")]
        if not among_others:
            links.append(Start("", "Start page", "All ways to begin, and the recent files", lambda: self.await_image(None)))
        again = Start("", "Try again", "It may be there now, or whole", self.try_again)
        return Small("circle-alert", name, why, again, more=advice, links=tuple(links))

    def _images_elsewhere(self):
        return images_elsewhere(self.window(), (self,))

    def _choose_data(self):
        """Which data to get: images, or dynamic spectra."""
        window, menu = self.window(), QMenu(self)
        menu.addAction(COMMANDS["download images"].name, window.launch_data_downloader_gui)
        menu.addAction(COMMANDS["download spectra"].name, window.launch_radio_data_downloader_gui)
        self.empty_canvas.open_menu(menu)
        menu.deleteLater()

    def open_example(self):
        """Open the example at the image in which its burst begins, in a new tab if one
        of the user's own is open here. It is made the first time. Its spectrum is
        among the recent files from then on."""
        try:
            example = run_in_thread(self, "Making the example…", make_example)
        except Cancelled:
            return
        except OSError as e:
            fault(self, "The example could not be made", not_written(e.filename or example_folder(), e), about=THE_IMAGE)
            return
        remember_image(example.spectrum)
        window = self.window()
        if self.imagename and not is_of_example(self.source_path()):
            opened = window.open_path(example.first, new_tab=True)
        else:
            opened = self.open_path(example.first)
        if opened and getattr(window, "first_steps", None) is None:
            self._offer_first_steps(
                window, f"A made-up burst: {example.images} images, {FREQUENCIES[0]:.0f} to {FREQUENCIES[-1]:.0f} MHz")

    def _offer_first_steps(self, window, text):
        """Say ``text`` of the example with the way to the first steps. It stays while the
        example is on the screen: there is much else to look at first."""
        if not hasattr(window, "show_first_steps"):
            toast(self, text, tone="info")
            return
        notice = toast(self, text, link=("First steps", window.show_first_steps), tone="info", stays=True)

        def follow():
            pane, still = window.tab_widget.currentWidget(), notice.text.fullText() == text and not notice.isHidden()
            if still and pane is not None and is_of_example(pane.source_path()):
                return
            window.pane_changed.disconnect(follow)
            if still:  # (else it says something else by now)
                notice.hide()

        window.pane_changed.connect(follow)

    def open_example_spectrum(self):
        """The dynamic spectrum of the burst whose images are open, in its viewer."""
        self.open_path(make_example().spectrum)

    def _show_recent_menu(self):
        """File > Open recent, at the page's button for it."""
        menu = getattr(self.window(), "recent_menu", None)
        if menu is not None:
            self.empty_canvas.open_menu(menu)
