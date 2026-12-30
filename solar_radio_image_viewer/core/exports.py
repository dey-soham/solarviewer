"""
Saving what the current tab shows: its figure, its image as a FITS file or a
CASA image, or the part of it in a region. (Its regions: region_commands.py.)

The image is saved as it is shown: its file, or the copy of it in K or in
Solar XY (tools/converted_view.py), with every Stokes plane it has. Only the
helioprojective FITS is of the product shown alone. Of a cube that is all its
planes, but for what is of one sky frame made from another: the plane shown,
which a command of its own saves alone too.
Of a difference (core/difference.py) it is what is on screen, all its pixels.
The dialogs start where something was saved last, or beside the file the user
opened: a figure with a name that says when and at what frequency it was taken,
an image with one made from that of its file.

An image is written on a thread beside the window (ui/beside.py), which can be used
meanwhile and may show another one by the end: what is to be known of it is asked
for before that begins.
"""

import logging
import os
import re
import shutil
import threading
import time
import traceback
from contextlib import contextmanager
from typing import NamedTuple

from PyQt5.QtWidgets import QFileDialog

from ..processing import figure_files
from ..processing.casa_tasks import HPC_MODULE, CasaTask, write_sub_image
from ..processing.fits_io import image_stem, is_casa_image, is_fits, named_as_fits, readable_image_path, repacking
from ..processing.image_parts import cut_region, write_plane, write_shown
from ..processing.maps import convert_unit
from ..processing.region_files import casa_line
from ..processing.stokes import get_available_stokes, product_title, unit_name, uses_rms
from ..processing.temp_files import folder_beside, remove_abandoned, session_folder, size_of
from ..processing.workers import reason
from ..tools.converted_view import copies_stay
from ..ui.background import Cancelled, on_thread, run_in_background, run_in_thread, wait_for
from ..ui.beside import Beside, going_on
from ..ui.busy import asking
from ..ui.errors import ask, say_image_needed, say_region_needed
from ..ui.messages import NOT_SAVED, SAVING, THE_IMAGE, fault, toast
from ..ui.product_names import product_name, product_words
from ..ui.saving import (
    ELSEWHERE,
    ask_another_name,
    could_not_save,
    may_replace,
    remember_folder,
    save_folder,
    telling_name,
)
from ..ui.work_window import WorkWindow
from ..utils.reasons import because, clause, lost
from ..utils.sizes import progress_text
from ..utils.whole_files import full_disk_told

logger = logging.getLogger(__name__)

FITS_MODULE = "solar_radio_image_viewer.processing.fits_io"
COPY_CHUNK = 1024 * 1024


class FileKind(NamedTuple):
    """A kind of file to save."""

    name: str  # in the dialog's list of kinds
    extensions: tuple  # a name typed without one of them gets the first


FITS = FileKind("FITS files", (".fits", ".fit", ".fts", ".fits.gz"))
CASA_IMAGE = FileKind("CASA images", (".image", ".im"))


def figure_kinds(first):
    """The kinds of files a figure is saved as, ``first`` ("PNG"...) at first."""
    kinds = sorted(figure_files.KINDS, key=lambda kind: kind != first)
    return [FileKind(f"{kind} files", figure_files.KINDS[kind]) for kind in kinds]


# What the sky frame or unit an image is converted to adds to its name, and what it is called
CONVERTED = {"solar": "_hpc", "radec": "_radec", "k": "_TB", "jy": "_flux"}
IN_WORDS = {"solar": "Solar XY", "radec": "RA/Dec", "k": "K", "jy": "Jy/beam"}


class Of(NamedTuple):
    """The image that is saved, as it was when that began."""

    name: str  # what the window calls it
    files: tuple  # those that are read for it


def _of(tab):
    return Of(tab.shown_name(), tuple(filter(None, (tab.imagename, tab.source_path()))))


class _Stopped(Exception):
    """A copy on a thread was cancelled."""


def _name(path):
    return os.path.basename(path.rstrip("/"))


def _partial(path):
    """Where an export of ``path`` is written until it is complete: in a new
    folder beside it, so the name is nobody else's and moving it into place
    is a rename. A cancelled or failed export leaves what was at ``path``
    alone, and :func:`_discard` removes the folder."""
    path = os.path.abspath(path)
    try:
        folder = folder_beside(path)
    except OSError as e:  # (it names the folder that could not be made)
        raise OSError(e.errno, e.strerror, os.path.dirname(path)) from e
    threading.Thread(target=remove_abandoned, args=(path,), daemon=True).start()
    return os.path.join(folder, _name(path))


def _discard(partial):
    """Remove the folder of ``partial`` and what is left in it."""
    shutil.rmtree(os.path.dirname(partial), ignore_errors=True)


def _put_in_place(parent, partial, path):
    """The finished export ``partial`` takes the place of what is at ``path``.

    Renames only, once the wait is over, so that no Cancel can land between
    them. An old CASA image is deleted after that, which on a slow disk takes a
    while."""
    if not (os.path.isdir(partial) or os.path.isdir(path)):
        os.replace(partial, path)
        return
    old = None
    if os.path.lexists(path):
        old = _partial(path)
        os.replace(path, old)
    try:
        os.replace(partial, path)
    except OSError:
        if old is not None:
            os.replace(old, path)
            _discard(old)
        raise
    if old is not None:
        try:
            run_in_thread(parent, f"Removing the old {_name(path)}…", _discard, old)
        except Cancelled:
            pass  # the export is done; the old image goes on being deleted


def _copy_file(source, partial, stop):
    """Copy the FITS file ``source``, with its times, stopping between chunks
    once ``stop`` is set."""
    with repacking(source, partial) as (reader, writer):
        while chunk := reader.read(COPY_CHUNK):
            if stop.is_set():
                raise _Stopped()
            writer.write(chunk)
    shutil.copystat(source, partial)


def _copy_image(source, partial, stop):
    """Copy the CASA image ``source``, stopping between files once ``stop``
    is set."""

    def copy(src, dst):
        if stop.is_set():
            raise _Stopped()
        shutil.copy2(src, dst)

    shutil.copytree(source, partial, copy_function=copy)


def _stoppable(parent, label, path, job, source):
    """``job(source, partial, stop)`` copies ``source`` on a thread, as the export
    of ``path``, then it goes in place. Cancel sets ``stop`` for it to end early. It
    may run on for a while with nobody waiting, so it then removes what it
    wrote, unless it was done by the time Cancel came."""
    same = path.lower().endswith(".gz") == source.lower().endswith(".gz")
    whole = size_of(source) if same else 0  # (how much of it there is packed, or unpacked, nobody knows)
    partial = _partial(path)
    stop = threading.Event()
    ended = threading.Event()

    def run():
        try:
            job(source, partial, stop)
        finally:
            ended.set()
            if stop.is_set():
                _discard(partial)

    def so_far():
        done = min(size_of(partial), whole) if os.path.lexists(partial) else 0
        words = progress_text(done, whole) if whole else ""
        return label, 1000 * done // (whole or 1), 1000 if whole else 0, words  # (bytes are too many for a bar)

    still_writing = False
    try:
        with full_disk_told(path):
            wait_for(parent, label, on_thread(run), so_far=so_far)
            _put_in_place(parent, partial, path)
    except Cancelled:
        stop.set()
        still_writing = not ended.is_set()
        raise
    finally:
        if not still_writing:
            _discard(partial)


def wait_for_task(parent, label, job):
    """Run the :class:`CasaTask` ``job``, waited for on a thread; returns its
    result. Cancel ends its process."""
    try:
        return run_in_thread(parent, label, job.run)
    except BaseException:
        job.stop()
        raise


@contextmanager
def _written(parent, path):
    """Where to write the export of ``path``; it goes in place once written."""
    partial = _partial(path)
    try:
        with full_disk_told(path):
            yield partial
            _put_in_place(parent, partial, path)
    finally:
        _discard(partial)


def _casa_export(parent, label, task, output_arg, output, module="casatasks", **kwargs):
    """The CASA ``task``, or that function of ``module``, writes ``output``,
    named by its argument ``output_arg``."""
    with _written(parent, output) as partial:
        kwargs[output_arg] = partial
        wait_for_task(parent, label, CasaTask(task, None, kwargs, module))


def _reproject(parent, label, task, source, output, **kwargs):
    """The function ``task`` of coordinates.helioprojective writes ``output``."""
    kwargs.update(
        input_fits_file=os.path.abspath(source),
        output_fits_file=os.path.abspath(output),
        overwrite=True,
    )
    wait_for_task(parent, label, CasaTask(task, None, kwargs, HPC_MODULE))


def facts_of(pane, converted=IN_WORDS):
    """What the title of ``pane`` says of its image, one by one: when it was
    taken, its frequency or what took it, its Stokes product... and what it is
    ``converted`` to, in words, or as the names of files have it."""
    if hasattr(pane, "facts"):  # (an image that is open in no pane)
        return pane.facts()
    if pane.shown_composite() is not None:
        return [*pane.plot_title.split(" · "), "composite"]
    facts = [*pane.plot_title.split(" · "), product_title(pane.stokes_combo.currentText())]
    facts += [converted[to].strip("_") for to in pane.converted_to() if to]
    return [fact for fact in facts if fact]


def _is_box(region):
    """Whether ``region`` (a pane's, None: only its ROI) is an upright box."""
    return region is None or (region.shape == "rect" and not region.angle)


def _casa_region(tab):
    """The region of ``tab`` for CASA's tasks, in the pixels of the image shown."""
    from .region_commands import region_image, spec_of

    region = tab.selected_region
    if _is_box(region):  # (all the pixels between those measured, at a lower resolution too)
        xlow, xhigh, ylow, yhigh = tab.roi_at_full_resolution()
        return f"box[[{xlow}pix, {ylow}pix], [{xhigh - 1}pix, {yhigh - 1}pix]]"
    return casa_line(spec_of(region)._replace(name=""), region_image(tab), "pixels")


def _one_plane(tab):
    """Whether an export of the image ``tab`` shows holds but what is shown,
    a difference or the plane of a cube: of one converted to another sky frame
    there is no more."""
    return tab.compared is not None or (tab.plane_count > 1 and tab.converted_to()[0] is not None)


def _export_name(tab, frame, unit, alone):
    """The name, without extension, of ``tab``'s image converted to the sky
    ``frame`` and the ``unit`` (None: as in its file). ``alone``: of what is
    shown of it, a difference or the plane of a cube, which it names."""
    part = tab.shown_suffix() if alone else ""
    return image_stem(tab.source_path()) + part + CONVERTED.get(frame, "") + CONVERTED.get(unit, "")


def _product_suffix(tab):
    """What the name of a file of the product shown alone gets: "_V"."""
    product = tab.stokes_combo.currentText().replace("/", "_")
    return f"_{product}" if product != "I" else ""


def _has_other_planes(tab):
    """Whether ``tab``'s image has more Stokes planes than the one shown."""
    return len(get_available_stokes(tab.imagename)) > 1


def _all_planes(tab, alone):
    """What to say of an export of ``tab``'s image with all its Stokes planes,
    and of a cube all planes (or ``alone`` the one shown), if that is more
    than the user sees, or less than the file has or than a composite shows."""
    if tab.compared is not None:
        what = f"{product_words(tab.stokes_combo.currentText())}, {tab.difference_title()}"
        return f"It is the {tab.difference_name()} shown: {what}."
    more = ["all the Stokes planes"] if _has_other_planes(tab) else []
    if tab.plane_count > 1 and not alone:
        more.insert(0, f"all {tab.plane_count:,} channels of the cube")
    composite = tab.shown_composite() is not None
    return " ".join(
        ([f"It is the image of the tab, {tab.own_name()}, without the others of its composite."] if composite else [])
        + ([f"It is of {tab.plane_shown().label} alone, not of the whole cube."] if alone else [])
        + ([f"It holds {' and '.join(more)}, not only what is shown."] if more else [])
    )


def _of_all(title, tab, alone):
    """The ``title`` of the dialog that asks where to save an export of
    ``tab``'s image: it says so when that is of all planes of a cube."""
    return title if alone or tab.plane_count < 2 else f"{title}: all {tab.plane_count:,} channels of the cube"


def _export_failed(parent, of, path, error, again, begun):
    """Say in the window ``parent`` that ``path``, ``of`` an image, could not be
    saved (called while handling ``error``). ``again()``, if it is there still, saves
    it elsewhere. ``begun``: see ``fault``."""
    logger.error(f"{path} could not be saved", exc_info=error)
    what, why, link = f"{_name(path)} could not be saved", reason(error), again and (ELSEWHERE, again)
    away = next(filter(None, (lost(image, of.name) for image in of.files)), "")
    if away:
        why, link = away, None
    elif isinstance(error, OSError) and error.filename not in of.files:  # (where it saves, not what it reads)
        what, why = could_not_save(path, error)
    if isinstance(parent, WorkWindow):  # (one goes on from there)
        parent.fail(because(what, clause(why)), link)
    else:
        fault(parent, what, why, link, detail=traceback.format_exc(), about=SAVING, begun=begun)


class ExportsMixin:
    """Save what the current tab shows, in various formats.

    Mixed into :class:`SolarRadioImageViewerApp`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``statusBar``, ``tab_widget``
    """

    def _tab_to_export(self):
        """The current tab, or None if it has no image, having said so."""
        tab = self.tab_widget.currentWidget()
        if tab is None or tab.current_image_data is None or not tab.imagename:
            say_image_needed(self)
            return None
        return tab

    def _still_in_file(self, tab, frame=None):
        """Whether the file still holds what ``tab`` shows, which is saved from there (in
        the sky ``frame``, where that is not the one shown). If it was written again since,
        the user is told so, and can have it read again to see what would be saved."""
        path = tab.written_again(frame)
        if path is None:
            return True
        if ask(
            self,
            f"Read {tab.shown_name(path)} again?",
            "It was written again after it was opened, and no longer holds what is on the screen. "
            "What is saved comes from the file: look at it first, then save it.",
            "Read again",
            loses=False,
        ):
            tab.reload_image()
        return False

    @staticmethod
    def finish_drawing(tab):
        """Have the panes of ``tab``'s page that have an image drawn as their controls
        are, in the view they are going to: what is copied or saved is neither what was
        there before nor on its way. pane -> (row, column) of them."""
        panes = {pane: place for pane, place in tab.page.places().items() if pane.current_image_data is not None}
        for pane in panes:
            pane.end_glide()
            stepped = pane._gamma_debounce_timer.isActive()  # (gamma's slider, by a key or a click beside its knob)
            if stepped or pane._plot_pending() and not pane._plot_put_off():
                pane._gamma_debounce_timer.stop()
                pane.plot_from_controls()
        return panes

    def _drawn_panes(self, tab):
        """The panes of ``tab``'s page that have an image, once ``finish_drawing`` has
        been at them. None, having said so, while that of ``tab`` is yet to be drawn."""
        panes = self.finish_drawing(tab)
        if tab.image_plot is None:
            self.statusBar().showMessage("The image is being drawn: try again in a moment", 8000)
            return None
        return {pane: place for pane, place in panes.items() if pane.image_plot is not None}

    def _tab_with_region(self):
        """The current tab, or None if no region is drawn on it, having said so."""
        tab = self._tab_to_export()
        if tab is not None and not tab.current_roi:
            say_region_needed(self)
            return None
        return tab

    def _ask_where(self, *asked, **more):
        """The path alone of ``ask_where_and_how``."""
        return self.ask_where_and_how(*asked, **more)[0]

    def ask_where_and_how(self, tab, title, name, *kinds, also=(), parent=None):
        """Ask where to save an export of ``tab``'s image: as ``name`` where
        something was saved last, or beside its file if nothing was, unless the
        user says otherwise. Returns the path and which of ``kinds`` was chosen,
        or (None, None). A name without an extension of ``kinds`` (or ``also``),
        or with the one proposed when another kind was chosen, gets that of the
        kind chosen; any other says itself which it is. One that cannot be is
        asked for again. ``parent`` is the window that asks, if it is not this
        one."""
        parent = parent or self
        filters = [f"{kind.name} ({' '.join(f'*{e}' for e in kind.extensions)})" for kind in kinds]
        start, proposed = os.path.join(save_folder(tab.source_folder()), name), os.path.splitext(name)[1]
        while True:
            with asking():
                path, chosen = QFileDialog.getSaveFileName(parent, title, start, ";;".join([*filters, "All files (*)"]))
            if not path:
                return None, None
            remember_folder(path)
            start = typed = path
            how = next(
                (kind for kind, text in zip(kinds, filters) if text == chosen),
                next((kind for kind in kinds if f"*{kind.extensions[0]}" in chosen), kinds[0]),
            )
            if proposed and how is not kinds[0] and proposed not in how.extensions and path.endswith(proposed):
                path = path[: -len(proposed)]  # (another kind was chosen, and the name left as it was)
            elif not path.lower().endswith(how.extensions):
                how = next((kind for kind in kinds if path.lower().endswith(kind.extensions)), how)
            if not path.lower().endswith((*also, *(e for kind in kinds for e in kind.extensions))):
                # (not by os.path.splitext: a name may have dots, sun_110.74MHz)
                path += how.extensions[0]
            taken, why = "", "What is saved cannot take its place."
            if os.path.realpath(path) == os.path.realpath(tab.source_path()):
                taken = f"{_name(path)} is the image itself"
            elif os.path.isdir(path) and not is_casa_image(path):
                taken = f"There is a folder called {_name(path)}"
            elif any(one.path == path for one in going_on(self)):  # (it is not there yet: nobody else asks)
                taken, why = f"{_name(path)} is being saved", "Take another name, or wait until that is done."
            if taken:
                if not ask_another_name(parent, taken, why):
                    return None, None
            # The dialog has asked about a file of the name typed, not about a
            # CASA image, which is a folder
            elif not os.path.lexists(path) or (path == typed and not os.path.isdir(path)) or may_replace(parent, path):
                return path, how

    def _save_beside(self, tab, path, again, what, write, *notes, frame=None):
        """``write()``, run on a thread, writes ``path`` of ``tab``'s image: say then that
        this, ``what``, is saved, with the ``notes``, or that it is not and why. ``again()``
        saves it elsewhere, as long as the image is there. Not so if the file it is read from
        (for that sky ``frame``) was written again while the user was asked where. What the
        banner says meanwhile of another one that was not saved stays: this does not put it right."""
        if not self._still_in_file(tab, frame):
            return
        of, name, release, begun = _of(tab), _name(path), copies_stay(), time.monotonic()

        def ended(future):
            release()
            there = self.tab_widget.currentWidget() is tab and _of(tab) == of
            with self._saving_of(of, path, again if there else None, begun=begun):
                future.result()
                self._saved(what, path, *notes, begun=begun)

        Beside(self, f"Saving {name}…", f"{name} is being saved", write, ended, path)

    def _saving(self, tab, path, again, parent=None):
        """While ``path``, of ``tab``'s image, is saved: say so, in the window
        ``parent`` that saves it, if that fails (``again()`` saves it elsewhere),
        or is stopped."""
        return self._saving_of(_of(tab), path, again, parent)

    @contextmanager
    def _saving_of(self, of, path, again, parent=None, begun=None):
        """The same of an image that need not be on the screen any more (``Of``), whose
        saving has ``begun`` then, beside the window."""
        try:
            yield
        except Cancelled:
            if isinstance(parent, WorkWindow):
                parent.stopped(NOT_SAVED)
            else:
                self.statusBar().showMessage(NOT_SAVED, 8000)
        except Exception as e:
            _export_failed(parent or self, of, path, e, again, begun)

    def _saved(self, what, path, *notes, begun=None):
        """Say that ``what`` is saved, and what the user may not expect of it."""
        logger.info(f"{what} saved to {path}")
        toast(self, f"{what} saved", *notes, path=path, begun=begun)

    def _image_area(self):
        """Where on the window the image is that was saved; all of them while there are
        several side by side: one is narrower than what is said there. Not where one of
        them shows All images: what is said would lie over the buttons at its foot."""
        tab = self.tab_widget.currentWidget()
        if tab is not None and tab.page.layout_size > 1 and not any(pane.overview_open() for pane in tab.page.panes):
            return self.activity_area()
        return getattr(tab, "_canvas_stack", None) or self

    # ------------------------------------------------------------ the figure
    def export_data(self):
        """File > Save figure…: the plot as a picture, for a paper, a slide or
        as it is on the screen; of the images chosen in the overview, while it
        is there."""
        tab = self._tab_to_export()
        panes = self._drawn_panes(tab) if tab is not None else None
        if panes is None:
            return
        if tab.selected_in_overview():
            self.export_selection(tab)
        else:
            self._ask_for_figure(tab, panes)

    def _ask_for_figure(self, pane, places, chosen=None):
        from ..dialogs.export_figure import ExportFigureDialog

        dialog = ExportFigureDialog(self, pane, places, self._save_figure, chosen)
        dialog.exec_()
        dialog.deleteLater()

    def export_selection(self, tab):
        """The same of the images selected in the overview of ``tab``."""
        why = tab.why_no_figure()
        if why:
            self.statusBar().showMessage(why, 8000)
            return
        tab.page.player.stop()
        try:
            images, cells, left_out = tab.read_selected()
        except Cancelled:
            return
        if not images:
            detail = "\n".join(f"{one.path}: {one.left_out}" for one in left_out)
            fault(self, "None of the images chosen can be shown", detail=detail, about=THE_IMAGE)
            return
        if len(images) == 1:
            self._ask_for_figure(images[0], {images[0]: (0, 0)})
            return
        from ..dialogs.export_selection import OfChosen

        self._ask_for_figure(tab, self._drawn_panes(tab), OfChosen(images, cells, left_out))

    def _name_of_figure(self, panes):
        """When what is on it was taken, and at which frequency; of an image that is not
        told by these from the others of its folder also what that is: the parts of the
        second, or the name of its file. "" if that is not known."""
        tab, facts = panes[0], [facts_of(pane, CONVERTED) for pane in panes]
        line, path = tab.timeline, tab.source_path()
        digits = line.strip.track.decimals
        clock = line.clock_of(path)
        if len(panes) == 1 and digits and clock:  # (a title has a tenth at most)
            facts = [[re.sub(rf"(?<=\d ){clock[:8]}(\.\d+)?(?= UTC)", clock, fact) for fact in facts[0]]]
        name = telling_name(facts, to_the_second=not digits)
        if name and len(panes) == 1 and line.own_part(path):
            name += f" {image_stem(path)}"
        return name

    def _save_figure(self, dialog):
        """Save the figure drawn in the window ``dialog``: asks for the file,
        whose name says of which kind it is. Whether it is saved."""
        from ..dialogs.figure_window import write_page

        panes, choices = list(dialog.panes()), dialog.choices
        tab = panes[0]
        name = self._name_of_figure(panes)
        if not name:  # (when it was taken is not known)
            name = _export_name(tab, *tab.converted_to(), alone=True)
            name += "_composite" if tab.shown_composite() is not None else _product_suffix(tab)
            if len(panes) > 1:
                name += f"_{len(panes)}_images"
        kinds = figure_kinds(choices.kind)
        path = self._ask_where(
            tab,
            "Save figure",
            name + kinds[0].extensions[0],
            *kinds,
            also=tuple(end for ends in figure_files.ALSO.values() for end in ends),
            parent=dialog,
        )
        if path is None:
            return False
        with self._saving(tab, path, dialog.go, parent=dialog):
            with _written(dialog, path) as partial:
                write_page(dialog, path, partial)
            self._saved("Figure", path)
            return True
        return False

    # ------------------------------------------------------------- the image
    def export_as_fits(self):
        """File > Save image data > FITS…: the image as it is shown."""
        tab = self._tab_to_export()
        if tab is None or not self._still_in_file(tab):
            return
        alone = _one_plane(tab)
        name = _export_name(tab, *tab.converted_to(), alone)
        if tab.compared is not None:
            name += _product_suffix(tab)
        elif is_fits(tab.source_path()) and tab.imagename == tab.source_path():
            name += "_copy"  # (its own name is taken)
        path = self._ask_where(tab, _of_all("Save image data as FITS", tab, alone), f"{name}.fits", FITS)
        if path is None:
            return
        self._save_beside(tab, path, self.export_as_fits, "FITS file", self._writes_fits(tab, path), _all_planes(tab, alone))

    def _writes_fits(self, tab, path):
        """What writes ``tab``'s image as it is shown now, all of it, as the FITS file
        ``path``."""
        name, image = tab.shown_name(), tab.imagename
        if tab.compared is not None:
            write_difference = tab.writes_difference()

            def write():
                with _written(self, path) as partial:
                    write_difference(partial)

            return write
        if is_casa_image(image):
            image = os.path.abspath(image)
            return lambda: _casa_export(
                self, f"Saving {name} as FITS…", "export_casa_image", "fits_path", path, FITS_MODULE, path=image
            )
        return lambda: _stoppable(self, f"Copying {name}…", path, _copy_file, image)

    def export_as_casa_image(self):
        """File > Save image data > CASA image…: the image in the unit it is
        shown in. In RA/Dec: CASA has no Solar X/Y for images, and would take
        an image in it to be near RA 0, Dec 0. A difference shown in Solar X/Y
        is turned to it, as an image that is in Solar X/Y is."""
        tab = self._tab_to_export()
        if tab is None or not self._still_in_file(tab, "radec"):
            return
        frame, unit = tab.converted_to()
        difference = tab.compared is not None
        in_solar = tab._view_kind()[0] == "solar"
        from_solar = tab.native_view[0] == "solar" or (difference and in_solar)
        alone = _one_plane(tab) and (from_solar or difference)  # (else it is made from the file)
        name = _export_name(tab, "radec" if tab.native_view[0] == "solar" else None, unit, alone)
        if difference:
            name += _product_suffix(tab)
        elif is_casa_image(tab.source_path()) and unit is None and not from_solar:
            name += "_copy"  # (its own name is taken)
        path = self._ask_where(tab, _of_all("Save image data as a CASA image", tab, alone), f"{name}.image", CASA_IMAGE)
        if path is None:
            return
        note = ""
        if in_solar:
            note = "It is in RA/Dec: a CASA image cannot be in Solar XY."
        name, of_its_file, shown_in = tab.shown_name(), tab.source_path(), tab.makes_file()

        def write():
            with session_folder("export") as folder:
                source, label = shown_in(folder), f"Saving {name} as a CASA image"
                converted = os.path.join(folder, "converted.fits")
                if from_solar and in_solar:
                    label_1 = f"Reprojecting {name} to RA/Dec (step 1 of 2)…"
                    _reproject(self, label_1, "convert_hpc_to_radec", source, converted)
                    source, label = converted, f"{label} (step 2 of 2)"
                elif frame == "solar":
                    # The file is in RA/Dec: not there and back again
                    source = of_its_file
                    if unit is not None:
                        label_1, to = f"Converting {name} (step 1 of 2)…", "K" if unit == "k" else "Jy/beam"
                        run_in_background(self, label_1, convert_unit, source, converted, to)
                        source, label = converted, f"{label} (step 2 of 2)"
                if is_casa_image(source):
                    _stoppable(self, f"Copying {name}…", path, _copy_image, source)
                else:
                    fits = os.path.abspath(readable_image_path(source))
                    _casa_export(self, f"{label}…", "importfits", "imagename", path, fitsimage=fits, overwrite=True)

        self._save_beside(
            tab, path, self.export_as_casa_image, "CASA image", write, note, _all_planes(tab, alone), frame="radec"
        )

    def export_plane(self):
        """File > Save image data > This channel of the cube…: the one shown,
        alone, in the unit it is shown in."""
        tab = self._tab_to_export()
        if tab is None or not self._still_in_file(tab):
            return
        if _one_plane(tab):  # (there is no more: a CASA image cannot be in Solar X/Y)
            self.export_as_fits()
            return
        name = _export_name(tab, None, tab.converted_to()[1], alone=True)
        path, how = self.ask_where_and_how(tab, "Save this channel of the cube", f"{name}.fits", FITS, CASA_IMAGE)
        if path is None:
            return
        label, image, number, own_name = f"Saving {_name(path)}", tab.imagename, tab.plane, tab.shown_name()

        def write():
            if how is CASA_IMAGE:
                with session_folder("export") as folder:
                    plane = os.path.join(folder, "plane.fits")
                    run_in_background(self, f"{label} (step 1 of 2)…", write_plane, image, plane, number, own_name)
                    label_2 = f"{label} (step 2 of 2)…"
                    _casa_export(self, label_2, "importfits", "imagename", path, fitsimage=plane, overwrite=True)
            else:
                with _written(self, path) as partial:
                    run_in_background(self, f"{label}…", write_plane, image, partial, number, own_name)

        stokes = " with all its Stokes planes" if _has_other_planes(tab) else ""
        note = f"It is {tab.plane_shown().label}{stokes}, not the whole cube."
        self._save_beside(tab, path, self.export_plane, how.name[:-1], write, note)

    def save_tb_map_as_fits(self):
        """File > Save image data > FITS in K…: the image in brightness
        temperature, whether it is shown so or not."""
        tab = self._tab_to_export()
        if tab is None:
            return
        frame, unit = tab.converted_to()
        shown = tab._view_kind()[1]
        if shown is None:
            unit = f"is in {unit_name(tab._current_bunit)}" if tab._current_bunit else "names no unit"
            toast(self, "Only an image in Jy/beam can be converted to K", f"This one {unit}.", tone="warning")
            return
        if not self._still_in_file(tab):
            return
        if why := tab.why_not_in("k"):
            toast(self, "The image cannot be saved in K", why, tone="warning")
            return
        alone = _one_plane(tab)
        name = _export_name(tab, frame, "k" if tab.native_view[1] != "k" else None, alone)
        if is_fits(tab.source_path()) and tab.imagename == tab.source_path() and shown == "k":
            name += "_copy"
        title = _of_all("Save image data as FITS in K", tab, alone)
        path = self._ask_where(tab, title, f"{name}.fits", FITS)
        if path is None:
            return
        if shown == "k":
            write = self._writes_fits(tab, path)
        else:
            label, image = f"Converting {tab.shown_name()} to K…", tab.imagename
            whole = tab.source_path() if alone else None  # (one factor for the planes of a cube)

            def write():
                with _written(self, path) as partial:
                    run_in_background(self, label, convert_unit, image, partial, "K", whole)

        self._save_beside(tab, path, self.save_tb_map_as_fits, "FITS file in K", write, _all_planes(tab, alone))

    def export_as_hpc_fits(self):
        """File > Save image data > FITS in Solar XY…: the Stokes product shown,
        in Solar X/Y whether it is shown so or not."""
        tab = self._tab_to_export()
        if tab is None or not self._still_in_file(tab, "solar"):
            return
        if why := tab.why_not_in("solar"):
            toast(self, "The image cannot be saved in Solar XY", why, tone="warning")
            return
        product = tab.stokes_combo.currentText()
        name = _export_name(
            tab, "solar" if tab.native_view[0] != "solar" else None, tab.converted_to()[1], alone=True
        )
        if product != "I" or tab.native_view[0] == "solar":
            name += f"_{product.replace('/', '_')}"
        path = self._ask_where(tab, "Save image data as FITS in Solar XY", f"{name}.fits", FITS)
        if path is None:
            return
        # A ratio, or the angle, as it is on screen
        threshold, sun_radius, rms_box = tab._loaded_threshold, tab.sun_limit(), tab.noise_box_in_full()
        cube, image, own_name = tab.plane_count > 1 and not _one_plane(tab), tab.imagename, tab.shown_name()
        if tab._view_kind()[0] == "solar":
            job = write_shown, product, threshold, rms_box, sun_radius, tab.plane if cube else 0

            def write_in(partial):
                function, *how = job
                run_in_background(self, f"Saving {_name(path)}…", function, image, partial, *how)
        elif tab.converted_to()[0] == "radec" and not uses_rms(product):
            # The file is in Solar X/Y: not there and back again (but for a
            # ratio, which counts in the noise of a box in what is shown)
            write_in = self._writes_from_file(tab, product)
        else:
            more = dict(
                Stokes=product,
                thres=threshold,
                rms_box=rms_box,
                sun_radius_arcmin=sun_radius,
                plane=tab.plane if cube else None,
                original=own_name,
            )

            def write_in(partial):
                _reproject(self, f"Reprojecting {own_name} to Solar XY…", "convert_and_save_hpc", image, partial, **more)

        def write():
            with _written(self, path) as partial:
                write_in(partial)

        others = [
            *(["channels of the cube"] if tab.plane_count > 1 else []),
            *(["Stokes planes"] if _has_other_planes(tab) else []),
        ]
        shown = ", ".join(filter(None, [product_name(product), tab.plane_shown().label]))
        note = f"It holds what is shown ({shown}), not the other {' and '.join(others)}." if others else ""
        self._save_beside(tab, path, self.export_as_hpc_fits, "FITS file in Solar XY", write, note, frame="solar")

    def _writes_from_file(self, tab, product):
        """What writes the ``product`` of the file ``tab`` shows a view of, in the unit it
        is shown in now, to the FITS file it is given: its pixels are the file's."""
        source, unit = tab.source_path(), tab.converted_to()[1]
        label, plane = f"Saving {tab.shown_name()}", tab.plane
        whole = source if tab.plane_count > 1 else None  # (one factor for the planes of a cube)

        def write_in(path):
            def write_product(label, to):
                run_in_background(self, label, write_shown, source, to, product, 0, (0, 1, 0, 1), 0, plane)

            if unit is None:
                write_product(f"{label}…", path)
                return
            with session_folder("export") as folder:
                in_file = os.path.join(folder, "plane.fits")
                write_product(f"{label} (step 1 of 2)…", in_file)
                to = "K" if unit == "k" else "Jy/beam"
                run_in_background(self, f"{label} (step 2 of 2)…", convert_unit, in_file, path, to, whole)

        return write_in

    # ------------------------------------------------------------ the region
    def save_sub_image(self):
        """File > Save image data > The part in the region…: the image's pixels
        there, in all its planes."""
        tab = self._tab_with_region()
        if tab is None or not self._still_in_file(tab):
            return
        region = tab.selected_region
        as_fits = is_fits(tab.imagename) or tab.compared is not None
        kinds = [FITS, CASA_IMAGE] if as_fits else [CASA_IMAGE, FITS]
        if tab._view_kind()[0] == "solar":
            kinds.remove(CASA_IMAGE)  # (see export_as_casa_image)
        alone = _one_plane(tab)
        name = _export_name(tab, *tab.converted_to(), alone)
        name += (_product_suffix(tab) if tab.compared is not None else "") + "_region" + kinds[0].extensions[0]
        path = self._ask_where(tab, "Save the part in the region", name, *kinds)
        if path is None:
            return
        shown_in = tab.makes_file()
        if as_fits and named_as_fits(path):
            factor = getattr(tab, "_downsample", 1) or 1
            shape = None if _is_box(region) else (region.shape, tuple(v * factor for v in region.corners), region.angle)
            function, where = cut_region, (tab.roi_at_full_resolution(), shape)
        else:
            function, where = write_sub_image, (_casa_region(tab),)

        def write():
            with session_folder("export") as folder, _written(self, path) as partial:
                run_in_background(self, f"Saving {_name(path)}…", function, shown_in(folder), partial, *where)

        blank = "" if _is_box(region) else "Its pixels outside the region are blank."
        self._save_beside(tab, path, self.save_sub_image, "Part in the region", write, blank, _all_planes(tab, alone))
