"""
The image of a tab in another sky frame (RA/Dec | Solar XY) or unit
(Jy/beam | K) than its file is in.

The file the user opened stays what the tab is about (``source_path``): it
names the tab, and the dialogs start beside it. In its own frame and unit it
is that file which is shown, whatever was shown before. Any other view is a
temporary copy, always converted from the file: ``imagename`` names it while
it is shown, for all that reads the pixels.
"""

import logging
import os
import traceback
from contextlib import suppress
from dataclasses import replace
from typing import NamedTuple, Optional

from ..processing.image_meta import brightness_unit, own_view, sky_frame
from ..processing.maps import TEMP_EXPORT_SUFFIX, convert_unit
from ..processing.planes import image_planes
from ..processing.sky_view import keeps_view
from ..processing.stokes import product_unit, uses_rms
from ..processing.temp_files import private_folder
from ..processing.workers import call_function, reason
from ..ui.background import Cancelled, run_in_background
from ..ui.busy import busy
from ..ui.errors import show_error
from ..ui.recent_files import in_own_cache, last_image_folder

logger = logging.getLogger(__name__)

# Imported by the worker that converts, not by the window (it takes seconds)
HPC_MODULE = "solar_radio_image_viewer.coordinates.helioprojective"

# Of each frame and unit: what the user reads while the image is converted to
# it and loaded, and once it is shown; and what a copy in it is named after
CONVERTING = {
    "solar": "Converting to helioprojective coordinates…",
    "radec": "Converting to RA/Dec coordinates…",
    "k": "Converting to brightness temperature…",
    "jy": "Converting to flux density…",
}
LOADING = {
    "solar": "Loading the helioprojective view…",
    "radec": "Loading the RA/Dec view…",
    "k": "Loading the brightness temperature map…",
    "jy": "Loading the flux density map…",
}
SHOWING = {
    "solar": "Showing helioprojective coordinates (Solar XY)",
    "radec": "Showing equatorial coordinates (RA/Dec)",
    "k": "Showing brightness temperature (K)",
    "jy": "Showing flux density (Jy/beam)",
}
FAILED = {
    "solar": "The image could not be converted to helioprojective coordinates.",
    "radec": "The image could not be converted to RA/Dec coordinates.",
    "k": "The image could not be converted to brightness temperature.",
    "jy": "The image could not be converted to flux density.",
}
FILE_NAMES = {"solar": "hpc", "radec": "radec", "k": "tb", "jy": "flux"}


class Kept(NamedTuple):
    """What the image keeps of how it is shown, through a conversion."""

    display: Optional[tuple]  # its range (the pane's _shown_display), in the new unit
    pixels: bool  # whether they are the same ones, and with them the RMS box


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
    while a converted image is loaded), ``_cached_imagename``,
    ``_arriving``, ``batch_refused``, ``contour_layers``, ``copy_is_here``,
    ``current_image_data``, ``current_rms_box``, ``_go_over_to``,
    ``imagename``, ``invalidate_contours``, ``is_ratio``, ``_is_remote_mode``,
    ``_note_planes``, ``on_visualization_changed``, ``_opened_display``,
    ``_opened_product``, ``page``, ``plane``, ``plane_count``,
    ``plane_shown``, ``planes``, ``_plane_to_read``, ``range_unit``,
    ``shown_name``, ``show_status_message``, ``_shown_display``,
    ``_temp_file_id``, ``value_unit``, ``_view_kind``
    """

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
        be converted, or the user cancels (None), what was shown stays, and a
        dialog says why it could not (``quiet``: the status bar)."""
        if self.current_image_data is None:
            self.show_status_message("No image loaded")
            return False
        shown = self._view_kind()
        view = (frame or shown[0], unit or shown[1])
        if view == shown:
            return True
        source, before = self.source_path(), self.imagename
        if not self.copy_is_here(source):
            return False  # (a server's image, as is said)
        to = view[0] if view[0] != shown[0] else view[1]
        looks = Kept(self._shown_display(), True), list(self.current_rms_box)
        back = view == self.native_view
        error = None
        with busy("Loading the original image…" if back else CONVERTING[to], self) as task:
            try:
                path = source if back else self._copy_in(view, source)
                if not os.path.exists(path):
                    raise FileNotFoundError(f"There is no {path} any more")
            except Exception as e:
                error = e
            else:
                if not back:
                    task.update(label=LOADING[to])
                factor = self._times(shown, view)
                keep = Kept(self._display_times(factor, path), view[0] == shown[0])
                loaded = self._load_view(path, factor, keep)
                if loaded:
                    self._drop_copies(view)
                    self.show_status_message(SHOWING[to] + ("" if back else self._cube_note(to)))
                    return True
                # Cancelled, or failed and said so, which leaves the canvas blank
                keep, self.current_rms_box = looks
                if self._load_view(before, 1 / factor, keep) and loaded is None:
                    error = Cancelled()
            self._drop_copies(shown)
        if isinstance(error, Cancelled):
            self.show_status_message("Conversion cancelled")
            return None
        if error is not None:
            self._conversion_failed(FAILED[to], error, quiet)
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
                self._conversion_failed(f"{self.shown_name(path)}: {FAILED[to]}", e, quiet=False)
                return False
            finally:
                self._arriving = None
            task.update(label=LOADING[to])
            return self.on_visualization_changed(dir_load=True)

    def _cube_note(self, to):
        """What the view of a cube converted ``to`` a frame or a unit is of."""
        if self.plane_count < 2:
            return ""
        if to not in ("k", "jy"):
            return f" of {self.plane_shown().name}"
        first = self.planes().frequency_text(0)
        return f", all channels by the factor of the first ({first})" if first else ""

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
                self.show_status_message("Cancelled")
                return
            except Exception as e:
                self._conversion_failed(FAILED[to], e, quiet=False)
                return
        self._cached_imagename = None  # (its header, as drawn)
        self.invalidate_contours()
        shown = self.on_visualization_changed()
        if shown and self._server_image is not None and self._server_connection() is None:
            self.show_status_message(f"Only the copy here was read again. {self._why_away()}")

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
        # The numbers that are in the unit of the image go with it
        opened = getattr(self, "_opened_display", None)
        numbers = opened is not None and not isinstance(opened.range, str)
        # (those of a filter, or of a ratio of Stokes parameters, are in none)
        if numbers and (opened.radial != "off" or uses_rms(self._opened_product)):
            numbers = False
        if factor != 1 and numbers and not self.is_ratio():
            self._opened_display = replace(opened, range=tuple(v * factor for v in opened.range))
        for layer in self.contour_layers:
            if layer["source"] == "same" and layer.get("level_type") == "absolute" and not uses_rms(layer["stokes"]):
                for levels in ("pos_levels", "neg_levels"):
                    layer[levels] = [float(f"{v * factor:.12g}") for v in layer[levels]]
        self.imagename = path
        self.invalidate_contours()  # (their values change, or their pixels)
        try:
            return self.on_visualization_changed(dir_load=True)
        finally:
            self._converting = None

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

    def _copy_in(self, view, source, again=False):
        """A copy of the file ``source`` in ``view``, its sky frame and unit:
        turned first, from the file, and then given its unit. So a view has
        the same pixels whichever were shown before it. Of a cube the plane
        shown is turned, alone (each takes a while, and they may be many);
        its unit is changed as a whole."""
        frame, unit = self.native_view
        self._converted_from = source
        path = source
        plane = ()
        if view[0] != frame:
            if self.plane_count > 1:
                plane = (self._plane_to_read()[0],)
            path = self._copy_of(path, (view[0], unit, *plane), view[0], again)
        if view[1] != unit:
            path = self._copy_of(path, (*view, *plane), view[1], again)
        return path

    def _copy_of(self, path, view, to, again):
        """The copy of the file opened in ``view`` (its frame, its unit and,
        turned, the plane of a cube): the one there is (unless it is to be
        made ``again``), or else ``path`` converted ``to`` its frame or its
        unit."""
        if view in self._converted and not again:
            return self._converted[view]
        plane = view[2] if len(view) > 2 else None
        names = [FILE_NAMES[part] for part, own in zip(view, self.native_view) if part != own]
        if plane is not None:
            names.append(f"plane{plane + 1}")
        name = "_".join([f"solarviewer_{names[0]}_temp_{self._temp_file_id}", *names[1:]])
        copy = os.path.join(private_folder(name), f"{name}.fits")
        partial = copy + ".part"
        try:
            if to in ("k", "jy"):
                self._factor = run_in_background(
                    self,
                    CONVERTING[to],
                    convert_unit,
                    path,
                    partial,
                    "K" if to == "k" else "Jy/beam",
                    None if plane is None else self._converted_from,
                )
            else:
                turn = "convert_and_save_hpc_all_stokes" if to == "solar" else "convert_hpc_to_radec"
                of = {} if plane is None else {"plane": plane}
                run_in_background(self, CONVERTING[to], call_function, HPC_MODULE, turn, path, partial, **of)
            os.replace(partial, copy)
        finally:
            for left in (partial, partial + TEMP_EXPORT_SUFFIX):
                _remove(left)
            if not os.path.exists(copy):
                _remove_copy(copy)
        self._converted[view] = copy
        return copy

    def _drop_copies(self, view=None):
        """Remove the temporary copies of the file opened, but for the one in
        ``view`` (of the plane shown), and the one in its frame that was made
        from."""
        keep = (view, (view[0], self.native_view[1])) if view and self.native_view else ()
        for key in [key for key in self._converted if key[:2] not in keep or key[2:] not in ((), (self.plane,))]:
            _remove_copy(self._converted.pop(key))

    def _conversion_failed(self, text, error, quiet):
        """Say that a conversion failed (``text``), and why."""
        logger.error(text, exc_info=error)
        if quiet:
            self.show_status_message(f"{text} {reason(error)}")
            return
        self.show_status_message("Conversion failed")
        detail = "".join(traceback.format_exception(error))
        if self.batch_refused is not None:  # (one of several: said with the others)
            self.batch_refused.append((f"{text} {reason(error)}", detail))
            return
        show_error(self, "Conversion failed", f"{text}\n\n{reason(error)}", detail)

    def _reset_hpc_state(self):
        """Another image is to be shown: forget the views of this one."""
        self._drop_copies()
        self._converted_from = None
        # The frame and unit the new image is in itself, noted when it is
        # shown (viewer's _update_visualization)
        self.native_view = None

    def _is_already_hpc(self):
        """Whether the image shown is in helioprojective coordinates (Solar X/Y)."""
        return self._get_coordinate_system_from_image(self.imagename) == "hpc"

    def _get_coordinate_system_from_image(self, imagepath):
        """The sky frame of a FITS file or CASA image: "hpc" for
        helioprojective, "radec" for RA/Dec, else "unknown"."""
        return {"solar": "hpc", "radec": "radec"}.get(sky_frame(imagepath), "unknown")


def _as_it_is(path):
    """What is to be known of the file ``path`` before it is converted: the
    frame and the unit it is in, and its planes."""
    return own_view(path), image_planes(path)


def _remove_copy(copy):
    """Delete the converted ``copy``, and the folder it has for itself."""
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
