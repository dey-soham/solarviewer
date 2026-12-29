"""
Contour overlays: settings, loading contour data, drawing.

A tab draws up to ten contour layers, each from the current image or
another file with its own Stokes, levels and style, plus a legend.

Contours from another image are traced on that image's own pixel grid and
the lines are placed where they are on the Sun in the image shown, whether the
two are in RA/Dec or in Solar X/Y (processing/contour_mapping.py).

Of another image that one of its folder is drawn, if the layer says so, which is
the nearest in time to the image shown: it follows as one steps on, and the key
says which it is, and how far from that.

Reading a contour image can take seconds, so it runs in another process and
can be cancelled: opening or stepping to an image loads its layers before the
draw, see :meth:`ContoursMixin.prepare_contours`. A layer that a draw still
finds without data is loaded there, as a draw cannot wait in an event loop (a
queued redraw would run in the middle of it).
"""

import logging
import os

import numpy as np

from ..dialogs.form import readable_number
from ..processing.casa_tasks import read_contour_stokes
from ..processing.companions import nearest_like
from ..processing.composite_words import figure_text, offset_text
from ..processing.dependencies import CASA_AVAILABLE, NO_COORDINATES
from ..processing.fits_io import is_fits
from ..processing.contour_mapping import PixelToPixel, contour_artists, mapping_onto, view_kept
from ..processing.contour_layers import (
    box_rms,
    contour_legend,
    contour_levels,
    forget_loaded,
    in_legend,
    legend_handles,
    level_words,
    merge_contour_layers,
    product_words,
    rms_box_of,
)
from ..processing.image_data import default_rms_box, downsample_factor, read_image
from ..processing.image_meta import casa_info, coordsys_from_record, fits_header, sky_shape
from ..processing.layer_geometry import place_of
from ..processing.planes import casa_planes, header_of, header_planes, image_planes, info_of
from ..processing.stokes import get_available_stokes, missing_planes, product_unit
from ..processing.workers import reason
from ..ui.background import Cancelled, run_in_background, run_in_thread
from ..ui.busy import busy
from ..ui.errors import say_image_needed
from ..ui.file_facts import facts_of, joined, keep_facts
from ..ui.geometry import stand_beside
from ..utils.reasons import because, clause, why_failed

logger = logging.getLogger(__name__)


def _gone(path):
    return f"{os.path.basename(path.rstrip('/'))} is not there any more"


def image_words(path, plane=0):
    """What an image is, of a cube that ``plane`` of it, in a few words, and when
    it begins: ("110.74 MHz · 13:25:00 UTC", that time, or None)."""
    facts, shown = facts_of(path), None
    try:
        planes = image_planes(path)
        shown = planes[plane] if len(planes) > 1 else None
    except Exception:  # (what is wrong with it is said where it is read)
        pass
    begins, source = facts.begins, facts.source
    if shown is not None:
        begins = shown.time or begins
        source = f"{shown.frequency * 1e-6:.2f} MHz" if shown.frequency else source if shown.time else shown.value
    clock = f"{begins:%H:%M:%S} UTC" if begins else ""
    return joined(source, clock) or os.path.basename(path.rstrip("/")), begins


def set_words(layer, same="This image"):
    """What a set of contours is called in a list of them: as the user called it,
    or what it is of, the image it lies on being ``same``."""
    if layer.get("label"):
        return layer["label"]
    if layer["source"] == "external":
        path = layer["external_image"]
        name = image_words(path, layer.get("plane", 0))[0] if path else "No image chosen"
    elif layer["source"] == "series":
        folder = layer.get("series_dir", "")
        name = os.path.basename(os.path.normpath(folder)) if folder else "No folder chosen"
    else:
        name = same
    return name if layer["stokes"] == "I" else f"{name} · {product_words(layer['stokes'])}"


def _in_message(layer):
    """What the contours of ``layer`` are of, in a sentence: "this image", "AIA 171 Å ·
    13:29:45 UTC". That a file is not there is what the sentence goes on to say."""
    path = layer["external_image"]
    known = layer["source"] == "same" or layer.get("label") or path and os.path.exists(path)
    return set_words(layer, "this image") if known else "another image"


def _round_levels(peak):
    """Five levels, all a round step apart, the last of them below the ``peak``."""
    if not peak > 0:
        return []
    power = 10.0 ** np.floor(np.log10(peak / 5.5))
    step = max(size for size in (1, 2, 2.5, 5) if size * power <= peak / 5.5) * power
    return [float(f"{step * number:.6g}") for number in range(1, 6)]


class ContoursMixin:
    """Contour settings dialog, contour data loading and drawing.

    A tab draws up to ``MAX_CONTOUR_LAYERS`` contour layers
    (``contour_layers``, see :func:`new_contour_layer`), with options shared
    by all of them in ``contour_options``.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_build_display_wcs``, ``_cached_csys_record``,
    ``_cached_fits_header``, ``_cached_wcs_obj``, ``contour_layers``,
    ``contour_options``, ``current_image_data``, ``current_rms_box``,
    ``imagename``, ``_load_target_size``, ``_observation_datetime``,
    ``on_checkbox_changed``, ``own_label``, ``own_name``, ``refresh_overlay_rows``,
    ``_plane_read``, ``settings_window``, ``settings_windows``,
    ``show_contours_checkbox``, ``show_status_message``, ``shown_composite``,
    ``window``
    """

    _contours_drawing = False  # draw_contours is running
    _contours_loading = False  # layers are being loaded, waiting in an event loop
    _contour_notes = ()  # what to say of the contours as they are drawn
    contours_drawn = ()  # (layer, how ax.contour was told to draw it) of each set of lines
    _contour_artists = ()  # these sets as they are on the axes, and their key
    _drawn_at = {}  # a layer's "id" -> its levels that are drawn, above and below zero, and what they are parts of

    def all_contour_sets(self):
        """The contour layers, and those that a window of theirs would bring back: what is in
        the unit or in the pixels of the image goes with it in all of them."""
        window = self.settings_windows.get("contours")
        return [*self.contour_layers, *(window.kept_sets() if window is not None else ())]

    def contour_note(self):
        """Which contours are not on the image, or not where they belong,
        and why: for whoever has the last word after a drawing. "" if all is
        well."""
        return " · ".join(self._contour_notes) if self.show_contours_checkbox.isChecked() else ""

    def _not_drawn(self, layer, why):
        """``layer`` is not drawn; returns the signs it was drawn in: none."""
        self._note_contours(because(f"Contours of {_in_message(layer)} not drawn", clause(why or "")))
        return []

    def _note_contours(self, message):
        logger.warning(message)
        self._contour_notes = [*self._contour_notes, message]

    def invalidate_contours(self):
        """Forget all layers' loaded contour data (e.g. the base image changed),
        so they are loaded again when next drawn."""
        for layer in self.contour_layers:
            forget_loaded(layer)

    def prepare_contours(self):
        """Load the enabled layers that have no data, off the GUI thread, so
        that the draw after this has only to draw. False if the user
        cancelled: those layers still have no data."""
        if self._contours_loading or self._contours_drawing:
            return True
        layers = [
            layer
            for layer in self.contour_layers
            if layer.get("enabled", True) and layer.get("contour_data") is None
        ]
        self._contours_loading = True
        try:
            for index, layer in enumerate(layers, start=1):
                step = f" ({index} of {len(layers)})" if len(layers) > 1 else ""
                self._go_to_nearest(layer)
                self._load_contour_layer(layer, step)
        except Cancelled:
            return False
        finally:
            self._contours_loading = False
        return True

    def _contours_cancelled(self):
        """The user cancelled loading: the switch goes off, or the next draw
        would load the layers all over again."""
        box = self.show_contours_checkbox
        box.blockSignals(True)
        box.setChecked(False)
        box.blockSignals(False)
        self.refresh_overlay_rows()
        self.show_status_message("Stopped: no contours were drawn")

    def on_contours_switched(self, state):
        """The Contours switch: what it needs is loaded before it is drawn."""
        if state and self.current_image_data is not None and not self.prepare_contours():
            self._contours_cancelled()
            return
        self.on_checkbox_changed()

    def _contour_job(self, label, fn, *args, **kwargs):
        """``fn(*args, **kwargs)`` in the worker process; while drawing, here,
        ``label`` saying what the wait is."""
        if self._contours_drawing:
            with busy(label, self):
                return fn(*args, **kwargs)
        return run_in_background(self, label, fn, *args, **kwargs)

    def show_contour_settings(self):
        """All the settings of the contours, in a window beside the image."""
        from ..dialogs import ContourSettingsDialog

        if self.current_image_data is None:
            say_image_needed(self)
            return

        def made():
            window = ContourSettingsDialog(self, self.contour_layers, self.contour_options, self.set_contours)
            stand_beside(window, self.window())
            return window

        self.settings_window("contours", made)

    def set_contours(self, layers, options=None, shown=True):
        """Draw the contours of ``layers`` (their settings) from now on, with
        these ``options``, switched on if they are to be ``shown``. One whose
        image is another is read first; False if the user stops that, and all
        is as it was."""
        before = self.contour_layers, self.contour_options
        self.contour_layers = merge_contour_layers(self.contour_layers, layers)
        self.contour_options = dict(self.contour_options if options is None else options)
        box = self.show_contours_checkbox
        read = shown and any(layer.get("contour_data") is None for layer in self.contour_layers)
        if self.current_image_data is not None and shown and not self.prepare_contours():
            self.contour_layers, self.contour_options = before
            self.show_status_message("Stopped: the contours are as before")
            return False
        if box.isChecked() != shown:
            box.setChecked(shown)  # (which draws them)
        else:
            self.restyle_overlay("contours")
            if read:  # (what stood there may have been of a wait that was stopped)
                self.show_status_message(self.contour_note() or "Contours shown")
        return True

    def _go_to_nearest(self, layer):
        """Of another image that follows: ``layer`` is of the one of its folder
        that is the nearest in time to the image shown."""
        path, when = layer["external_image"], self._time_of_image()
        if layer["source"] != "external" or not layer.get("follows") or when is None or not os.path.exists(path):
            return
        name = os.path.basename(os.path.dirname(os.path.abspath(path)))
        near = run_in_thread(self, f"Looking for the image nearest in time in {name}…", nearest_like, path, when)
        if near and near != os.path.abspath(path):
            layer["external_image"] = near

    def contour_image_words(self, layer):
        """What another image is, of which ``layer`` has the contours, and how
        far it is from the image shown: ("110.74 MHz · 13:25:00 UTC", "9 min 45 s
        earlier"), the second "" where that is not known."""
        if not layer["external_image"]:
            return "No image chosen", ""
        what, begins = image_words(layer["external_image"], layer.get("plane", 0))
        when = self._time_of_image() if self.current_image_data is not None else None
        if begins is None or when is None:
            return what, ""
        offset = offset_text((begins - when).total_seconds())
        return what, f"{offset[1:]} {'later' if offset[0] == '+' else 'earlier'}" if offset else "at the same time"

    def contour_unit(self, layer):
        """The unit of the values that ``layer`` has contours of."""
        own = layer["source"] == "same"
        unit = getattr(self, "_current_bunit", "") if own else facts_of(layer["external_image"]).unit
        return product_unit(layer["stokes"], unit or "")

    def contour_scale(self, layer_id):
        """The peak, or the noise, that the levels of the layer with this "id" are
        parts of, as "2,906 Jy/beam"; None while it is not drawn."""
        layer = self._layer_with(layer_id)
        if layer is None or layer_id not in self._drawn_at or not self.show_contours_checkbox.isChecked():
            return None
        return f"{figure_text(self._drawn_at[layer_id][2])} {self.contour_unit(layer)}".rstrip()

    def round_levels(self, layer_id):
        """Levels to start with, in the unit of what the layer with this "id" has the
        contours of: round values up to its peak. None where that is not read."""
        layer = self._layer_with(layer_id)
        data = None if layer is None else layer.get("contour_data")
        return [] if data is None or not np.isfinite(data).any() else _round_levels(float(np.nanmax(data)))

    def _layer_with(self, layer_id):
        return next((layer for layer in self.contour_layers if layer.get("id") == layer_id), None)

    def load_contour_data(self, layer=None):
        """Load the contour data of ``layer``, or of every enabled layer. If
        the user cancels, that one has none; of all, the switch goes off."""
        if self._contours_loading:
            return
        layers = [layer] if layer is not None else [
            each for each in self.contour_layers if each.get("enabled", True)
        ]
        self._contours_loading = True
        try:
            for each in layers:
                self._load_contour_layer(each)
        except Cancelled:
            if layer is None:
                self._contours_cancelled()
        finally:
            self._contours_loading = False

    def _load_contour_layer(self, layer, step=""):
        """Read the plane ``layer`` draws; ``step`` follows its name in what
        the wait says. Where there is none, its ``why_not`` says why. Raises
        Cancelled if the user cancels."""
        forget_loaded(layer)
        path = self.imagename if layer["source"] == "same" else layer["external_image"]
        try:
            if not path:
                raise ValueError("no image is chosen for it")
            if not os.path.exists(path):
                raise ValueError(_gone(path))
            available = get_available_stokes(path)
            if missing_planes(layer["stokes"], available):
                raise ValueError(f"its image has only Stokes {', '.join(available)}")
            label = f"Reading contours of {_in_message(layer)}{step}…"
            plane = layer["stokes"], layer.get("threshold", 5.0)
            if layer["source"] == "same" and self.current_wcs is None:
                # (without sky coordinates: read as the image itself was)
                box = self._layer_rms_box(layer, path)
                read = self._contour_job(
                    label, read_image, path, *plane, box, 0, None, self.sun_limit(), self._plane_read[1]
                )
                layer.update(contour_data=read.pix, loaded_path=path)
                return
            data, csys = self._load_contour_stokes(
                label,
                path,
                *plane,
                self._layer_rms_box(layer, path),
                self._load_target_size(),
                self._plane_read[1] if layer["source"] == "same" else layer.get("plane", 0),
            )
            layer.update(contour_data=data, contour_wcs=csys, loaded_path=path)
            if layer["source"] != "same" and not is_fits(path):
                keep_facts(path)  # (its time and its unit stand in the key)
        except Cancelled:
            raise
        except Exception as e:
            layer["why_not"] = reason(e, path or None)

    def _layer_rms_box(self, layer, path):
        """The box the noise of ``layer`` is measured in, in the pixels read
        of its file ``path`` (at a lower resolution every n-th): the image's noise box for the
        contours of the image itself, for those of another image the box that
        one would open with; unless the layer has a box of its own (in the
        pixels of the image shown, or of that other image)."""
        if layer["source"] == "same":
            return rms_box_of(layer, self.current_rms_box)
        size = sky_shape(path)
        factor = downsample_factor(size, self._load_target_size())
        own = rms_box_of(layer, ())
        if own:
            return tuple(round(v / factor) for v in own)
        return tuple(default_rms_box([-(-n // factor) for n in size]))

    def _load_contour_stokes(
        self, label, image_path, stokes, threshold, rms_box, target_size, plane=0
    ):
        """Contour data for a Stokes product (I/Q/U/V, X/I, L, Lfrac, PANG),
        of a cube's ``plane``: returns (data, the image's coordsys)."""
        pix, record = self._contour_job(
            label,
            read_contour_stokes,
            image_path,
            stokes,
            threshold,
            rms_box,
            target_size,
            self.sun_limit(),  # (the tab's: the layers have none of their own)
            plane,
        )
        return pix, coordsys_from_record(record)

    def draw_contours(self, ax):
        """Draw every enabled contour layer, and their legend."""
        options = self.contour_options
        layers = [layer for layer in self.contour_layers if layer.get("enabled", True)]

        handles = []
        self._contour_notes = []
        self.contours_drawn, self._contour_artists, self._drawn_at = [], [], {}
        self._contours_drawing = True
        try:
            with busy("Drawing contours…", self) as task:
                for index, layer in enumerate(layers):
                    task.update(label=f"Drawing contours of {_in_message(layer)}…")
                    if len(layers) > 1:
                        task.update(done=index, total=len(layers))
                    step = f" ({index + 1} of {len(layers)})" if len(layers) > 1 else ""
                    drawn = self._draw_contour_layer(ax, layer, step)
                    handles.extend(self._in_key(layer, drawn))
        finally:
            self._contours_drawing = False

        if handles and options.get("show_legend", True):
            legend = contour_legend(ax, handles, options, self._observation_datetime())
            legend._own_contour = all(self._goes_with_the_image(layer) for layer in layers)
            self._contour_artists.append(legend)
        if self._contour_notes:
            self.show_status_message(self.contour_note())

    def tell_contour_settings(self):
        """The card or the window of the contours, where one is open, says what is on the
        image now: other contours, or none."""
        for open_ in (self.overlay_cards.get("contours"), self.settings_windows.get("contours")):
            if open_ is not None and open_.isVisible():
                open_.show_image()

    def draw_contours_anew(self, ax):
        """The contours as they are set now in place of those on ``ax``, whose
        rest stays as it is."""
        for artist in self._contour_artists:
            if artist.axes is ax:
                artist.remove()
        self.contours_drawn, self._contour_artists, self._contour_notes = [], [], []
        if self.show_contours_checkbox.isChecked():
            self.draw_contours(ax)
            self.case_contours(ax)
        self.tell_contour_settings()

    @staticmethod
    def _goes_with_the_image(layer):
        """Whether the contours of ``layer`` are others for the next image: a
        picture of that passes without them (core/curtain.py)."""
        return layer["source"] == "same" or bool(layer.get("follows"))

    def _in_key(self, layer, drawn):
        """What the key has of ``layer``, of which the signs ``drawn`` are on
        the image: a line of theirs, with what they are of and their levels."""
        if not drawn:
            return []
        options = self.contour_options
        negative = options.get("legend_show_negative", False)
        drawn = drawn if negative or drawn == ["neg"] else drawn[:1]
        levels = []
        if options.get("legend_levels", True):
            above, below, scale = self._drawn_at[layer.get("id")]
            each = {"pos": (above, []), "neg": ([], below)} if negative else dict.fromkeys(drawn, (above, below))
            levels = [level_words(layer, *each[sign], self._levels_of(layer, scale)) for sign in drawn]
        name = None  # (of another image: which that is, and when it was taken)
        if layer["source"] == "same" and not layer.get("label"):
            name = self.contour_name_in_key(layer) or ("" if levels else product_words(layer["stokes"]))
        return legend_handles(layer, drawn, name=name, levels=levels)

    def _levels_of(self, layer, scale):
        """What the levels of ``layer`` are parts of, for level_words: said of
        another image, whose numbers stand nowhere else."""
        if layer["level_type"] == "absolute":
            return self.contour_unit(layer)
        return None if layer["source"] == "same" else (scale, self.contour_unit(layer))

    def contour_name_in_key(self, layer):
        """What the contours of ``layer`` are of, "" where there is no question."""
        if layer.get("label"):
            return layer["label"]
        if layer["source"] != "same":
            try:
                return in_legend(layer)[0]
            except Exception:  # (no image is chosen, or it is not there any more)
                return set_words(layer)
        composite, shown = self.shown_composite(), self.stokes_combo.currentText()
        words = []
        if composite is not None:  # (which of its images that is; its Stokes follows in any case)
            polarized = composite.facts.composite.kind == "polarization"
            words.append(self.own_name() if polarized else self.own_label(product=False))
        others = [each for each in self.contour_layers if each.get("enabled", True) and each.get("id") != layer.get("id")]
        if composite is None and any(each["source"] != "same" for each in others):
            words.append(facts_of(self.source_path()).source or "This image")
        if layer["stokes"] != shown or others and not words or composite is not None and layer["stokes"] != "I":
            words.append(product_words(layer["stokes"]))
        return " · ".join(words)

    def _draw_contour_layer(self, ax, layer, step=""):
        """Draw one layer; returns the signs ("pos"/"neg") it drew. ``step``
        follows its name if it has to be loaded first."""
        if layer.get("contour_data") is None:
            if self._contours_loading:
                return []  # (a redraw in the wait: the draw after it has them)
            # (one that failed before would only fail again, blocking the window)
            if not layer.get("why_not"):
                self._load_contour_layer(layer, step)
        if layer.get("contour_data") is None:
            return self._not_drawn(layer, layer.get("why_not"))

        # OPTIMIZATION: Fast path for same-image contours
        # When contour source is the current image, skip expensive metadata loading
        # since the data is already aligned
        is_same_image = layer["source"] == "same"
        # (its header is read again to place it)
        if not is_same_image and not os.path.exists(layer["loaded_path"]):
            return self._not_drawn(layer, _gone(layer["external_image"]))

        try:
            contour_data = layer["contour_data"]
            if not np.isfinite(contour_data).any():
                # (a ratio or an angle with nothing above its threshold)
                return self._not_drawn(layer, "it has no pixel above its threshold")
            abs_max = np.nanmax(np.abs(contour_data))

            rms = None
            if layer["level_type"] == "sigma":
                rms = box_rms(contour_data, self._layer_rms_box(layer, layer["loaded_path"]))
            pos_levels, neg_levels = contour_levels(layer, contour_data, abs_max, rms)
            low, high = np.nanmin(contour_data), np.nanmax(contour_data)
            scale = {"fraction": abs_max, "sigma": rms}.get(layer["level_type"], 1.0)
            above, below = ([level / scale for level in side if low < level < high] for side in (pos_levels, neg_levels))
            self._drawn_at[layer.get("id")] = above, below, scale
            if not above and not below:
                return self._not_drawn(
                    layer, f"none of its levels is among its values, {readable_number(low)} to {readable_number(high)}"
                )

            transform = None
            if not is_same_image and getattr(self, "_cached_wcs_obj", None) is not None:
                transform = self._contour_transform(layer)
            elif not is_same_image:
                self._note_contours(
                    f"Contours of {_in_message(layer)} are drawn pixel on pixel: "
                    + ("the image shown has no sky coordinates to place them by" if CASA_AVAILABLE else NO_COORDINATES)
                )
            if transform is None:
                return self._draw_aligned_contours(ax, layer, contour_data, pos_levels, neg_levels)
            return self._draw_transformed_contours(
                ax, layer, contour_data, transform, pos_levels, neg_levels
            )
        except Exception as e:
            logger.exception(f"Error drawing contours ({_in_message(layer)}): {e}")
            return self._not_drawn(layer, why_failed(e))

    def _draw_aligned_contours(self, ax, layer, contour_data, pos_levels, neg_levels):
        """Draw contours whose pixel grid is the base image's.

        Returns the signs ("pos"/"neg") that were drawn."""
        contour_data = self._downsample_contour_for_display(contour_data)
        display_contour_data = contour_data.transpose()
        # Pixel centres in base-image pixels (the image's pixel i is centred on i)
        ds_factor = self._contour_ds_factor
        rows = np.arange(display_contour_data.shape[0]) * ds_factor
        cols = np.arange(display_contour_data.shape[1]) * ds_factor
        args = (cols, rows, display_contour_data)
        drawn = []
        for levels, sign, label in (
            (pos_levels, "pos", "positive"),
            (neg_levels, "neg", "negative"),
        ):
            if self._draw_contour_set(ax, layer, args, {}, levels, sign, label):
                drawn.append(sign)
        return drawn

    def _draw_transformed_contours(
        self, ax, layer, contour_data, transform, pos_levels, neg_levels
    ):
        """Trace contours on the contour image's own pixel grid and map the
        lines onto the base image with ``transform``.

        Returns the signs ("pos"/"neg") that were drawn."""
        display_contour_data = contour_data.transpose()
        step = 1
        if self.contour_options.get("downsample", True):
            step = max(1, int(np.ceil(max(display_contour_data.shape) / 2048.0)))
        rows = np.arange(0, display_contour_data.shape[0], step)
        cols = np.arange(0, display_contour_data.shape[1], step)
        args = (cols, rows, display_contour_data[::step, ::step])
        kwargs = {"transform": transform + ax.transData}

        clip = None
        if not self.contour_options.get("show_full_extent", True):
            # Only within the base image extended by 25% on each side. A clip
            # box, so the usual clipping to the axes still applies too
            from matplotlib.transforms import Bbox, TransformedBbox

            width, height = self.current_image_data.shape
            clip = TransformedBbox(
                Bbox(
                    [
                        [-0.25 * width - 0.5, -0.25 * height - 0.5],
                        [1.25 * width - 0.5, 1.25 * height - 0.5],
                    ]
                ),
                ax.transData,
            )

        vertices = []
        drawn = []
        for levels, sign, label in (
            (pos_levels, "pos", "positive"),
            (neg_levels, "neg", "negative"),
        ):
            cs = self._draw_contour_set(ax, layer, args, kwargs, levels, sign, label)
            if cs is not None:
                drawn.append(sign)
                for artist in contour_artists(cs):
                    if clip is not None:
                        artist.set_clip_box(clip)
                    vertices.extend(p.vertices for p in artist.get_paths())

        vertices = np.concatenate(vertices) if vertices else np.empty((0, 2))
        width, height = self.current_image_data.shape
        inside = (
            np.isfinite(vertices).all(axis=1)
            & (vertices[:, 0] >= -0.5)
            & (vertices[:, 0] <= width - 0.5)
            & (vertices[:, 1] >= -0.5)
            & (vertices[:, 1] <= height - 0.5)
        )
        if len(vertices) and not inside.any():
            return self._not_drawn(
                layer, "none falls on this image. Are the two of the same part of the sky, at about the same time?"
            )
        return drawn

    def _draw_contour_set(self, ax, layer, args, kwargs, levels, sign, label):
        """Draw one set of contour levels; sign is "pos" or "neg".

        ``args``/``kwargs`` give the data (and coordinates/transform) for
        ``ax.contour``. Returns the ContourSet, or None.
        """
        if not levels or len(levels) == 0:
            return None
        style = dict(
            levels=levels,
            colors=layer.get(f"{sign}_color", "white"),
            linewidths=layer.get(f"{sign}_linewidth", 1.0),
            linestyles=layer.get(f"{sign}_linestyle", "-" if sign == "pos" else "--"),
        )
        try:
            # Contours never change which part of the image is shown (and the
            # view must be right at once: status messages let queued redraws
            # run in the middle of drawing)
            with view_kept(ax):
                cs = ax.contour(*args, **kwargs, **style)
            self.contours_drawn.append((layer, style))
            self._contour_artists.append(cs)

            # Add contour labels if enabled
            labels = ax.clabel(cs, inline=True, fontsize=8, fmt="%.2g") if layer.get("show_labels", False) else []
            if self._goes_with_the_image(layer):
                for artist in (*contour_artists(cs), *labels):
                    artist._own_contour = True
            return cs

        except Exception as e:
            logger.error(f"Error drawing {label} contours: {e}, levels: {levels}")
            self._note_contours(f"The {label} contours of {_in_message(layer)} not drawn: {why_failed(e)}")
            return None

    def shown_place(self):
        """Where the image shown lies, in the pixels it is drawn in: its
        layer_geometry.Place. ValueError, saying why, if no other image can
        be put on it."""
        header, path = self._cached_fits_header, self.imagename
        if header:  # (as those put on it: its axes are drawn without its equinox)
            return place_of(header, path=path).every(self._downsample)
        return place_of({}, self.current_image_data.shape, self._cached_wcs_obj, path, self._cached_csys_record)

    def _contour_place(self, layer):
        """The Place of the image ``layer`` was read from, in the pixels read."""
        path, shape, plane = layer["loaded_path"], layer["contour_data"].shape, layer.get("plane", 0)
        if is_fits(path):
            header = fits_header(path)
            place = place_of(header_of(header, header_planes(header), plane), path=path)
            return place.every(downsample_factor(place.shape, max(shape)))
        info = casa_info(path)
        info = info_of(info, casa_planes(info), plane)
        wcs = self._build_display_wcs(layer["contour_wcs"], False, None, info.coordsys(), info.summary)
        if wcs is None:
            raise ValueError("the coordinates of its image could not be read")
        return place_of({}, shape, wcs, path, info.csys_record)

    def _contour_transform(self, layer):
        """What takes the pixels of the contours of ``layer`` to those of the
        image shown: a matplotlib Transform, None if they are the same.
        ValueError, saying why, if they cannot be put on it."""
        place, shown = self._contour_place(layer), self.shown_place()
        mapping = mapping_onto(place, shown)
        if place.shows_the_sun and shown.shows_the_sun and None in (place.observer, shown.observer):
            self._note_contours(
                f"Contours of {_in_message(layer)} placed without knowing who saw the "
                f"{'other image' if shown.observer else 'image shown'}, and when: they may be offset"
            )
        return None if mapping is None else PixelToPixel(mapping)

    def _downsample_contour_for_display(self, contour_data):
        """Downsample large contour data that is aligned with the base image."""
        # Handle manual downsampling for "Same Image" or aligned images
        # This ensures large images are still downsampled for performance
        self._contour_ds_factor = 1  # Default
        if self.contour_options.get("downsample", True):
            max_dim = max(contour_data.shape)
            if max_dim > 2048:
                factor = int(np.ceil(max_dim / 2048.0))
                logger.info(
                    f"Downsampling aligned contour by {factor}x (original size: {contour_data.shape})"
                )
                # Simple slicing is sufficient for aligned data
                contour_data = contour_data[::factor, ::factor]
                self._contour_ds_factor = factor
        return contour_data
