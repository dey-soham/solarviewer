"""
The window's sessions: File > Save session…, Open session… and Reopen last
session, and the session SolarViewer keeps by itself while it runs.

``core/session.py`` has what a session is, ``core/session_panes.py`` what it
keeps of a pane.
"""

import logging
import os
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

from PyQt5.QtCore import QObject, QSettings, QTimer, pyqtSignal
from PyQt5.QtWidgets import QApplication, QMessageBox

from ..processing.planes import plane_to_show
from ..tools.roi_stats import Region
from ..ui.background import Cancelled, one_wait, run_in_thread
from ..ui.busy import busy, is_busy, is_free
from ..ui.empty_canvas import LastSession, when
from ..ui.errors import IMAGE_NEEDED, ask, message_box
from ..ui.file_facts import by_name, facts_of, joined
from ..ui.messages import A_SESSION, KEEPING, clear_fault, fault, not_saved, toast
from ..ui.open_image import choose_session
from ..ui.recent_files import REOPEN_AT_START, ask_disk, forget_image, last_image_folder, remember_session
from ..ui.saving import ask_save_path, told_path
from ..utils.reasons import why_failed
from ..utils.saved_settings import saved
from ..utils.words import counted, files_not_opened
from ..version import __version__
from .compare import IMAGES, MAX_PANES
from .places import menu_path
from .session import (
    FORMAT,
    SUFFIX,
    VERSION,
    Files,
    SessionError,
    images_in,
    name_anew,
    pane_state,
    read_session,
    summary,
    write_session,
)
from .session_panes import open_as_kept, open_waiting, wait_for_server, without_fits

logger = logging.getLogger(__name__)

SESSION_FILTER = f"SolarViewer sessions (*{SUFFIX});;All files (*)"
# In the environment of a SolarViewer that was started again, by itself, with
# images open: they come back
STARTED_AGAIN = "SOLARVIEWER_STARTED_AGAIN"
# How often what is open is kept, if it changed; and how soon it is tried again
# where that came in the middle of something
KEEP_EVERY_MS, KEEP_SOON_MS = 60_000, 2_000
NAMED = 8  # how many of a session's files are named in a tooltip

# What 1.4 called the pages of the inspector, in the sessions it saved
PAGES_OF_14 = {"Statistics": "Measure", "Compare": IMAGES}

LAST_SESSION = "the last session"
SAID_IT_IS_KEPT = "startup/said_it_is_kept"
NO_LAST_SESSION = "There is no last session yet: it is kept when SolarViewer is closed with an image open"


def sessions_folder():
    """Where the sessions kept by themselves are, beside the logs and the
    crash reports (crash_handler)."""
    return Path.home() / ".solarviewer" / "sessions"


def _read(path, kept):
    """(the session in the file ``path``, its Files, looked for). One
    ``kept`` by SolarViewer itself names files by their whole paths alone.
    Reads disks, so on a thread."""
    session = read_session(path)
    files = Files(None if kept else os.path.dirname(os.path.abspath(path)))
    files.look_up(session)
    return session, files


def _told(path):
    """(how much the session in the file ``path`` has, that in the words of its
    picture, the names of its files, when it was written, its first image on this
    computer), or None if it cannot be read."""
    try:
        session, written = read_session(path), os.path.getmtime(path)
    except (SessionError, OSError):
        return None
    images = images_in(session)
    names = [os.path.basename(str(named.get("path", "")).rstrip("/")) for named in images]
    first = next((str(named.get("path", "")) for named in images if not named.get("server")), "")
    return summary(session), _what_it_is(session, images, names, first), names, written, first


def _what_it_is(session, images, names, first):
    """One image by its time and its frequency, or its name; several by how many
    they are, with the time of the first where there is room for it."""
    has = summary(session)
    if not images or len(session.get("tabs", [])) > 1:
        return has
    facts = facts_of(first) if first else by_name(str(images[0].get("path", "")))
    if len(images) > 1:
        return joined(has, facts.clock.removesuffix(" UTC"))
    return joined(facts.clock.removesuffix(" UTC"), facts.source) or names[0]  # (as on a tab)


class _Keeping(QObject):
    """Brings what came of keeping what is open from its thread to the window."""

    ended = pyqtSignal(str)  # why it could not be kept, "" when it was


class SessionsMixin:
    """Saves what is open in the window, and opens it again.

    Mixed into :class:`SolarRadioImageViewerApp`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``add_new_tab``, ``all_panes``, ``close_tab``, ``_name_of_figure``,
    ``remote_connection``, ``_restarting``, ``say_unopened``, ``tab_widget``, ``tabs``
    """

    kept_sessions = None  # what SolarViewer keeps by itself (KeptSessions)
    _keep_timer = None  # running from when the window is up
    _keeping = None  # tells what came of it (_Keeping)
    _kept = None  # what was kept last
    _not_kept = ""  # why it could not be, as the user was told
    _restoring = False  # a session is being opened: not all of it is there
    _before = None  # what was open before that
    _fetching = False  # the images of a session that waited for a server are
    _not_fetched = None  # the connection over which the user stopped that
    _session_path = None  # the session saved or opened last

    # ------------------------------------------------------------- the commands
    def save_session(self):
        """File > Save session…: what is open, to a file the user names; at first by when
        its images were taken, as figures are."""
        panes = [pane for pane in self.all_panes() if pane.current_image_data is not None]
        if not panes:
            self.statusBar().showMessage(IMAGE_NEEDED)
            return
        name = self._session_path or os.path.join(
            self._session_folder(), f"{self._name_of_figure(panes) or 'session'}{SUFFIX}")
        path, _ = ask_save_path(self, "Save session", name, SESSION_FILTER, SUFFIX)
        if not path:
            return
        files = Files(os.path.dirname(os.path.abspath(path)))
        self._end_glides()
        state = self.session_state(files)
        try:
            write_session(path, state)
        except OSError as e:
            not_saved(self, path, e, self.save_session)
            return
        self._session_path = path
        remember_session(path)
        toast(self, "Session saved", summary(state), path=path)
        if files.notes:
            self.say_unopened([(note, None) for note in files.notes], title="Not everything is in the session")

    def _end_glides(self):
        """No pane is on its way to a view: a session has where they are going to."""
        for pane in self.all_panes():
            pane.end_glide()

    def _session_folder(self):
        """Where a session is saved, unless the user says otherwise: beside
        the image shown."""
        pane = self.tab_widget.currentWidget()
        return pane.source_folder() if pane is not None and pane.imagename else last_image_folder()

    def choose_session(self):
        """File > Open session…"""
        path = choose_session(self, self._session_path or self._session_folder())
        if path:
            self.open_session(path)

    def open_session(self, path, refused=None):
        """Open the session in the file ``path``. Returns whether it is open,
        None if the user cancelled. Of one of several files ``refused`` takes
        why there is nothing to open."""
        name = os.path.basename(path)
        try:
            opened = self._open_kept_as(name, path, kept=False)
        except SessionError as e:
            forget_image(path)
            if refused is None:
                fault(self, str(e), link=("Open another…", self.choose_session), about=A_SESSION)
            else:
                refused.append((str(e), None))
            return False
        if opened:
            self._session_path = path
            remember_session(path)
            clear_fault(self, A_SESSION)
        return opened

    def reopen_last_session(self):
        """File > Reopen last session: what was open when SolarViewer was last
        closed, or when it was cut short."""
        self.reopen_session(next(iter(self.kept_sessions.to_reopen()), None))

    def reopen_session(self, path):
        """Open one of those that SolarViewer kept (``KeptSessions``)."""
        if path is None:
            self.statusBar().showMessage(NO_LAST_SESSION)
            return False
        try:
            opened = self._open_kept_as(LAST_SESSION, path, kept=True)
        except SessionError as e:
            logger.warning(f"The session kept in {path}: {e}")
            fault(self, str(e), about=A_SESSION)
            opened = False
        if opened:
            self.kept_sessions.taken(path)
            self.refresh_welcome()
            clear_fault(self, A_SESSION)
        return opened

    def say_it_is_kept(self):
        """Before the user closes the window with images open, the first time:
        that they are kept, and what brings them back. Whether to go on."""
        settings = QSettings("SolarViewer", "SolarViewer")
        if (
            not self._anything_open() or saved(SAID_IT_IS_KEPT, False) or saved(REOPEN_AT_START, False)
            or QApplication.instance().isSavingSession()  # (one logs out: nobody would answer)
        ):
            return True
        settings.setValue(SAID_IT_IS_KEPT, True)
        return ask(
            self, "Close SolarViewer?",
            "Your tabs and images are kept. The start page offers them the next time, and "
            f"{menu_path('reopen session')} brings them back.",
            "Close", "Keep it open", harmless=True,
        )

    def refresh_welcome(self):
        """What the welcome pages list has changed."""
        for pane in self.all_panes():
            pane.empty_canvas.refresh()

    def sessions_offered(self):
        """What was open last, for the welcome page, but for what is open
        again."""
        kept = self.kept_sessions
        paths = [path for path in kept.to_reopen() if path not in kept.open_again]
        told = ask_disk(_told, paths)
        offered = []
        for path in paths:
            if told.get(path) is None:
                continue
            has, line, names, written, first = told[path]
            if path in kept.cut_short:
                text, line = "Restore what was open", f"After a crash · {has}"
                tip = "SolarViewer did not get to closing. What was open then, or a minute before:"
            else:
                text, tip = "Last session", "What was open when SolarViewer was last closed:"
            listed = [*names[:NAMED], f"and {len(names) - NAMED} more"] if len(names) > NAMED + 1 else names
            offered.append(LastSession(
                str(path), text, line, f"{when(written)} {time.strftime('%H:%M', time.localtime(written))}",
                "\n".join([tip, *listed]), first))
        return offered

    def offer_sessions(self):
        """The commands of the File menu that have what they need."""
        any_image = any(pane.current_image_data is not None for pane in self.all_panes())
        some_last = self.kept_sessions.any_to_reopen()
        for action, offered, why in (
            (self.save_session_act, any_image, IMAGE_NEEDED),
            (self.reopen_session_act, some_last, NO_LAST_SESSION),
        ):
            action.setEnabled(offered)
            action.setStatusTip(self._session_tips[action] if offered else why)
            action.setToolTip("" if offered else why)

    # --------------------------------------------------------------- saving
    def session_state(self, files):
        """What is open in the window, as a session names files (``files``), or
        None if no image is."""
        tabs, active = [], 0
        for index, page in enumerate(self.tabs):
            tab = self._tab_state(page, self.tab_widget.tabBar().given_name(index), files)
            if tab is None:
                continue
            if page is self.tab_widget.currentPage():
                active = len(tabs)
            tabs.append(tab)
        if not tabs:
            return None
        return {
            "format": FORMAT,
            "version": VERSION,
            "saved_by": f"SolarViewer {__version__}",
            "saved": datetime.now().isoformat(timespec="seconds"),
            "active_tab": active,
            "tabs": tabs,
        }

    def _tab_state(self, page, name, files):
        panes = [pane and self._pane_state(pane, files) for pane in page.slots]
        if not any(panes):
            return None
        return {
            "name": name,  # (as the user calls it, else "")
            "layout": page.layout_size,
            "active_pane": page.slots.index(page.active_pane),
            "axes": page.full_axes,
            "colorbar": page.colorbar,
            "linked_by": dict(page.sync.on),
            "inspector": page.inspector_tabs.tabText(page.inspector_tabs.currentIndex()),
            "playing": page.player.state(files),
            "panes": panes,
        }

    @staticmethod
    def _pane_state(pane, files):
        if pane.state_before is not None:
            return pane.state_before
        if pane.session_waiting is not None:
            return name_anew(pane.session_waiting, pane.session_files, files)
        if pane.current_image_data is None:
            return None
        image = pane._server_image
        if image is not None:
            named = {"server": image.account, "path": image.path}
        else:
            named = files.name(pane.image_on_screen()[0])
        if pane.passing is not None:  # (one that is played is not the pane's own)
            from .unopened import GoneOver

            pane = GoneOver(pane)
        return {"file": named, **pane_state(pane, files)}

    # -------------------------------------------------------------- opening
    def open_side_by_side(self, pane, images, rule=None):
        """Open ``images``, [(path, the range it is to be in, or None)], in the
        panes of a new tab, each shown as ``pane`` shows its own, but by itself
        where that is in a composite. ``rule``: how the ranges were found (a
        pane's range_rule), None if they were set by hand. Returns their page, None if
        none opened."""
        files = Files()
        state, states = self._pane_state(pane, files), []
        state.pop("composite", None)
        state = without_fits(state)
        for path, span in images:
            own = {"file": files.name(path)}
            if span is not None:
                own["display"] = {**state["display"], "range": list(span), "range_rule": rule}
            if "plane" in state:  # (of a cube with other planes it is the first)
                planes, number = plane_to_show(path, state["plane"]["number"], state["plane"]["of"])
                own["plane"] = {"number": number, "of": len(planes)}
            states.append({**state, **own})
        return self.show_side_by_side(states, files)

    def show_side_by_side(self, states, files):
        """Open the images of ``states``, a pane's entry in a session each, beside one
        another in a new tab. Returns its page, None if none opened."""
        session = {"tabs": [{"layout": len(states), "active_pane": 0, "panes": states}]}
        self._restoring, self._before = True, self.session_state(Files())
        try:
            opened = self._restore(session, files, False, f"{len(states)} images")
        finally:
            self._restoring, self._before = False, None
        if not opened:
            return None
        page = self.tab_widget.currentPage()
        page.sync_all()  # (one of another size opened whole)
        if len(page.panes) == len(states):
            self.statusBar().showMessage(f"{len(states)} images side by side")
        return page

    def _open_kept_as(self, name, path, kept):
        """Open the session in the file ``path``, called ``name``, where the
        user says to, if images are open. Whether it is, None if they
        cancelled. Raises SessionError."""
        try:
            session, files = run_in_thread(self, f"Opening {name}…", _read, str(path), kept)
        except Cancelled:
            return None
        here = True
        if self._anything_open():
            here = self._ask_open_here(name, session)
            if here is None:
                return None
        self._restoring, self._before = True, self.session_state(Files())
        try:
            return self._restore(session, files, here, name)
        finally:
            self._restoring, self._before = False, None

    def _anything_open(self):
        """Whether a pane has an image, or waits for one of a server."""
        return any(pane.imagename or pane.session_waiting for pane in self.all_panes())

    def _ask_open_here(self, name, session):
        """Whether the ``session`` takes the place of what is open (True), or
        comes in tabs of its own (False); None for neither."""
        box = message_box(
            self, QMessageBox.Question, f"Open {name}?",
            f"It has {summary(session)}. What is open now stays, unless you replace it.",
            buttons=QMessageBox.NoButton,
        )
        beside = box.addButton("Open in new tabs", QMessageBox.AcceptRole)
        here = box.addButton("Replace what is open", QMessageBox.ActionRole)
        stop = box.addButton("Cancel", QMessageBox.RejectRole)
        stop.setObjectName("GhostButton")
        box.setDefaultButton(beside)
        box.setEscapeButton(stop)
        box.exec_()
        box.deleteLater()  # (it would stay with the window, unseen)
        return {here: True, beside: False}.get(box.clickedButton())

    def _restore(self, session, files, here, name):
        """Open the tabs of ``session``: the one in front first, each image
        drawn once, behind what is shown until its tab is whole. What was open
        is closed once the first is there, if ``here``. Returns whether
        anything opened, None if the user cancelled before that: then what
        was open is as it was."""
        refused = []  # why each image that did not open did not, and its details
        tabs = {}  # the tab's place in the session -> (its state, its panes that can open, by slot)
        for place, tab in enumerate(session["tabs"]):
            panes = {}
            for slot, state in enumerate(tab["panes"]):
                named = state and state.get("file")
                if not named or not named.get("path"):
                    continue
                if slot >= MAX_PANES:  # (written into the file by hand)
                    name_of_it = os.path.basename(named["path"])
                    refused.append((f"{name_of_it} is not opened: a tab has room for {MAX_PANES} images.", None))
                elif "server" in named or files.is_there(files.find(named)):
                    panes[slot] = state
                else:
                    refused.append((f"{told_path(files.find(named))} is not there any more.", None))
            if panes:
                tabs[place] = tab, panes
        front = session.get("active_tab", 0)
        order = sorted(tabs, key=lambda place: (place != front, place))
        total = sum("server" not in state["file"] for _tab, panes in tabs.values() for state in panes.values())
        before = list(self.tabs) if here or not self._anything_open() else []
        pages, done, cancelled = {}, 0, False  # place -> page

        with busy(f"Opening {name}…", self), one_wait(self) as work:
            for place in order:
                tab, states = tabs[place]
                page, panes = self._page_for(tab, states, self._place_for(place, pages))
                for slot in sorted(states, key=lambda slot: (slot != tab.get("active_pane"), slot)):
                    if cancelled:
                        break
                    done += "server" not in states[slot]["file"]
                    cancelled = not self._open_pane(panes[slot], states[slot], files, refused, work, (done, total))
                if cancelled and not pages:  # (nothing that was open is closed yet)
                    self.close_tab(self.tabs.index(page))
                    break
                if self._finish_page(page, tab, panes, files):
                    if not pages:
                        self.tab_widget.setCurrentWidget(page)
                        for old in before:
                            self.close_tab(self.tabs.index(old))
                    pages[place] = page
                if cancelled:
                    break
        if pages:
            self._give_image_the_keyboard()
        self._say_restored(name, session, refused, files, pages, cancelled)
        self._not_fetched = None
        self.open_waiting_images()
        return True if pages else None if cancelled else False

    def _give_image_the_keyboard(self):
        """As after an image is opened: Space, the arrows and the letters are
        for the one shown."""
        pane = self.tab_widget.currentWidget()
        if pane.current_image_data is not None:
            pane.canvas.setFocus()

    def _place_for(self, place, pages):
        """Where among the tabs the session's tab ``place`` goes: beside those
        of its ``pages`` that are open."""
        after = [p for p in pages if p < place]
        if after:
            return self.tabs.index(pages[max(after)]) + 1
        return self.tabs.index(pages[min(pages)]) if pages else len(self.tabs)

    def _page_for(self, tab, states, place):
        """A new page for ``tab``, behind the one shown, and its panes for
        ``states``, by their slots, still empty."""
        page = self.add_new_tab("Tab", place=place).page
        panes = page.arrange(tab.get("layout"), list(states), tab.get("axes"), tab.get("colorbar"))
        for slot, pane in panes.items():
            pane.linked = False  # (until all are there: no pane follows one that opens)
            if "server" not in states[slot]["file"]:
                pane.prepare_unseen()
        # As large as it will be seen: its images are drawn for that size
        page.setGeometry(self.tab_widget.currentPage().geometry())
        page.lay_out()
        return page, panes

    def _open_pane(self, pane, state, files, refused, work, position):
        """Open ``state``'s image in ``pane``. False if the user cancelled. One
        that does not open leaves its pane empty."""
        named = state["file"]
        if "server" in named:
            wait_for_server(pane, state, files)
            return True
        path = files.find(named)
        pane.batch_position = position if position[1] > 1 else None
        pane.batch_refused = refused
        try:
            work.part(pane.load_label(path), position[0] - 1, position[1])
            if open_as_kept(pane, state, path, files) is None:
                return False
            if pane.current_image_data is not None:
                pane._scan_directory_files(rescan_only=True)
        except Cancelled:
            return False
        except Exception as e:
            # (something in a file changed by hand, say: the other images open)
            name = os.path.basename(path)
            logger.exception(f"{name} could not be shown as the session has it")
            refused.append((f"{name} could not be shown as the session has it: {why_failed(e)}", traceback.format_exc()))
            pane.current_image_data = None
        finally:
            pane.batch_position = pane.batch_refused = None
        return True

    def _finish_page(self, page, tab, panes, files):
        """``page`` has the images it will have: the rest of ``tab``. False if
        there is none, and then the page is gone."""
        there = {
            slot: pane for slot, pane in panes.items()
            if pane.current_image_data is not None or pane.session_waiting is not None
        }
        if not there:
            self.close_tab(self.tabs.index(page))
            return False
        for slot, pane in panes.items():
            if slot not in there:
                page.remove_pane(pane)
        active = there.get(tab.get("active_pane")) or next(iter(there.values()))
        page.set_active_pane(active)
        name = tab.get("name")
        self.tab_widget.tabBar().rename(self.tabs.index(page), name if isinstance(name, str) else "")
        shown = tab.get("inspector")
        page.show_page(PAGES_OF_14.get(shown, shown))
        # The panes follow each other from here on
        ways = tab.get("linked_by") or {}
        page.sync.on.update({way: bool(ways[way]) for way in page.sync.on if way in ways})
        for slot, pane in there.items():
            pane.linked = tab["panes"][slot].get("linked", True) is not False
        page.sync.on["range"] |= active.linked and active.range_locked  # (one switch: a page of 1.4 had two)
        for pane in there.values():
            if pane.linked:
                pane.take_range_switch()
        try:
            page.player.restore(tab.get("playing") or {}, files)
        except Exception:  # (written by hand, perhaps)
            logger.warning("How the images of a tab are played could not be read", exc_info=True)
            files.notes.append(f"How the images of {active.shown_name()} are played could not be read.")
        self._renew_region_keys(page)
        page.refresh_sync()
        page.update_title()
        return True

    @staticmethod
    def _renew_region_keys(page):
        """The regions of the ``page`` get keys no region has yet; those that
        were the same in several panes still are."""
        keys = {}
        for pane in page.panes:
            for region in pane.regions:
                if region.key not in keys:
                    keys[region.key] = Region(region.shape, region.corners).key
                region.key = keys[region.key]
            pane.fits.take_keys(keys)

    def _say_restored(self, name, session, refused, files, pages, cancelled):
        """What came of opening ``session``, in the status bar; what did not
        open, in the banner."""
        total = len(images_in(session))
        opened = [pane for page in pages.values() for pane in page.panes]
        shown = sum(pane.current_image_data is not None for pane in opened)
        waiting = [pane.session_waiting["file"]["server"] for pane in opened if pane.session_waiting]
        if cancelled and not pages:
            self.statusBar().showMessage("Stopped: what was open stays as it was")
            return
        if cancelled:
            said = f"Stopped: {shown} of {total} images opened"
        elif not total:
            said = f"There are no images in {name}"
        else:
            what = "Last session" if name == LAST_SESSION else name
            said = f"{what}: {f'{shown:,} of ' if refused else ''}{counted(total if refused else shown, 'image')} opened"
        if waiting:
            of, connection = ", ".join(sorted(set(waiting))), self.remote_connection
            one = len(waiting) == 1
            if connection is not None and connection.is_connected() and of == connection.connection_info:
                said += f" · {'1 comes' if one else f'{len(waiting)} come'} from {of}"  # (at once)
            else:
                said += f" · {'1 waits' if one else f'{len(waiting)} wait'} for a connection to {of}"
        self.statusBar().showMessage(said)
        self._say_what_is_not_as_it_was(refused, files, total)

    def _say_what_is_not_as_it_was(self, refused, files, total):
        """Why each of ``refused`` did not open, of ``total`` images, and what of
        the others is not as it was."""
        # (once: the images that wait for a server are of the same files)
        notes, files.notes = files.notes, []
        if refused or notes:
            title = None  # (as for files that do not open)
            if not refused:
                title = "Not everything is as it was saved"
            elif total > 1:
                title = files_not_opened(len(refused), total, "images")
            self.say_unopened(refused + [(note, None) for note in notes], total, title)

    # ------------------------------------------------------- a server's images
    def open_waiting_images(self, only=None):
        """Open the images of a session that wait for the server connected to
        now, once nothing else is being opened: that of the pane ``only``, or
        all, unless the user has cancelled that. One that could not be fetched
        waits for "Fetch it", or for another connection."""
        connection = self.remote_connection
        if connection is None or not connection.is_connected() or self._fetching:
            return  # (it is told of the connection more than once)
        if only is None and connection is self._not_fetched:
            return
        if not is_free():
            QTimer.singleShot(100, lambda: self.open_waiting_images(only))
            return
        over = connection, connection.made
        waiting = [
            pane for pane in self.all_panes()
            if (pane is only or (only is None and pane.session_tried != over)) and pane.session_waiting is not None
            and pane.session_waiting["file"]["server"] == connection.connection_info
        ]
        if not waiting:
            return
        self._fetching = True
        try:
            # (busy: what is dropped, or sent by a tool, while they are fetched opens after them)
            with busy(f"Opening the images on {connection.connection_info}…", self):
                for pane in waiting:
                    files, pane.session_tried = pane.session_files, over
                    if open_waiting(pane, connection) is None:
                        self._not_fetched = connection
                        return  # (cancelled: the others wait on)
                    if pane is self.tab_widget.currentWidget():
                        self._give_image_the_keyboard()
                    self._say_what_is_not_as_it_was([], files, 1)
        finally:
            self._fetching = False

    # ------------------------------------------------- the one kept by itself
    def start_keeping_session(self):
        """From now on (the window is up) what is open is kept: every minute,
        if it changed, and when SolarViewer is closed."""
        self._keeping = _Keeping()
        self._keeping.ended.connect(self._session_kept)
        self._keep_timer = QTimer(self, singleShot=True)
        self._keep_timer.timeout.connect(self._keep_session)
        self._keep_timer.start(KEEP_EVERY_MS)

    def _keep_session(self):
        """Keep what is open, on a thread, if it is not as it was kept last."""
        # While an image loads, or a session opens, what is there is neither
        # what was open nor what will be
        between = self._restoring or is_busy()
        self._keep_timer.start(KEEP_SOON_MS if between else KEEP_EVERY_MS)
        if between:
            return
        state = self.session_state(Files())
        now = state and (state["active_tab"], state["tabs"])
        if state is None or now == self._kept:
            return
        self._kept = now
        keep, keeping = self.kept_sessions.keep, self._keeping  # (there till the thread is done, the window may not be)

        def write():
            try:
                keep(state)
            except SessionError as e:
                logger.warning(f"What is open could not be kept: {e}")
                keeping.ended.emit(str(e))
            else:
                keeping.ended.emit("")

        threading.Thread(target=write, name="keep-session", daemon=True).start()

    def _session_kept(self, why_not):
        """What is open was kept, or could not be: then it is tried again at
        the next minute, and said once."""
        if why_not:
            self._kept = None
            if why_not != self._not_kept:
                fault(self, "What is open is not being kept for the next start", why_not, about=KEEPING)
        else:
            clear_fault(self, KEEPING)
        self._not_kept = why_not

    def close_session(self):
        """SolarViewer closes: what is open is the last session; or, closed
        while a session opens, what was open before (with nothing, the last
        one stays)."""
        if self._keep_timer is None:
            return
        self._keep_timer.stop()
        try:
            self._end_glides()
            state = self._before if self._restoring else self.session_state(Files())
            self.kept_sessions.close(state)
        except Exception:
            logger.warning("The last session could not be kept", exc_info=True)
            return
        if self._restarting and state is not None:
            os.environ[STARTED_AGAIN] = "1"

    def reopen_at_start(self, paths):
        """What was open last, if SolarViewer was started again by itself; or
        if the user wants to start with it, unless this one is started with
        ``paths``. Not if one was cut short since: something in it may be why
        (the welcome page offers it). Whether it was reopened."""
        again = os.environ.pop(STARTED_AGAIN, None) is not None
        wanted = not paths and saved(REOPEN_AT_START, False)
        last, offered = self.kept_sessions.last, self.kept_sessions.to_reopen()
        if (again and last in offered) or (wanted and offered[:1] == [last]):
            return bool(self.reopen_session(last))
        return False
