"""
The image of a tab in another sky frame (RA/Dec | Solar XY) or unit
(Jy/beam | K) than its file is in.

The file the user opened stays what the tab is about (``source_path``): it
names the tab, and the dialogs start beside it. In its own frame and unit it
is that file which is shown, whatever was shown before. Any other view is a
temporary copy, always converted from the file: ``imagename`` names it while
it is shown, for all that reads the pixels.
"""

import errno
import logging
import os
import traceback
from contextlib import suppress
from itertools import count
from typing import NamedTuple, Optional

from ..processing.image_meta import (
    brightness_unit, casa_obs_time, file_signature, fits_header, is_fits, own_view, sky_frame
)
from ..processing.fits_io import COMING
from ..processing.maps import TEMP_EXPORT_SUFFIX, convert_unit, in_other_unit, why_not_in
from ..processing.planes import image_planes
from ..processing.sky_view import keeps_view
from ..processing.stokes import product_unit, uses_rms
from ..processing.temp_files import private_folder
from ..processing.workers import call_function, reason
from ..ui.background import Cancelled, load_ahead, run_in_background
from ..ui.busy import busy
from ..ui.messages import AS_BEFORE, THE_PICTURE, clear_fault, fault
from ..ui.recent_files import in_own_cache, last_image_folder
from ..utils.reasons import GONE, because, clause, ended

logger = logging.getLogger(__name__)

# Imported by the worker that converts, not by the window (it takes a while)
HPC_MODULE = "solar_radio_image_viewer.coordinates.helioprojective"
TURNS_WITH = (HPC_MODULE, "scipy.interpolate", "scipy.ndimage")  # ...and what that needs once it turns an image

# Of each frame and unit: what the user reads while the image is converted to
# it and loaded, and once it is shown; and what a copy in it is named after
CONVERTING = {
    "solar": "Converting to Solar XY…",
    "radec": "Converting to RA/Dec…",
    "k": "Converting to K…",
    "jy": "Converting to Jy/beam…",
}
LOADING = {
    "solar": "Loading the image in Solar XY…",
    "radec": "Loading the image in RA/Dec…",
    "k": "Loading the image in K…",
    "jy": "Loading the image in Jy/beam…",
}
SHOWN = {
    "solar": "in Solar XY (helioprojective coordinates)",
    "radec": "in RA/Dec (equatorial coordinates)",
    "k": "in K (brightness temperature)",
    "jy": "in Jy/beam (flux density)",
}
FAILED = {
    "solar": "The image cannot be shown in Solar XY",
    "radec": "The image cannot be shown in RA/Dec",
    "k": "The image cannot be shown in K",
    "jy": "The image cannot be shown in Jy/beam",
}
FILE_NAMES = {"solar": "hpc", "radec": "radec", "k": "tb", "jy": "flux"}
_numbers = count(1)  # ...and with which number: those of the image before are there still


class Kept(NamedTuple):
    """What the image keeps of how it is shown, through a conversion."""

    display: Optional[tuple]  # its range (the pane's _shown_display), in the new unit
    pixels: bool  # whether they are the same ones, and with them the noise box


class Coming:
    """An image that is converted to ``view``, a sky frame and a unit, before the pane
    goes over to it. What the pane has of the file it shows, this has of the one at
    ``path``, by the same names. ``own``: the ImageRead of that as it is."""

    def __init__(self, path, view, own):
        self.view, self.own, self._converted_from = view, own, path
        self.native_view, self._converted, self._factor = own_view(path), {}, 1.0
        self.shown = self.read = None  # the copy, and the ImageRead of that

    def _plane_to_read(self):
        return self.own.plane, len(self.own.planes)


class ConvertedViewMixin:
    """The RA/Dec | Solar XY and Jy/beam | K controls of a tab, and the file
    behind the view they show.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_converted`` (the temporary copies there are of the file opened, by
    their sky frame and unit, and of a cube's in another sky frame the plane
    each holds), ``_converted_from`` (that file), ``_factor``
    (what its values were multiplied by for the copies in the other unit),
    ``native_view`` (its own frame and unit), ``_converting`` (a ``Kept``
    while a converted image is loaded), ``all_contour_sets``, ``_arriving``,
    ``batch_refused``, ``closed``, ``_compared_by``, ``copy_is_here``,
    ``current_image_data``, ``current_rms_box``, ``_go_over_to``, ``histogram_block``,
    ``imagename``, ``invalidate_contours``, ``is_ratio``, ``_is_remote_mode``,
    ``_note_planes``, ``on_visualization_changed``, ``page``, ``plane``, ``plane_count``,
    ``plane_shown``, ``planes``, ``_plane_to_read``, ``range_unit``,
    ``shown_name``, ``show_status_message``, ``_shown_display``, ``stokes_combo``,
    ``_temp_file_id``, ``timeline``, ``value_unit``, ``_view_kind``
    """

    lacks = "", ""  # why the image cannot be shown in the other sky frame, and in the other unit ("" if it can)
    not_converted = ""  # why the image gone over to is not in the view asked for (convert_first)
    _given_before = None  # what was given in the unit of the image before (that, _given, and what became of it here)

    def why_not_in(self, to):
        """Why the image cannot be shown in ``to`` ("radec", "solar", "jy" or
        "k"), in words for the user; "" if it is, or can be."""
        return "" if to in self._view_kind() else self.lacks[to in ("jy", "k")]

    def source_path(self, path=None):
        """The file the user opened: ``imagename`` (or ``path``), or the
        file that is a converted copy of."""
        path = path or self.imagename
        return self._converted_from if path in self._converted.values() else path

    def source_folder(self):
        """The folder the dialogs about the image start in: the one it is in,
        or, where that is the application's own (a download is kept in its
        cache), the one the last image was opened from."""
        source = self.source_path()
        if not source or self._is_remote_mode or in_own_cache(source):
            return last_image_folder()
        return os.path.dirname(os.path.abspath(source))

    def converted_to(self):
        """(sky frame, unit) the image shown was converted to: "radec" or
        "solar", "jy" or "k", each None where it is shown as the file is."""
        if self.source_path() == self.imagename or self.native_view is None:
            return None, None
        return tuple(
            shown if shown != native else None
            for shown, native in zip(self._view_kind(), self.native_view)
        )

    def ready_for_solar_xy(self):
        """Has the worker load what the image shown will be turned to Solar XY with, if it
        can be: the first one took several times as long as the next."""
        if self._view_kind()[0] == "radec" and not self.why_not_in("solar"):
            load_ahead(TURNS_WITH)

    def launch_helioprojective_viewer(self):
        """The image in the other sky frame, as the RA/Dec | Solar XY control
        asks. The linked panes that are in that one it follows from then on."""
        if self.show_view(frame="radec" if self._view_kind()[0] == "solar" else "solar") and self.page is not None:
            self.page.sync.linked(self)

    def _toggle_tb_mode(self):
        """The image in the other unit, as the Jy/beam | K control asks."""
        self.show_view(unit="jy" if self._view_kind()[1] == "k" else "k")

    @keeps_view
    def show_view(self, frame=None, unit=None, quiet=False):
        """Show the image in the sky frame ``frame`` ("radec" or "solar") and
        in ``unit`` ("jy" or "k"), or as it is now where one is not given. It
        looks the same: its range, stretch and colormap stay, and zoomed in,
        the part of the sky shown. Returns whether it is shown: if it cannot
        be converted, or the user cancels (None), what was shown stays, and the
        banner says why it could not (``quiet``: the status bar)."""
        if self.current_image_data is None:
            self.show_status_message("No image is open")
            return False
        shown = self._view_kind()
        view = (frame or shown[0], unit or shown[1])
        if view == shown:
            return True
        source, before = self.source_path(), self.imagename
        if not self.copy_is_here(source):
            return False  # (a server's image, as is said)
        to = view[0] if view[0] != shown[0] else view[1]
        why = self.why_not_in(view[0]) or self.why_not_in(view[1])
        if why:  # (known since it was opened: nothing is tried)
            self._say_it_cannot(FAILED[to], why, quiet)
            return False
        looks = Kept(self._shown_display(), True), list(self.current_rms_box)
        back = view == self.native_view
        error = None
        with busy("Loading the original image…" if back else CONVERTING[to], self) as task:
            try:
                path = source if back else self._copy_in(view, source)
                if not os.path.exists(path):
                    raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), path)
            except Exception as e:
                error = e
            else:
                if not back:
                    task.update(label=LOADING[to])
                factor = self._times(shown, view)
                keep = Kept(self._display_times(factor, path), view[0] == shown[0])
                loaded = self._load_view(path, factor, keep)
                if loaded:
                    clear_fault(self, THE_PICTURE)
                    self._drop_copies(view)
                    self.show_status_message(f"Shown {SHOWN[to]}" if back else self._said_of(to))
                    return True
                # Cancelled, or failed and said so, which leaves the canvas blank
                keep, self.current_rms_box = looks
                if self._load_view(before, 1 / factor, keep) and loaded is None:
                    error = Cancelled()
            self._drop_copies(shown)
        if isinstance(error, Cancelled):
            self.show_status_message(AS_BEFORE)
            return None
        if error is not None:
            self._conversion_failed(FAILED[to], error, quiet, again=lambda: self.show_view(frame, unit))
        return False

    def open_converted(self, path, frame, unit, server_image=None):
        """Open the file ``path`` (the copy of ``server_image``, if it is one
        of a server's) in the sky frame ``frame`` and in ``unit``, each None
        for its own: it is converted first, and only that is drawn (a
        session's image). Returns what on_visualization_changed does."""
        to = frame or unit
        with busy(CONVERTING[to], self) as task:
            try:
                native, planes = run_in_background(self, CONVERTING[to], _as_it_is, path)
                self._arriving = server_image
                self._go_over_to(path)
                self.native_view = native
                self._note_planes(planes)
                view = (frame or native[0], unit or native[1])
                if view != native:
                    self.imagename = self._copy_in(view, path)
            except Cancelled:
                return None
            except Exception as e:
                self._conversion_failed(FAILED[to].replace("The image", self.shown_name(path)), e, quiet=False, path=path)
                return False
            finally:
                self._arriving = None
            task.update(label=LOADING[to])
            return self.on_visualization_changed(dir_load=True)

    def convert_first(self, path, view, own, read):
        """A Coming of the image at ``path``, read as ``own`` (an ImageRead), in ``view``,
        a sky frame and a unit, each None for its own: converted, and its copy read by
        ``read(copy, label)``, while the pane is wholly that of the image before. None
        where the file is in that view itself, or it cannot be converted, as
        ``not_converted`` says then. Raises Cancelled."""
        native, self.not_converted = own_view(path), ""
        view = tuple(asked or its for asked, its in zip(view, native))
        if view == native:
            return None
        lacks = what_it_lacks(path, native, own.csys_record)
        if native[1] is None and view[1] is not None:  # (in DN, say: its switch offers nothing, for no reason)
            header = fits_header(path) if is_fits(path) else None
            lacks = lacks[0], why_not_in(path, header, "K" if view[1] == "k" else "Jy/beam")
        others = [(to, why) for to, its, why in zip(view, native, lacks) if to != its]
        to, why = next((other for other in others if other[1]), others[0])
        if why:  # (nothing is tried)
            self.not_converted = because(FAILED[to], clause(why))
            return None
        coming = Coming(path, view, own)
        with busy(CONVERTING[to], self) as task:
            try:
                coming.shown = self._copy_in(view, path, of=coming)
                task.update(label=LOADING[to])
                coming.read = read(coming.shown, LOADING[to])
                return coming
            except Exception as e:
                for copy in coming._converted.values():
                    _remove_copy(copy)
                if isinstance(e, Cancelled) or self.closed:
                    raise
                logger.error(FAILED[to], exc_info=e)
                self.not_converted = because(FAILED[to], _why(e, path))
                return None

    def _said_of(self, to):
        """What the image converted ``to`` a frame or a unit is shown in, and
        of a cube, what of it that is."""
        if self.plane_count < 2:
            return f"Shown {SHOWN[to]}"
        if to not in ("k", "jy"):
            return f"{self.plane_shown().name} is shown {SHOWN[to]}"
        first = self.planes().frequency_text(0)
        return f"Shown {SHOWN[to]}" + (f", all channels by the factor of the first ({first})" if first else "")

    def reload_image(self):
        """Read the file again, which may have changed on disk or on its
        server; an image shown converted is converted from it again."""
        if not self.copy_is_current():
            return
        self.timeline.files_written_anew()
        if self.source_path() != self.imagename:
            view = self._view_kind()
            to = view[0] if view[0] != self.native_view[0] else view[1]
            try:
                self._copy_in(view, self.source_path(), again=True)
            except Cancelled:
                self.show_status_message(AS_BEFORE)
                return
            except Exception as e:
                self._conversion_failed(FAILED[to], e, quiet=False, again=self.reload_image)
                return
        shown = self.on_visualization_changed(said=f"{self.shown_name()} was read again", anew=True)
        if shown and self._server_image is not None and self._server_connection() is None:
            self.show_status_message(f"Only the copy here was read again. {self._why_away()}")

    def written_again(self, frame=None):
        """The file that what is shown was read from and that was written again since: the
        image's, or the other one's of a difference. None if there is none. A copy in
        another sky frame or unit is our own, and stays: the file it was made from counts
        only where that is read once more, for what is saved in its own sky ``frame``."""
        read = [] if self._compared_by is None else [self._compared_by.signature]
        if self.source_path() == self.imagename or (self.converted_to()[0] and self.native_view[0] == frame):
            read.append(self.timeline.opened)
        return next((was[0] for was in read if was and file_signature(was[0]) not in (None, was)), None)

    def _times(self, shown, view):
        """What the values of the image in the view ``shown`` are multiplied
        by for those in ``view``."""
        if view[1] == shown[1]:
            return 1
        return self._factor if view[1] != self.native_view[1] else 1 / self._factor

    def _load_view(self, path, factor, keep):
        """Load ``path``, the image shown converted, its values ``factor``
        times as large, keeping ``keep`` (a ``Kept``) of how it is shown;
        what on_visualization_changed returns."""
        self._converting = keep
        self._multiply_given(factor)
        self.imagename = path
        self.invalidate_contours()  # (their values change, or their pixels)
        try:
            return self.on_visualization_changed(dir_load=True)
        finally:
            self._converting = None

    def _given_levels(self):
        """Where the levels of the contours are that were given in the unit of the image."""
        return [
            (layer, levels)
            for layer in self.all_contour_sets()
            if layer["source"] == "same" and layer["level_type"] == "absolute" and not uses_rms(layer["stokes"])
            for levels in ("pos_levels", "neg_levels")
        ]

    def _given(self):
        """What the user gave in the unit of the image, beside its range: the levels of the
        contours, and which values the histogram of the region counts (None: all)."""
        block, span = self.histogram_block, None
        if block is not None and block.span.span and not (uses_rms(self.stokes_combo.currentText()) or self.is_ratio()):
            span = tuple(block.span.span)
        return [tuple(layer[levels]) for layer, levels in self._given_levels()], span

    def _give(self, given):
        """Put ``given``, as _given has it, in the place of what is given now."""
        for (layer, levels), values in zip(self._given_levels(), given[0]):
            layer[levels] = list(values)
        if given[1] is not None:
            self.histogram_block.give_span(given[1])

    def _multiply_given(self, factor):
        """What the user gave in the unit of the image, beside its range, goes with its
        values, that are ``factor`` times as large now."""
        if factor == 1:
            return

        def times(values):
            return tuple(in_other_unit(value, factor) for value in values)

        levels, span = self._given()
        self._give(([times(values) for values in levels], span and times(span)))

    def _display_times(self, factor, path):
        """The range the image is shown in, as ``_shown_display`` has it, for
        the image ``path``: the same with its values ``factor`` times as
        large."""
        shown = self._shown_display()
        if shown is None or factor == 1 or shown[0][1] != self.range_unit(self.value_unit()):
            return shown  # (a filter's range is of no unit that changes)
        (product, _unit), low, high = shown
        if uses_rms(product) or self.is_ratio():
            return shown
        unit = self.range_unit(product_unit(product, brightness_unit(path)))
        return (product, unit), low * factor, high * factor

    def _copy_in(self, view, source, again=False, of=None):
        """A copy of the file ``source`` in ``view``, its sky frame and unit:
        turned first, from the file, and then given its unit. So a view has
        the same pixels whichever were shown before it. Of a cube the plane
        shown is turned, alone (each takes a while, and they may be many);
        its unit is changed as a whole. ``of``: the Coming whose file that is,
        if it is not the pane's."""
        of = of or self
        frame, unit = of.native_view
        of._converted_from = source
        path = source
        plane = ()
        if view[0] != frame:
            number, planes = of._plane_to_read()
            if planes > 1:
                plane = (number,)
            path = self._copy_of(path, (view[0], unit, *plane), view[0], again, of)
        if view[1] != unit:
            path = self._copy_of(path, (*view, *plane), view[1], again, of)
        return path

    def _copy_of(self, path, view, to, again, of):
        """The copy in ``view`` (its frame, its unit and, turned, the plane of
        a cube) of the file that ``of`` has: the one there is (unless it is to
        be made ``again``), or else ``path`` converted ``to`` its frame or its
        unit."""
        copy = of._converted.get(view)
        if copy is not None and not again:
            return copy
        plane = view[2] if len(view) > 2 else None
        if copy is None:
            names = [FILE_NAMES[part] for part, own in zip(view, of.native_view) if part != own]
            if plane is not None:
                names.append(f"plane{plane + 1}")
            name = "_".join([f"solarviewer_{names[0]}_temp_{self._temp_file_id}", str(next(_numbers)), *names[1:]])
            copy = os.path.join(private_folder(name), f"{name}.fits")
        partial = copy + ".part"
        try:
            if to in ("k", "jy"):
                of._factor = run_in_background(
                    self,
                    CONVERTING[to],
                    convert_unit,
                    path,
                    partial,
                    "K" if to == "k" else "Jy/beam",
                    None if plane is None else of._converted_from,
                )
            else:
                turn = "convert_and_save_hpc_all_stokes" if to == "solar" else "convert_hpc_to_radec"
                alone = {} if plane is None else {"plane": plane}
                run_in_background(self, CONVERTING[to], call_function, HPC_MODULE, turn, path, partial, **alone)
            if self.closed:
                raise Cancelled()
            os.replace(partial, copy)
        finally:
            for left in (partial, partial + TEMP_EXPORT_SUFFIX):
                _remove(left)
            if not os.path.exists(copy):
                _remove_copy(copy)
        of._converted[view] = copy
        return copy

    def _drop_copies(self, view=None):
        """Remove the temporary copies of the file opened, but for the one in
        ``view`` (of the plane shown), and the one in its frame that was made
        from."""
        keep = (view, (view[0], self.native_view[1])) if view and self.native_view else ()
        for key in [key for key in self._converted if key[:2] not in keep or key[2:] not in ((), (self.plane,))]:
            _remove_copy(self._converted.pop(key))

    def drop_copies_before(self):
        """Remove those of the image before: another is on screen, or none."""
        while self._copies_before:
            _remove_copy(self._copies_before.pop())

    def _conversion_failed(self, text, error, quiet, again=None, path=None):
        """Say that a conversion of ``path`` (or the image shown) failed (``text``), and why;
        with a link to have it done once more, by ``again``, if the file is still being written."""
        logger.error(text, exc_info=error)
        why = _why(error, path or self.source_path() or None)
        self._say_it_cannot(text, why, quiet, "".join(traceback.format_exception(error)), again if clause(COMING) in why else None)

    def _say_it_cannot(self, text, why, quiet, detail="", again=None):
        if quiet:
            self.show_status_message(because(text, clause(why)))
            return
        if self.batch_refused is not None:  # (one of several: said with the others)
            self.show_status_message(text)
            self.batch_refused.append((ended(because(text, clause(why))), detail))
            return
        fault(self, text, why, again and ("Try again", again), detail=detail, about=THE_PICTURE)

    def _reset_hpc_state(self, unit=None, coming=None):
        """Another image is to be shown, in ``unit``: forget the views of this one, whose
        copies go once that is on screen, for those it has if it is ``coming`` converted.
        What was given in the unit stays as it was given, or if that is another one goes
        with the values; and back in the unit it was given in, after an image that could not
        be converted, it is what was given: by the factors of two images it would be another."""
        was = self._view_kind()[1]
        if unit != was:
            given, before = self._given(), self._given_before
            if before is not None and before[0] == unit and before[2] == given:
                self._give(before[1])
                self._given_before = None
            else:
                back = 1 / self._factor if self.converted_to()[1] is not None else 1
                self._multiply_given(back * (coming._factor if coming is not None else 1))
                self._given_before = was, given, self._given()
        self._copies_before += self._converted.values()
        if coming is None:
            # (the frame and unit it is in itself are noted when it is
            # shown: viewer's _update_visualization)
            self.native_view, self._converted, self._converted_from = None, {}, None
        else:
            self.native_view, self._converted = coming.native_view, coming._converted
            self._converted_from, self._factor = coming._converted_from, coming._factor

    def _is_already_hpc(self):
        """Whether the image shown is in helioprojective coordinates (Solar X/Y)."""
        return self._get_coordinate_system_from_image(self.imagename) == "hpc"

    def _get_coordinate_system_from_image(self, imagepath):
        """The sky frame of a FITS file or CASA image: "hpc" for
        helioprojective, "radec" for RA/Dec, else "unknown"."""
        return {"solar": "hpc", "radec": "radec"}.get(sky_frame(imagepath), "unknown")


def what_it_lacks(path, shown, csys):
    """Why the image of the file ``path`` that is ``shown`` in a sky frame and a unit
    cannot be converted to the other of each, in words for the user, "" where it can:
    what the file does not say that this takes. What it was converted to it can go back
    from: the file is there. ``csys``: its coordinates (when a CASA image was taken)."""
    frame, unit = own_view(path)
    header = fits_header(path) if is_fits(path) else None
    turned = made = ""
    if frame is not None and shown[0] == frame:
        from ..coordinates.observer import why_not_turned

        when = None if header else casa_obs_time(csys)
        turned = why_not_turned(path, header, when, to_solar=frame == "radec")
    if unit is not None and shown[1] == unit:
        made = why_not_in(path, header, "Jy/beam" if unit == "k" else "K")
    return turned, made


def _why(error, source=None):
    """Why the image of the file ``source`` cannot be converted, as the end of a sentence.
    (The image is there, on screen: it is its file that is gone.)"""
    why = clause(reason(error, source))
    return "its file is not there any more" if why == GONE else why


def _as_it_is(path):
    """What is to be known of the file ``path`` before it is converted: the
    frame and the unit it is in, and its planes."""
    return own_view(path), image_planes(path)


_readers, _left = [], []  # the works beside a window that read copies, and the copies to be removed after them


def copies_stay():
    """No converted copy is removed until what this returns is called: one is read beside the
    window (an image is saved), which may go over to another image meanwhile."""
    reader = object()
    _readers.append(reader)

    def release():
        if reader in _readers:
            _readers.remove(reader)
        while _left and not _readers:
            _remove_copy(_left.pop())

    return release


def _remove_copy(copy):
    """Delete the converted ``copy``, and the folder it has for itself: at once, or as soon
    as nothing reads it."""
    if _readers:
        _left.append(copy)
        return
    _remove(copy)
    with suppress(OSError):
        os.rmdir(os.path.dirname(copy))


def _remove(path):
    """Delete the temporary file ``path``, if it is there."""
    try:
        if os.path.exists(path):
            os.remove(path)
    except OSError as e:
        logger.warning(f"Could not remove {path}: {e}")
