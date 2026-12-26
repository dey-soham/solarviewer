"""
Keeping the panes of a compare page together (core/compare.py).

Panes follow each other, each way switchable in the popover of the
Synced button, among the panes linked (the toggle in a pane's header)
whose coordinate frame is the moved pane's (RA/Dec with RA/Dec, Solar XY
with Solar XY; the sky position is what is matched, so an image in the
other frame keeps its own view):

- zoom & pan: when a pane's view settles, the others show the same sky
  area (the same centre and angular extent);
- the cursor crosshair: the mouse in one pane draws a crosshair at the
  same sky position in every linked pane, and the inspector lists the
  value under it in each;
- frame stepping: with next, previous, first or last in one pane every
  linked pane (whatever its frame) goes to its own image nearest in time,
  or, where that does not tell (PaneTimeline.beside), the same way through
  its own folder;
- the intensity range: a range given to one pane goes to the linked
  panes showing the same Stokes product in the same unit;
- a region drawn in one pane is drawn at the same sky position in the
  panes following it, each with its own statistics.
"""

import logging
import math
from contextlib import contextmanager

import numpy as np
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor, QPen
from PyQt5.QtWidgets import (
    QCheckBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..dialogs.form import readable_number
from ..processing.fits_io import IMAGE
from ..tools.geometry import pixel_at
from ..tools.preview import contrast_colors, halo_pen, measure_preview
from ..ui.activity import begin_activity
from ..ui.busy import busy
from ..ui.styles import SPACE_L, SPACE_M
from ..ui.widgets import Popover, kicker, kicker_row, link_button, rule, toggle_row
from ..processing.regions import with_its_pixels
from ..processing.sky_view import snap as _snap
from ..processing.sky_view import unit_scales as _unit_scales
from ..processing.sky_view import wcs_kind

logger = logging.getLogger(__name__)

LETTERS = "ABCDEF"
FRAME_NAMES = {"radec": "RA/Dec", "solar": "Solar XY"}
# The ways panes follow each other: key, the popover's words, on at first
SYNC_WAYS = (
    ("view", "Zoom & pan", True),
    ("cursor", "Cursor crosshair", True),
    ("frames", "Frame stepping", False),
    ("range", "Intensity range", False),
)
# A new image is shown whole where the view of the others is fewer of its
# pixels across: a radio image beside a cutout of an active region
FEWEST_PIXELS = 12


def has_steps(pane):
    """Whether ``pane`` has another image in its file list to go to, or another
    plane."""
    before, after = pane._neighbours()
    return before >= 0 or after < len(pane._file_list) or pane.plane_count > 1


# ------------------------------------------------------------ sky positions
def _axes_wcs(pane):
    """(the image's axes, its 2D WCS or None), or (None, None) without an image."""
    nav = getattr(pane, "_nav_axes", None)
    ax = nav() if nav is not None else None
    if ax is None:
        return None, None
    wcs = getattr(ax, "wcs", None)
    if wcs is None or getattr(wcs, "naxis", 0) < 2:
        return ax, None
    return ax, wcs


def frame_kind(pane):
    """"radec", "solar", or None for an image without a sky frame."""
    _ax, wcs = _axes_wcs(pane)
    return wcs_kind(wcs)


def to_world(pane, x, y):
    """The sky position (lon, lat) in degrees at pixel (x, y), or None."""
    _ax, wcs = _axes_wcs(pane)
    if wcs is None:
        return None
    try:
        lon, lat = wcs.pixel_to_world_values(x, y)
        sx, sy = _unit_scales(wcs)
        lon, lat = float(lon) * sx, float(lat) * sy
    except Exception:
        return None
    if not (math.isfinite(lon) and math.isfinite(lat)):
        return None
    return lon, lat


def to_pixel(pane, lon, lat):
    """The pixel (x, y) at the sky position (lon, lat) in degrees, or None."""
    _ax, wcs = _axes_wcs(pane)
    if wcs is None:
        return None
    try:
        sx, sy = _unit_scales(wcs)
        x, y = wcs.world_to_pixel_values(lon / sx, lat / sy)
        x, y = float(x), float(y)
    except Exception:
        return None
    if not (math.isfinite(x) and math.isfinite(y)):
        return None
    return x, y


def pixel_scales(pane):
    """Degrees per pixel along x and y, or None."""
    from astropy.wcs.utils import proj_plane_pixel_scales

    _ax, wcs = _axes_wcs(pane)
    if wcs is None:
        return None
    try:
        scales = proj_plane_pixel_scales(wcs)
        sx, sy = _unit_scales(wcs)
        return abs(float(scales[0])) * sx, abs(float(scales[1])) * sy
    except Exception:
        return None


def _image_key(pane):
    """What identifies the image ``pane`` draws and its WCS, or None."""
    _ax, wcs = _axes_wcs(pane)
    data = pane.current_image_data
    if wcs is None or data is None:
        return None
    return (id(wcs), data.shape[0], data.shape[1], tuple(np.asarray(wcs.wcs.crval, dtype=float)[:2]))


def _outline(pane, per_edge=16):
    """Sky positions (lon, lat arrays in degrees, NaN off the sphere) along
    the border of ``pane``'s image and at its centre."""
    _ax, wcs = _axes_wcs(pane)
    width, height = pane.current_image_data.shape[:2]
    xs = np.linspace(-0.5, width - 0.5, per_edge)
    ys = np.linspace(-0.5, height - 0.5, per_edge)
    x = np.concatenate([xs, xs, np.full(per_edge, -0.5), np.full(per_edge, width - 0.5), [(width - 1) / 2]])
    y = np.concatenate([np.full(per_edge, -0.5), np.full(per_edge, height - 0.5), ys, ys, [(height - 1) / 2]])
    sx, sy = _unit_scales(wcs)
    with np.errstate(all="ignore"):
        lon, lat = wcs.pixel_to_world_values(x, y)
    return np.asarray(lon, dtype=float) * sx, np.asarray(lat, dtype=float) * sy


def _lands_in(source, target):
    """Whether any point of ``source``'s outline falls on ``target``'s image."""
    lon, lat = _outline(source)
    _ax, wcs = _axes_wcs(target)
    width, height = target.current_image_data.shape[:2]
    sx, sy = _unit_scales(wcs)
    with np.errstate(all="ignore"):
        x, y = wcs.world_to_pixel_values(lon / sx, lat / sy)
        inside = (x >= -0.5) & (x <= width - 0.5) & (y >= -0.5) & (y <= height - 0.5)
    return bool(np.any(inside))


def separation(first, second):
    """The angle in degrees between two sky positions (lon, lat) in degrees."""
    lon1, lat1, lon2, lat2 = map(math.radians, (*first, *second))
    a = (math.sin((lat2 - lat1) / 2) ** 2
         + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2)
    return math.degrees(2 * math.asin(min(1.0, math.sqrt(a))))


_APART = {}  # (image key, image key) -> degrees apart or None


def apart(pane, other):
    """How far apart (degrees, centre to centre) the images of two panes
    in the same frame are when they share no sky: no part of either's
    border lands on the other. None when they overlap, or either has no
    sky frame."""
    keys = (_image_key(pane), _image_key(other))
    if None in keys:
        return None
    if keys in _APART:
        return _APART[keys]
    found = None
    try:
        if not (_lands_in(pane, other) or _lands_in(other, pane)):
            centres = []
            for p in (pane, other):
                width, height = p.current_image_data.shape[:2]
                centres.append(to_world(p, (width - 1) / 2, (height - 1) / 2))
            if None not in centres:
                found = separation(*centres)
    except Exception:
        logger.debug("Could not tell whether two panes overlap", exc_info=True)
    if len(_APART) > 256:
        _APART.clear()
    _APART[keys] = found
    return found


def format_angle(degrees):
    """An angle the way a person says it: 35.2°, 12.5′ or 40″."""
    if degrees >= 1:
        return f"{degrees:.1f}°"
    if degrees * 60 >= 1:
        return f"{degrees * 60:.1f}′"
    return f"{degrees * 3600:.0f}″"


def value_at(pane, x, y):
    """The image's value at pixel (x, y), or None off the image (and while
    another one is on the screen, core/playback.py)."""
    data = pane.current_image_data if pane.passing is None else None
    pixel = pixel_at(x, y, data.shape) if data is not None else None
    if pixel is None:
        return None
    value = data[pixel]
    return None if value is np.ma.masked else float(value)


def format_value(value):
    """The value under the cursor, with no unit: the row is a glance across
    the panes, and the unit is at the top of the inspector."""
    if value is None or not math.isfinite(value):
        return "—"
    return readable_number(value)


def region_in(leader, region, pane):
    """Where ``leader``'s ``region`` is in ``pane``, by way of the sky:
    (corners, angle) in ``pane``'s pixels, or None. It turns as the
    pixels do."""
    # Its centre and the ends of its two half-axes
    x1, y1, x2, y2 = region.corners
    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
    t = math.radians(region.angle)
    a, b = (x2 - x1) / 2, (y2 - y1) / 2
    points = [(cx, cy), (cx + a * math.cos(t), cy + a * math.sin(t)), (cx - b * math.sin(t), cy + b * math.cos(t))]
    pixels = []
    for x, y in points:
        world = to_world(leader, x, y)
        pixel = to_pixel(pane, *world) if world is not None else None
        if pixel is None:
            return None
        pixels.append(pixel)
    middle = cx, cy
    (cx, cy), (ax, ay), (bx, by) = pixels
    width, height = 2 * math.hypot(ax - cx, ay - cy), 2 * math.hypot(bx - cx, by - cy)
    placed = cx, cy, width, height, math.degrees(math.atan2(ay - cy, ax - cx))
    if region.shape == "rect":
        placed = with_its_pixels((*middle, 2 * a, 2 * b, region.angle), placed)
    cx, cy, width, height, angle = placed
    # The sky round trip lands a hair off a pixel (and a whole degree): land
    # on it, for the copy to be the same box
    corners = tuple(map(_snap, (cx - width / 2, cy - height / 2, cx + width / 2, cy + height / 2)))
    return corners, _snap(angle)


# ---------------------------------------------------------------- the sync
class PaneSync:
    """What keeps a page's panes together; the page calls it as things
    happen in a pane."""

    def __init__(self, page):
        self.page = page
        self.on = {key: default for key, _words, default in SYNC_WAYS}
        self._busy = False
        self._joining = None
        self.note = ""  # what the last pane to open had to say of its view
        self._stepping = None  # the pane stepping, whose followers step next
        self._left = None  # the frequency the last to step was at before

    # ------------------------------------------------------------ who
    def can_follow(self, pane, leader):
        """Whether ``pane`` follows ``leader``: both linked, with images in
        the same sky frame that share some sky."""
        if pane is leader or not (pane.linked and leader.linked):
            return False
        if pane.current_image_data is None or leader.current_image_data is None:
            return False
        kind = frame_kind(leader)
        if kind is None or frame_kind(pane) != kind:
            return False
        return apart(pane, leader) is None  # no sky in common: nothing to follow

    def followers(self, leader):
        return [pane for pane in self.page.panes if self.can_follow(pane, leader)]

    def in_sync(self):
        """The panes in sync with the active pane, the active pane among them."""
        active = self.page.active_pane
        if active is None or not active.linked or active.current_image_data is None:
            return []
        return [pane for pane in self.page.panes if pane is active or self.can_follow(pane, active)]

    def in_range(self):
        """The panes in one range with the active pane, that among them: those
        whose image has its product and unit, in whichever sky frame."""
        active = self.page.active_pane
        key = active.range_key() if active is not None and active.linked else None
        if not self.on["range"] or key is None or not self._takes_range(active, key):
            return []
        return [pane for pane in self.page.panes if pane.linked and self._takes_range(pane, key)]

    def shared(self):
        """[(what panes share, in words; those panes)], the active one among
        them. One sky frame is needed for the zoom and the crosshair alone, and
        the range is for what it is of."""
        active, by_place = self.page.active_pane, self.in_sync()
        leads = active is not None and has_steps(active)
        stepping = [active, *self.stepping_with(active, has_steps)] if leads else []
        who = {
            "view": by_place, "cursor": by_place, "frames": [pane for pane in self.page.panes if pane in stepping],
            "range": self.in_range(),
        }
        found = []
        for key, words, _default in SYNC_WAYS:
            if self.on[key] and len(who[key]) > 1:
                alike = next((ways for ways, panes in found if panes == who[key]), None)
                if alike is None:
                    found.append(([words.lower()], who[key]))
                else:
                    alike.append(words.lower())
        return [(", ".join(ways), panes) for ways, panes in found]

    # ----------------------------------------------------------- view
    def view_settled(self, leader):
        """``leader``'s view is still: the panes following it show the same
        sky area."""
        if leader is self._joining or not getattr(leader, "linked", False):
            return
        ax = leader._nav_axes()
        if ax is None:
            return
        synced = getattr(leader, "_synced_view", None)
        if synced is not None and np.allclose(synced, (ax.get_xlim(), ax.get_ylim()), rtol=0, atol=1e-6):
            return  # the view this pane was given: an echo, not a move
        self.share_view(leader)

    def share_view(self, leader):
        """The panes following ``leader`` show the sky area it shows."""
        leader._synced_view = None  # (its own from now on: back at one it was given, it leads the others there)
        self._give_view(leader, self.followers(leader))

    def _give_view(self, leader, panes):
        """``panes`` show the sky area ``leader`` shows."""
        if not self.on["view"] or self._busy:
            return
        ax = leader._nav_axes()
        if ax is None:
            return
        xlim, ylim = ax.get_xlim(), ax.get_ylim()
        world = to_world(leader, (xlim[0] + xlim[1]) / 2, (ylim[0] + ylim[1]) / 2)
        scales = pixel_scales(leader)
        if world is None or scales is None:
            return
        half_w = abs(xlim[1] - xlim[0]) * scales[0] / 2
        half_h = abs(ylim[1] - ylim[0]) * scales[1] / 2
        self._busy = True
        try:
            for pane in panes:
                centre = to_pixel(pane, *world)
                pane_scales = pixel_scales(pane)
                pane_ax = pane._nav_axes()
                if centre is None or pane_scales is None or pane_ax is None:
                    continue
                cx, cy = centre
                hw, hh = half_w / pane_scales[0], half_h / pane_scales[1]
                if not (hw > 0 and hh > 0):
                    continue
                pane._stop_view_anim()
                pane._set_view(pane_ax, (cx - hw, cx + hw), (cy - hh, cy + hh))
                pane._synced_view = (pane_ax.get_xlim(), pane_ax.get_ylim())
        finally:
            self._busy = False

    # ---------------------------------------------------------- joins
    @contextmanager
    def joining(self, pane):
        """``pane`` opens an image: meanwhile it does not lead (its first
        view and range are no move of the user's), and once open it takes
        the view and range of the linked panes it can follow."""
        outer, self._joining = self._joining, pane
        try:
            yield
        finally:
            self._joining = outer
        note = ""
        if outer is None and pane.current_image_data is not None and pane.linked:
            note = self.joined(pane)
        if outer is None:
            # After "Loaded …": the image may have no sky in common with the rest
            self.note = self.page.unfollowed_note() or note
            if self.note:
                pane.show_status_message(self.note)

    def joined(self, pane):
        """``pane`` has a new image: it is reprojected to the sky frame of
        the panes it follows if it is in the other one, then shows what
        they show (the active one first). Returns what there is to say of it."""
        others = self._others(pane)
        self._take_frame(pane, others)
        viewer = next((p for p in others if self.can_follow(pane, p)), None)
        note = ""
        if viewer is not None:
            across = self._pixels_in_view(viewer, pane)
            if across >= FEWEST_PIXELS:
                self._give_view(viewer, [pane])
            elif self.on["view"]:
                shown = f"{across:.0f} pixels" if across >= 1.5 else "one pixel"
                note = f"{self.page.letter(pane)} is shown whole: what {self.page.letter(viewer)} shows is {shown} of it"
            self.give_regions(viewer, pane)
        self._take_range(pane)
        return note

    def _others(self, pane):
        """The panes but for ``pane``, the active one first."""
        others = [other for other in self.page.panes if other is not pane]
        return sorted(others, key=lambda other: other is not self.page.active_pane)

    @staticmethod
    def _pixels_in_view(leader, pane):
        """How many pixels of ``pane``'s image the view of ``leader`` is across,
        along its longer side."""
        ax, scales, own = leader._nav_axes(), pixel_scales(leader), pixel_scales(pane)
        if ax is None or scales is None or own is None or not all(own):
            return math.inf  # (it cannot be told)
        return max(np.ptp(limits) * scale / size for limits, scale, size in zip((ax.get_xlim(), ax.get_ylim()), scales, own))

    def _take_frame(self, pane, others):
        """``pane`` goes into the sky frame of the first linked pane of
        ``others`` with one, reprojected as the RA/Dec | Solar XY control
        would (meanwhile it still leads nobody)."""
        kind = frame_kind(pane)
        wanted = next(
            (frame_kind(p) for p in others
             if p.linked and p.current_image_data is not None and frame_kind(p) is not None),
            None,
        )
        if kind is None or wanted is None or kind == wanted or not pane.hpc_btn.isEnabled():
            return
        outer, self._joining = self._joining, pane
        try:
            # The conversion, then a second load and a draw, as one wait
            with begin_activity("Matching the other panes' sky frame…", self.page, blocking=False):
                pane.show_view(frame=wanted, quiet=True)
        finally:
            self._joining = outer

    # --------------------------------------------------------- cursor
    def cursor_moved(self, leader, x, y):
        """The mouse is at pixel (x, y) of ``leader``: a crosshair there in
        the panes following it, and the value under it in each pane."""
        page = self.page
        world = to_world(leader, x, y)
        values = {}
        for pane in page.panes:
            if pane is leader:
                position = (x, y)
            elif world is not None and self.can_follow(pane, leader):
                position = to_pixel(pane, *world)
            else:
                position = None
            if position is None:
                self._hide_crosshair(pane)
                values[pane] = None
                continue
            # No crosshair under the pointer itself: it is in the way of
            # what the mouse draws there (a region, say) and says nothing
            if pane is not leader and self.on["cursor"] and leader.linked and pane.linked:
                self._show_crosshair(pane, *position)
            else:
                self._hide_crosshair(pane)
            values[pane] = value_at(pane, *position)
        page.cursor_values.show_values(values)

    def cursor_left(self):
        for pane in self.page.panes:
            self._hide_crosshair(pane)
        self.page.cursor_values.clear()

    def canvas_drawn(self, pane):
        """A pane drawn afresh: its crosshair (a picture over it) is stale,
        and so are the values under the mouse, over whichever pane it is."""
        self._hide_crosshair(pane)
        for leader in self.page.panes:
            at = leader.mouse_position()
            if at is not None:
                self.cursor_moved(leader, *at)
                break

    # --------------------------------------------------------- frames
    def stepping_with(self, leader, can=lambda pane: pane._file_list):
        """The panes that step to another file with ``leader``, or that
        ``can`` step otherwise."""
        if not self.on["frames"] or not leader.linked:
            return []
        return [
            pane
            for pane in self.page.panes
            if pane is not leader and pane.linked and can(pane)
        ]

    @contextmanager
    def at_once(self, panes):
        """``panes`` go over to other images together: of several, none leads
        the others meanwhile, and the active one has the last word."""
        outer, self._busy = self._busy, self._busy or len(panes) > 1
        active = self.page.active_pane if len(panes) > 1 else None
        if active is not None:
            active.last_word = ""
        try:
            yield
        finally:
            self._busy = outer
        self._say_again(active)

    @staticmethod
    def _say_again(pane):
        """The status bar has the last word of ``pane`` again, after those of
        the panes that went along with it."""
        if pane is not None and pane.last_word:
            pane.show_status_message(pane.last_word, flush=False)

    @contextmanager
    def stepping(self, leader):
        """``leader`` steps to another file. With the panes about to step
        too (frame_stepped), its new range is not given to the images they
        are leaving: they take it with their own step."""
        self._left = leader.timeline.frequency
        hold = self.on["frames"] and self.on["range"] and not self._busy and leader.linked
        if hold:
            self._stepping = leader
        try:
            yield
        finally:
            if hold:
                self._stepping = None

    def frame_stepped(self, leader, kind):
        """``leader`` stepped to another file: the linked panes go to the
        image that goes with its, or the same way through their own folders."""
        player, left = self.page.player, self._left
        source = player.source(leader)
        here = source.here()

        def step(pane):
            its = player.source(pane)
            turn = next((pane._file_list[place] for place in pane._places_ahead(kind)), its.here())
            to = its.beside(source, here, turn, left)
            if to == its.here():
                return False  # (it is beside that already)
            if isinstance(to, int):
                return pane.show_plane(to)
            place = -1 if to == turn else pane.place_in_list(to)
            return getattr(pane, f"_on_{kind}_file")() if place < 0 else pane._load_file_index(place, kind=IMAGE)

        self._step_too(leader, step)

    def plane_stepped(self, leader, by):
        """``leader`` went ``by`` planes on in its cube: the linked panes
        that show a cube go as far in theirs, if that has so many."""
        self._step_too(
            leader, lambda pane: pane.step_plane(by), lambda pane: 0 <= pane.plane_on_screen() + by < pane.plane_count
        )

    def _step_too(self, leader, step, *can):
        """The panes ``stepping_with`` the ``leader`` do ``step`` after it,
        until one is cancelled (a step returning None): Cancel stops the
        group, not one pane of it. With the range shared, they open in the
        leader's range. The last word is the leader's, or that of one that
        could not go along."""
        if not self.on["frames"] or self._busy or not leader.linked:
            return
        panes = self.stepping_with(leader, *can)
        shown = leader._shown_display() if self.on["range"] else None
        self._busy, tells = True, leader
        task = begin_activity(None, self.page, blocking=False)
        try:
            for index, pane in enumerate(panes, start=1):
                task.update(label=f"Stepping the linked panes ({index} of {len(panes)})…")
                pane._given_range, pane.last_word = shown, ""
                try:
                    stepped = step(pane)
                finally:
                    pane._given_range = None
                if not stepped and pane.last_word:
                    tells = pane
                if stepped is None:
                    break
        finally:
            task.finish()
            self._busy = False
        if shown is not None:
            # (the panes that had no file to step to, or took no range)
            others = [pane for pane in self.page.panes if pane is not leader and pane.linked]
            self._give_range(shown[1], shown[2], shown[0], others)
        self._say_again(tells)

    # ---------------------------------------------------------- range
    def range_changed(self, leader, vmin, vmax):
        """``leader`` is shown with this range: the linked panes showing
        the same Stokes product in the same unit take it."""
        if leader is self._joining or leader is self._stepping or not leader.linked:
            return
        if leader.painted_composite() is not None:
            return  # (its image, whose range that is, is not on screen)
        panes = [pane for pane in self.page.panes if pane is not leader and pane.linked]
        self._give_range(vmin, vmax, leader.range_key(), panes)

    def share_range(self, leader):
        """The linked panes that the range of ``leader`` is for have it."""
        shown = getattr(leader, "_last_norm_params", None)
        if shown is not None and leader.current_image_data is not None:
            self.range_changed(leader, *shown[:2])

    def _take_range(self, pane):
        """``pane`` has the range of the linked panes, the active one's first,
        that is for what it shows."""
        key = pane.range_key()
        for other in self._others(pane):
            shown = getattr(other, "_last_norm_params", None)
            if other.linked and shown is not None and self._takes_range(other, key):
                self._give_range(*shown[:2], key, [pane])
                return

    def _give_range(self, vmin, vmax, key, panes):
        """``panes`` whose images the range is of (``key``, a pane's
        range_key) are shown from vmin to vmax."""
        if not self.on["range"] or self._busy:
            return
        panes = [pane for pane in panes if self._needs_range(pane, vmin, vmax, key)]
        if not panes:
            return
        self._busy = True
        try:
            with busy("Matching the range…", self.page) as task:
                for index, pane in enumerate(panes):
                    if len(panes) > 1:
                        task.update(done=index, total=len(panes))
                    pane.show_range(vmin, vmax)
                    pane.show_range_preset(None)
                    pane.update_display()
        finally:
            self._busy = False

    @staticmethod
    def _takes_range(pane, key):
        """Whether a range that is of ``key`` (a pane's range_key) is one for
        what ``pane`` shows."""
        return pane.current_image_data is not None and pane.range_key() == key and pane.painted_composite() is None

    def _needs_range(self, pane, vmin, vmax, key):
        if not self._takes_range(pane, key):
            return False
        shown = getattr(pane, "_last_norm_params", None)
        # (one that was given to another pane is as its Min and Max say it: no other range)
        return shown is None or [f"{end:.6g}" for end in shown[:2]] != [f"{end:.6g}" for end in (vmin, vmax)]

    # -------------------------------------------------------- regions
    def region_added(self, leader, region, select=True):
        """``region`` was drawn on ``leader``: the panes following it get a
        copy at the same sky position (sharing its key; with ``select``,
        selected), each measuring its own image; the page's tables follow."""
        if self._busy or not leader.linked:
            return
        self._busy = True
        try:
            for pane in self.followers(leader):
                if pane.region_by_key(region.key) is not None:
                    continue  # (it has its copy)
                place = region_in(leader, region, pane)
                if place is not None:
                    corners, angle = place
                    pane.add_region(
                        region.shape, corners, key=region.key, angle=angle, follow=False, select=select, name=region.name
                    )
        finally:
            self._busy = False

    def region_changed(self, leader, region):
        """``region`` was moved, resized, turned or renamed on ``leader``: its
        copies in the panes following it follow, each measured again."""
        if self._busy or not leader.linked:
            return
        self._busy = True
        try:
            for pane in self.followers(leader):
                copy = pane.region_by_key(region.key)
                if copy is not None:  # (where the pane cannot have it on the sky, it stays)
                    place = region_in(leader, region, pane) or (copy.corners, copy.angle)
                    pane.edit_region(copy, *place, follow=False, name=region.name)
        finally:
            self._busy = False

    def give_regions(self, source, pane):
        """``pane`` (following ``source``) shows ``source``'s regions: its
        copies of them go where they are on the sky, those it lacks are
        copied, and it selects what ``source`` selects. Its own regions,
        drawn while it went its own way, stay."""
        if self._busy or not source.regions or not self.can_follow(pane, source):
            return
        self._busy = True
        try:
            for region in source.regions:
                place = region_in(source, region, pane)
                if place is None:
                    continue
                corners, angle = place
                copy = pane.region_by_key(region.key)
                if copy is None:
                    pane.add_region(
                        region.shape, corners, key=region.key, angle=angle, follow=False, select=False, name=region.name
                    )
                else:
                    pane.edit_region(copy, corners, angle, follow=False, name=region.name)
            chosen = source.selected_region
            pane.select_region(pane.region_by_key(chosen.key) if chosen else None, follow=False)
        finally:
            self._busy = False

    def linked(self, pane):
        """``pane`` was linked: it and the panes it follows show the same sky
        area and the same regions, in one range where that is shared. It takes
        theirs (the active pane's, or if it is the active one the first pane's
        it follows), and they take the regions only it has."""
        self._take_range(pane)
        source = next((other for other in self._others(pane) if self.can_follow(pane, other)), None)
        if source is None:
            return
        self._give_view(source, [pane])
        self.give_regions(source, pane)
        theirs = {region.key for region in source.regions}
        for region in pane.regions:
            if region.key not in theirs:
                self.region_added(pane, region, select=False)

    def region_selected(self, leader, region):
        """``region`` (or none) was selected on ``leader``: the panes
        following it select their copy of it (or none)."""
        if self._busy or not leader.linked:
            return
        self._busy = True
        try:
            for pane in self.followers(leader):
                pane.select_region(pane.region_by_key(region.key) if region else None, follow=False)
        finally:
            self._busy = False

    def region_deleted(self, leader, key):
        """The region ``key`` was deleted on ``leader``: so are its copies
        in the panes following it."""
        if self._busy or not leader.linked:
            return
        self._busy = True
        try:
            for pane in self.followers(leader):
                copy = pane.region_by_key(key)
                if copy is not None:
                    pane.delete_region(copy, follow=False)
        finally:
            self._busy = False

    def _show_crosshair(self, pane, x, y):
        if pane._measuring_now():
            return  # the ruler or profile draws there
        ax = pane._nav_axes()
        if ax is None:
            return
        xlim, ylim = ax.get_xlim(), ax.get_ylim()
        line, halo = contrast_colors(pane)
        pen = QPen(QColor(line), 1.0, Qt.SolidLine, Qt.FlatCap)
        colour = pen.color()
        colour.setAlphaF(0.85)
        pen.setColor(colour)
        measure_preview(pane).show_lines(
            ax,
            [((x, ylim[0]), (x, ylim[1]), pen), ((xlim[0], y), (xlim[1], y), pen)],
            halo_pen(halo, 1.0),
        )
        pane._crosshair_shown = True

    def _hide_crosshair(self, pane):
        if getattr(pane, "_crosshair_shown", False):
            pane._crosshair_shown = False
            if not pane._measuring_now():
                measure_preview(pane).end()


# ------------------------------------------------------------- the widgets
class SyncPopover(Popover):
    """The Synced button's popover: the ways panes follow each other,
    which panes are in sync, Sync all."""

    def __init__(self, page, parent=None):
        super().__init__(parent)
        self._page = page
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE_L, SPACE_M, SPACE_L, SPACE_M)
        layout.setSpacing(8)
        layout.addWidget(kicker("Panes follow each other on"))
        self.switches = {}
        for key, words, _default in SYNC_WAYS:
            switch = QCheckBox(words.replace("&", "&&"))  # (one alone underlines the next letter)
            switch.setObjectName("Switch")
            switch.setChecked(page.sync.on[key])
            switch.toggled.connect(lambda on, key=key: page.set_sync(key, on))
            self.switches[key] = switch
            layout.addWidget(toggle_row(switch))
        layout.addSpacing(2)
        layout.addWidget(rule())
        foot = QHBoxLayout()
        foot.setContentsMargins(0, 0, 0, 0)
        foot.setSpacing(6)
        in_sync = QLabel("In sync")
        in_sync.setObjectName("Hint")
        foot.addWidget(in_sync)
        self._badges = QHBoxLayout()
        self._badges.setSpacing(4)
        foot.addLayout(self._badges)
        foot.addStretch()
        self.all_button = link_button("Sync all", page.sync_all)
        foot.addWidget(self.all_button)
        layout.addLayout(foot)

    def refresh(self):
        """The badges of the panes in sync, and whether Sync all has work."""
        while self._badges.count():
            widget = self._badges.takeAt(0).widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        page = self._page
        letters = [page.letter(pane) for pane in page.sync.in_sync()]
        for letter in letters:
            badge = QLabel(letter)
            badge.setObjectName("PaneBadge")
            badge.setProperty("letter", letter)
            self._badges.addWidget(badge)
        if not letters:
            none = QLabel("none")
            none.setObjectName("Meta")
            self._badges.addWidget(none)
        for key, switch in self.switches.items():
            switch.blockSignals(True)
            switch.setChecked(page.sync.on[key])
            switch.blockSignals(False)
        self.all_button.setEnabled(any(not pane.linked for pane in page.panes))

    def show_above(self, button):
        self.refresh()
        self.adjustSize()
        self.place_over(button, self.sizeHint().height())
        self.show()


class CursorValues(QFrame):
    """Pinned under the cursor readout while there is more than one pane:
    the value under the cursor in each pane."""

    def __init__(self, page, parent=None):
        super().__init__(parent)
        self.setObjectName("Pinned")
        self._page = page
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 8, 14, 10)
        layout.setSpacing(6)
        row, self.note = kicker_row("Values at cursor", "")
        layout.addWidget(row)
        self._grid = QGridLayout()
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(12)
        self._grid.setVerticalSpacing(3)
        layout.addLayout(self._grid)
        self._cells = {}  # pane -> the label with its value
        self._captions = {}  # pane -> that with what it shows
        self.hide()

    def rebuild(self):
        """A cell per pane: its badge, what it shows, the value."""
        while self._grid.count():
            widget = self._grid.takeAt(0).widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self._cells, self._captions = {}, {}
        for index, pane in enumerate(self._page.panes):
            letter = self._page.letter(pane)
            cell = QWidget()
            cell_layout = QHBoxLayout(cell)
            cell_layout.setContentsMargins(0, 0, 0, 0)
            cell_layout.setSpacing(6)
            badge = QLabel(letter)
            badge.setObjectName("PaneBadge")
            badge.setProperty("letter", letter)
            cell_layout.addWidget(badge)
            caption = self._captions[pane] = QLabel()
            caption.setObjectName("Meta")
            cell_layout.addWidget(caption)
            cell_layout.addStretch()
            value = QLabel("—")
            value.setObjectName("Mono")
            cell_layout.addWidget(value)
            self._grid.addWidget(cell, index // 2, index % 2)
            self._cells[pane] = value
        self._grid.setColumnStretch(0, 1)
        self._grid.setColumnStretch(1, 1)
        self.name_images()
        self.clear()

    def name_images(self):
        """Beside each badge, what tells the image on that pane's screen from
        the others (the same frequency beside every one says nothing)."""
        from .compare import pane_tags

        tags = pane_tags(list(self._captions))
        # (its time, or its frequency if that tells more of them apart)
        part = max((-1, 0), key=lambda place: len({tag.split(" · ")[place] for tag in tags.values()}))
        for pane, tag in tags.items():
            self._captions[pane].setToolTip(tag)
            if len(tag) > 14:  # (room for the value beside it)
                tag = tag.split(" · ")[part]
            if len(tag) > 14:  # ("13:25:05 −…", of a difference)
                tag = f"{tag[:11].rstrip()}…"
            self._captions[pane].setText(tag)

    def show_values(self, values):
        """``values``: pane -> value (None off that image or out of sync)."""
        for pane, label in self._cells.items():
            label.setText(
                format_value(values.get(pane))
            )
        self._note_sync()

    def clear(self):
        for label in self._cells.values():
            label.setText("—")
        self._note_sync()

    def _note_sync(self):
        page = self._page
        out = [
            page.letter(pane)
            for pane in page.panes
            if pane not in page.sync.in_sync()
        ]
        self.note.setText(f"{', '.join(out)} not in sync" if out else "")


def sync_button(page):
    """The canvas bar's Synced button, opening the popover. (A tool button is
    never squeezed in a crowded bar, as a NavButton is.)"""
    button = QToolButton()
    button.setAutoRaise(True)
    button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
    button.setToolTip("How the panes follow each other, and which do")
    button.clicked.connect(lambda: page.sync_popover.show_above(button))
    return button
