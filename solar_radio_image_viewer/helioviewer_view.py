"""
The picture of the Sun in the window with Helioviewer's images: one frame on
black with a coordinate frame, the open radio image's contours and what else
is asked for drawn over it.

Helioviewer rescales every image so that the solar radius is 959.63 arcsec,
the value seen from 1 AU: its ``imageScale``, ``x0``/``y0`` and the frame's
field of view are in those *normalised* arcsec. The observer's true Solar X/Y
are the normalised values times ``scaleCorrection`` (1.7% for SDO, 36% for
Solar Orbiter). The rule here: the limb, the R☉ rings and what lies on the Sun
are drawn in normalised units (the limb is always 959.63″ from disk centre);
the tick ruler, the scale bar and the readout speak true arcsec.

- ``Geometry``: pixel ↔ arcsec for one frame
- ``FrameView``: the view (``ImageZoomView``) with the overlays, the pointer
  readout, the box drawn round a part of the picture, and the zoom's calls
- ``Readout``: what the pointer is at (Solar X/Y, R☉), or how large the box is
- ``draw_overlays``: the painter, shared with the export's "Overlays as shown"
"""

import logging
import math
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Callable, List, Optional, Sequence, Tuple

import numpy as np
from PyQt5.QtCore import QPointF, QRectF, QSettings, QSize, QTimer, Qt, pyqtSignal
from PyQt5.QtGui import QBrush, QColor, QFontMetricsF, QImage, QPainter, QPen, QPixmap, QPolygonF
from PyQt5.QtWidgets import QGraphicsRectItem, QGraphicsView, QHBoxLayout, QLabel, QSizePolicy, QWidget

from .helioviewer_api import RSUN_ARCSEC, earth_correction, earth_tilt
from .helioviewer_catalog import FAR_OBSERVATORIES
from .noaa_events.widgets import ImageZoomView
from .processing.figure_colours import MARKS_TEXT, figure_palette
from .ui.styles import FONT_CAPTION, SPACE_S, mono_font, palette_for, themed
from .ui.widgets import ElidedLabel

logger = logging.getLogger(__name__)

KM_PER_ARCSEC_1AU = 725.27  # one arcsec at 1 AU, in km (so one normalised arcsec anywhere)
TICK_STEPS = (10, 20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000, 50000, 100000)  # arcsec
TICK_ROOM = 64  # px, the least between two tick labels
BAR_LEAST = 70  # px, the shortest scale bar
RINGS_FROM = 2.5  # the 2 and 3 R☉ rings go on when the field is wider than this, in R☉
RINGS = (2, 3)  # R☉
AR_LABELS_FROM = 120  # px, the limb's radius on screen from which region numbers are readable
FLARE_RING = (5, 14)  # px, the radius of the ring round a flare: the least (on a tiny Sun) and the usual
HALO = 150  # how dark (of 255) the edge round the overlays' text is
LIMB_TOLERANCE = 0.02  # the limb drawn may be this far off the disk in the image
LIMB_BLUR = 2  # px, and this much more: a corona's brightest ring is a little above the limb, and the check steps by pixels
LIMB_LEAST = 60  # px, the smallest limb worth measuring
LIMB_ROOM = 8  # px, the least between the limb and the image's edge for a measurement
LEAST_DRAG = 8  # px, a region any smaller is a slip
SUN_DISTANCE = 215.03  # solar radii, 1 AU: how far the grid's lines are seen from
OVERLAYS = ("limb", "axes", "events", "radio", "contours", "grid", "label")
OFF_AT_FIRST = ("grid",)
NO_COORDINATES = "These pictures come without coordinates"
NO_POINTER = "Point to read Solar X and Y"
DRAW_A_BOX = "Draw a box round the part to show  ·  Esc leaves"
IN_BRIEF = {NO_COORDINATES: "No coordinates", DRAW_A_BOX: "Draw a box  ·  Esc leaves"}
LONGEST_READING = "Solar X −21,504″  Y −21,504″ · 31.70 R☉"  # (in the corner of a coronagraph's)
LEAST_READING = "X −1200″  Y −1200″ · 1.77 R☉"  # (in that of the whole Sun)
SETTINGS = ("SolarViewer", "SolarViewer")
SETTINGS_KEY = "helioviewer/overlays/{}"
OBSERVERS = {  # the short name of an observatory, as the readout says it
    "SOLO": "Solar Orbiter",
    "PROBA2": "PROBA-2",
    "STEREO_A": "STEREO Ahead",
    "STEREO_B": "STEREO Behind",
    "MLSO": "Mauna Loa",
}
SSW = "sswlatestevents"
# Synodic differential rotation (Howard et al. 1990), degrees a day: how an
# active region reported at midnight has moved by the frame's time
ROTATION = (14.713 - 0.9856, -2.396, -1.787)


# ---------------------------------------------------------------- geometry


@dataclass(frozen=True)
class Geometry:
    """Pixel ↔ arcsec for one frame of ``width`` × ``height`` pixels at
    ``image_scale`` normalised arcsec per pixel, centred on (``x0``, ``y0``)
    normalised arcsec from disk centre: Solar X grows to the right, Solar Y
    upwards (row 0 at the top). True arcsec = normalised × ``scale_correction``."""

    image_scale: float
    x0: float = 0.0
    y0: float = 0.0
    width: int = 1024
    height: int = 1024
    scale_correction: float = 1.0

    def __post_init__(self):
        if not self.scale_correction or self.scale_correction <= 0:
            object.__setattr__(self, "scale_correction", 1.0)

    @classmethod
    def of_frame(cls, frame, pixmap=None) -> "Geometry":
        """``frame``'s geometry; measured on ``pixmap`` (or its own) when the
        server sent a size other than the one asked for."""
        pixmap = frame.pixmap if pixmap is None else pixmap
        width, height, scale = frame.width, frame.height, frame.image_scale
        if pixmap is not None and not pixmap.isNull() and pixmap.width() and pixmap.width() != width:
            scale = scale * width / pixmap.width()
            width, height = pixmap.width(), pixmap.height()
        return cls(scale, frame.x0, frame.y0, width, height, frame.scale_correction)

    @property
    def fov(self) -> float:
        """The field across, normalised arcsec."""
        return self.image_scale * self.width

    @property
    def fov_true(self) -> float:
        return self.fov * self.scale_correction

    @property
    def fov_rsun(self) -> float:
        return self.fov / RSUN_ARCSEC

    @property
    def true_scale(self) -> float:
        """True arcsec per pixel."""
        return self.image_scale * self.scale_correction

    def normalised_of_pixel(self, px: float, py: float) -> Tuple[float, float]:
        return (
            self.x0 + (px - self.width / 2) * self.image_scale,
            self.y0 - (py - self.height / 2) * self.image_scale,
        )

    def true_of_pixel(self, px: float, py: float) -> Tuple[float, float]:
        x, y = self.normalised_of_pixel(px, py)
        return x * self.scale_correction, y * self.scale_correction

    def pixel_of_normalised(self, x: float, y: float) -> Tuple[float, float]:
        return (
            self.width / 2 + (x - self.x0) / self.image_scale,
            self.height / 2 - (y - self.y0) / self.image_scale,
        )

    def pixel_of_true(self, x: float, y: float) -> Tuple[float, float]:
        return self.pixel_of_normalised(x / self.scale_correction, y / self.scale_correction)

    def rsun_of_pixel(self, px: float, py: float) -> float:
        """Distance from disk centre in solar radii (exact in normalised units)."""
        x, y = self.normalised_of_pixel(px, py)
        return math.hypot(x, y) / RSUN_ARCSEC

    def limb(self) -> Tuple[float, float, float]:
        """The limb's (centre x, centre y, radius) in pixels."""
        cx, cy = self.pixel_of_normalised(0.0, 0.0)
        return cx, cy, RSUN_ARCSEC / self.image_scale

    def limb_inside(self) -> bool:
        """Whether the whole limb lies in the image, with room around it."""
        cx, cy, r = self.limb()
        room = min(cx, cy, self.width - cx, self.height - cy)
        return r >= LIMB_LEAST and r + LIMB_ROOM <= room

    def corners_true(self) -> Tuple[float, float, float, float]:
        """``(x1, y1, x2, y2)`` in true arcsec, left-bottom to right-top."""
        x1, y2 = self.true_of_pixel(0, 0)
        x2, y1 = self.true_of_pixel(self.width, self.height)
        return x1, y1, x2, y2

    def contains(self, px: float, py: float) -> bool:
        return 0 <= px < self.width and 0 <= py < self.height

    def same_field(self, other: "Geometry") -> bool:
        """Whether ``other`` shows the same part of the Sun, in as many pixels or not."""
        ours, theirs = ((g.x0, g.y0, g.fov, g.height * g.image_scale) for g in (self, other))
        return all(abs(a - b) <= 2 * max(self.image_scale, other.image_scale) for a, b in zip(ours, theirs))

    def megametres(self, arcsec_true: float) -> float:
        """How long ``arcsec_true`` is on the Sun, in Mm."""
        return arcsec_true / self.scale_correction * KM_PER_ARCSEC_1AU / 1000


@dataclass(frozen=True)
class Region:
    """A region to ask Helioviewer for: centre and size in normalised arcsec
    (its own units, ready for ``View.of_fov``), with the true corners for
    the readout."""

    x0: float
    y0: float
    width: float
    height: float
    corners_true: Tuple[float, float, float, float]

    def size_text(self) -> str:
        """``586″ × 412″``, across and up."""
        x1, y1, x2, y2 = self.corners_true
        return f"{arcsec_text(x2 - x1)} × {arcsec_text(y2 - y1)}"

    def text(self) -> str:
        x1, y1, x2, y2 = self.corners_true
        return (
            f"{self.size_text()} · "
            f"X {signed_arcsec(x1)} to {signed_arcsec(x2)} · Y {signed_arcsec(y1)} to {signed_arcsec(y2)}"
        )


@dataclass(frozen=True)
class Pointer:
    """Where the pointer is on the image, in true arcsec and solar radii."""

    x: float
    y: float
    rsun: float


def region_of_pixels(geometry: Geometry, x1: float, y1: float, x2: float, y2: float) -> Region:
    """The region covering image pixels (``x1``, ``y1``) to (``x2``, ``y2``)."""
    left, right = sorted((x1, x2))
    top, bottom = sorted((y1, y2))
    nx1, ny2 = geometry.normalised_of_pixel(left, top)
    nx2, ny1 = geometry.normalised_of_pixel(right, bottom)
    sc = geometry.scale_correction
    return Region(
        (nx1 + nx2) / 2, (ny1 + ny2) / 2, nx2 - nx1, ny2 - ny1,
        (nx1 * sc, ny1 * sc, nx2 * sc, ny2 * sc),
    )


def group_digits(value: float) -> str:
    """``2000``, ``57,578``: digits grouped from five on."""
    return f"{value:.0f}" if abs(value) < 10000 else f"{value:,.0f}"


def _drawn(text: str) -> str:
    """``text`` as it is drawn on the picture, also in the files that are saved: with a
    blank between the thousands, as in those of 1.4."""
    return text.replace(",", " ")


def arcsec_text(value: float) -> str:
    """``−500″``, ``0″``, ``12,000″``."""
    n = int(round(value))
    return ("−" if n < 0 else "") + group_digits(abs(n)) + "″"


def scale_text(value: float) -> str:
    """``2.06``, ``0.6``, ``56``: arcsec per pixel."""
    return f"{value:.3g}" if value < 10 else f"{value:.0f}"


def signed_arcsec(value: float) -> str:
    """``+233″``, ``−512″``, as the readout writes a coordinate."""
    n = int(round(value))
    return ("−" if n < 0 else "+") + group_digits(abs(n)) + "″"


def tick_step(span_arcsec: float, span_px: float) -> float:
    """The tick step, in arcsec, that keeps labels ``TICK_ROOM`` apart."""
    for step in TICK_STEPS:
        if span_arcsec <= 0 or step / span_arcsec * span_px >= TICK_ROOM:
            return step
    return TICK_STEPS[-1]


def bar_length(true_scale_px: float) -> float:
    """The scale bar's length in true arcsec, for ``true_scale_px`` true
    arcsec per screen pixel: the first step at least ``BAR_LEAST`` px long."""
    for step in TICK_STEPS:
        if step / true_scale_px >= BAR_LEAST:
            return step
    return TICK_STEPS[-1]


def observer_name(observatory: str) -> str:
    """How the readout names the observer: ``SDO``, ``Solar Orbiter``."""
    return OBSERVERS.get(observatory or "", observatory or "")


def readout_text(pointer: Optional[Pointer], observer: str = "") -> str:
    """``Solar X −512″  Y +233″ · 0.58 R☉ · as seen from SDO``, or
    ``off the image``."""
    if pointer is None:
        return "off the image"
    text = f"Solar X {signed_arcsec(pointer.x)}  Y {signed_arcsec(pointer.y)} · {pointer.rsun:.2f} R☉"
    if observer:
        text += f" · as seen from {observer}"
    return text


# ---------------------------------------------------------------- events


def _frm(row: dict) -> str:
    return "".join(ch for ch in str(row.get("frm_name") or "").lower() if ch.isalnum())


def _position(row: dict) -> Optional[Tuple[float, float]]:
    try:
        x, y = float(row.get("hpc_x")), float(row.get("hpc_y"))
    except (TypeError, ValueError):
        return None
    if (x == 0 and y == 0) or not (math.isfinite(x) and math.isfinite(y)):
        return None
    return x, y


def _times(row: dict) -> Tuple[Optional[datetime], Optional[datetime], Optional[datetime]]:
    from . import helioviewer_api as hv

    return hv.event_times(row)


def rotated(x: float, y: float, since: datetime, until: datetime, rsun: float = RSUN_ARCSEC) -> Optional[Tuple[float, float]]:
    """Where a feature at (``x``, ``y``) arcsec (Earth view, solar radius
    ``rsun`` arcsec) at ``since`` has rotated to by ``until``, from the
    Sun's differential rotation; None once it has gone round the limb. The
    tilt of the Sun's axis towards the Earth (under 7°) is left out."""
    sin_b = max(-1.0, min(1.0, y / rsun))
    cos_b = math.sqrt(1 - sin_b * sin_b)
    if cos_b * rsun < 1e-6:
        return x, y
    sin_l = max(-1.0, min(1.0, x / (rsun * cos_b)))
    longitude = math.asin(sin_l)
    days = (until - since).total_seconds() / 86400
    rate = ROTATION[0] + ROTATION[1] * sin_b ** 2 + ROTATION[2] * sin_b ** 4
    longitude += math.radians(rate * days)
    if abs(longitude) > math.pi / 2:
        return None
    return rsun * cos_b * math.sin(longitude), y


@dataclass
class Marker:
    """An event to draw: a label at a true-arcsec position (as reported at
    ``at``), a ring for a flare."""

    x: float
    y: float
    label: str
    kind: str  # "AR" or "FL"
    start: Optional[datetime] = None
    end: Optional[datetime] = None
    at: Optional[datetime] = None  # when the position was reported

    def active(self, when: Optional[datetime]) -> bool:
        if self.kind != "FL":
            return True
        if when is None or self.start is None:
            return False
        end = self.end or self.start + timedelta(minutes=30)
        return self.start <= when <= end

    def position(self, when: Optional[datetime], rsun: float = RSUN_ARCSEC) -> Optional[Tuple[float, float]]:
        """The position at ``when``: an active region reported hours earlier
        has rotated on since; a flare is where it was reported."""
        if self.kind != "AR" or when is None or self.at is None:
            return self.x, self.y
        return rotated(self.x, self.y, self.at, when, rsun)


def markers_of(rows: Sequence[dict]) -> List[Marker]:
    """The markers of Helioviewer's event rows: active regions by NOAA number
    (one each), flares from SSW Latest Events when it reported any (its
    positions are the ones to trust), else from whoever did. Rows at (0, 0)
    have no position and are left out."""
    regions: dict = {}
    flares: dict = {}
    for row in rows:
        at = _position(row)
        if at is None:
            continue
        kind = str(row.get("event_type") or "")
        if kind == "AR":
            number = row.get("ar_noaanum")
            if not number:
                continue
            reported = _times(row)[0]
            regions.setdefault(int(number), Marker(at[0], at[1], str(int(number)), "AR", at=reported))
        elif kind == "FL":
            start, peak, end = _times(row)
            label = str(row.get("fl_goescls") or "").strip() or "flare"
            key = (peak or start, label)
            flares.setdefault(_frm(row) == SSW, {}).setdefault(key, Marker(at[0], at[1], label, "FL", start, end))
    chosen = flares.get(True) or flares.get(False) or {}
    return list(regions.values()) + list(chosen.values())


# ---------------------------------------------------------------- the painter


@dataclass
class Canvas:
    """Scene (image pixel) → device mapping: ``device = scene × scale + offset``."""

    scale: float = 1.0
    dx: float = 0.0
    dy: float = 0.0

    def point(self, px: float, py: float) -> QPointF:
        return QPointF(px * self.scale + self.dx, py * self.scale + self.dy)

    def rect(self, x: float, y: float, w: float, h: float) -> QRectF:
        return QRectF(x * self.scale + self.dx, y * self.scale + self.dy, w * self.scale, h * self.scale)


@dataclass
class Scene:
    """What the overlays describe: the frame's geometry and time, the events,
    and of the radio image its field with its label and its contours."""

    geometry: Geometry
    observed: Optional[datetime] = None
    markers: List[Marker] = field(default_factory=list)
    radio_field: Optional[object] = None  # in true arcsec: (x1, y1, x2, y2), or the points round it, (n, 2)
    radio_label: str = "Radio map"
    show: dict = field(default_factory=lambda: {name: name not in OFF_AT_FIRST for name in OVERLAYS})
    earth_view: bool = True  # False for an observer elsewhere: what the Earth sees is not drawn
    contours: Sequence[object] = ()  # helioviewer_radio.Outline
    name: Tuple[str, ...] = ()  # the lines at the top left: which picture it is

    def pixel_from_earth(self, x: float, y: float) -> Tuple[float, float]:
        """The pixel of a position in true arcsec as seen from the Earth,
        what the events and the radio field are in, whoever took the frame
        (SOHO, nearer the Sun, sees it 1% larger)."""
        return self.geometry.pixel_of_normalised(x / self.earth_scale, y / self.earth_scale)

    def line_from_earth(self, points, canvas) -> QPolygonF:
        """The line through ``points`` (n, 2), such positions, on ``canvas``."""
        x, y = self.pixel_from_earth(points[:, 0], points[:, 1])
        line = QPolygonF()
        line.fill(QPointF(), len(points))
        buffer = line.data()
        buffer.setsize(16 * len(points))
        into = np.frombuffer(buffer, np.float64).reshape(-1, 2)
        into[:, 0], into[:, 1] = x * canvas.scale + canvas.dx, y * canvas.scale + canvas.dy
        return line

    @property
    def earth_scale(self) -> float:
        """The scale correction of an observer on the Earth at the frame's time."""
        return earth_correction(self.observed) if self.observed is not None else self.geometry.scale_correction


def _pen(colour, width=1.0, style=Qt.SolidLine):
    pen = QPen(QColor(colour), width)
    pen.setCosmetic(True)
    pen.setStyle(style)
    return pen


class _Labels:
    """The overlays' text on ``frame``: with a dark edge, so that it reads on
    a bright region and on the grey of a difference, and no label over
    another (nor over what ``taken`` holds)."""

    def __init__(self, painter, frame):
        self.painter = painter
        self.frame = frame
        self.metrics = QFontMetricsF(painter.font())
        self.taken: List[QRectF] = []

    def width(self, text) -> float:
        return self.metrics.horizontalAdvance(text)

    def around(self, at: QPointF, text, gap: float, lift: float = 4) -> List[QPointF]:
        """Where ``text`` may go beside the point ``at``, ``gap`` px off it: at
        its right, at its left, then under and over it."""
        left, right = at.x() - gap - self.width(text), at.x() + gap
        middle = at.x() - self.width(text) / 2
        up, down = at.y() - lift, at.y() + lift + self.metrics.ascent()
        return [
            QPointF(right, up), QPointF(left, up), QPointF(right, down), QPointF(left, down),
            QPointF(middle, at.y() + gap + self.metrics.ascent()), QPointF(middle, at.y() - gap),
        ]

    def draw(self, text, colour, places: Sequence[QPointF], needed=False):
        """``text`` at the first of ``places`` (each the start of its base
        line) where it is in view and over no other label. With no such
        place it is left out, but for a ``needed`` one: that goes to the
        first in view."""
        in_view = [at for at in places if self.frame.contains(self._box(at, text))]
        free = [at for at in in_view if not any(self._box(at, text).intersects(other) for other in self.taken)]
        for at in (free or (in_view if needed else []))[:1]:
            self.taken.append(self._box(at, text))
            self.write(text, colour, at)

    def write(self, text, colour, at: QPointF):
        """``text`` there, whatever is under it."""
        edge = QColor(Qt.black)
        edge.setAlpha(HALO)
        self.painter.setPen(edge)
        for dx, dy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
            self.painter.drawText(QPointF(at.x() + dx, at.y() + dy), text)
        self.painter.setPen(QColor(colour))
        self.painter.drawText(at, text)

    def _box(self, at, text) -> QRectF:
        return QRectF(at.x(), at.y() - self.metrics.ascent(), self.width(text), self.metrics.height())


def draw_overlays(painter: QPainter, scene: Scene, canvas: Canvas, clip: QRectF, palette=None, text=FONT_CAPTION):
    """Draw the overlays over the image: ``painter`` in device coordinates,
    ``canvas`` placing the image on it, ``clip`` the part of the device in
    view. The same call paints the view and an exported frame. They lie on
    the image's black in either theme, so they take the dark theme's colours.
    ``text``: how large they are written, in points."""
    palette = palette or palette_for("dark")
    g = scene.geometry
    frame = canvas.rect(0, 0, g.width, g.height).intersected(clip)
    if frame.isEmpty():
        return
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setClipRect(frame)
    painter.setFont(mono_font(text))
    show = scene.show
    labels = _Labels(painter, frame)
    if show.get("label") and scene.name:  # (first: the other labels keep off it, then off the ruler's numbers)
        _draw_name(scene.name, frame, palette, labels)
    # HEK positions, the radio image and the grid are the Earth's view: on a
    # frame from elsewhere (Solar Orbiter, STEREO) they would land on the
    # wrong place, so they stay off
    if show.get("grid") and scene.earth_view and scene.observed is not None:
        _draw_grid(painter, g, canvas, scene.observed, palette)
    if show.get("contours") and scene.earth_view and scene.contours:
        _draw_contours(painter, scene, canvas)
    if show.get("axes", True):
        _draw_ruler(painter, g, canvas, frame, palette, labels)
        _draw_scale_bar(painter, g, canvas, frame, palette, labels)
        _draw_north(painter, frame, palette, labels)
    if show.get("limb", True):
        _draw_limb(painter, g, canvas, palette, labels)
    if show.get("events", True) and scene.markers and scene.earth_view:
        _draw_events(painter, scene, canvas, palette, labels)
    if show.get("radio", True) and scene.radio_field is not None and scene.earth_view:
        _draw_radio_field(painter, scene, canvas, frame, palette, labels)
    painter.restore()


def _draw_name(lines, frame, palette, labels):
    """Which picture it is, at the top left."""
    line = labels.metrics.height()
    for number, text in enumerate(lines):
        at = QPointF(frame.left() + 12, frame.top() + 8 + labels.metrics.ascent() + number * line)
        labels.draw(text, palette["text" if number == 0 else "text_2"], [at])


def _draw_grid(painter, g, canvas, observed, palette):
    """Heliographic longitude and latitude, as the Earth sees them, the closer
    together the larger the disk is."""
    from .coordinates.sun_globe import Globe, globe_grid
    from .processing.sun_artists import AUTO_SPACING

    points = g.limb()[2] * canvas.scale * 72 / 96
    spacing = next(apart for most, apart in AUTO_SPACING if points <= most)
    grid = globe_grid(Globe(0.0, earth_tilt(observed), SUN_DISTANCE), spacing)
    colour = QColor(palette["text_2"])
    colour.setAlpha(110)
    painter.setPen(_pen(colour, 1))
    painter.setBrush(Qt.NoBrush)
    # (the limb is seen under this angle, whose size in the picture is that of the solar radius)
    size = RSUN_ARCSEC * math.sqrt(SUN_DISTANCE**2 - 1)
    for line in grid.lines:
        along, west, north = line.T
        x, y = g.pixel_of_normalised(size * west / (SUN_DISTANCE - along), size * north / (SUN_DISTANCE - along))
        painter.drawPolyline(QPolygonF([canvas.point(*at) for at in zip(x.tolist(), y.tolist())]))


def _draw_contours(painter, scene, canvas):
    """The radio image's, each in its colour with a dark edge: they read on a
    bright region as well as on the dark sky."""
    lines = [(outline, scene.line_from_earth(outline.points, canvas)) for outline in scene.contours]
    painter.setBrush(Qt.NoBrush)
    edge = QColor(Qt.black)
    edge.setAlpha(HALO)
    painter.setPen(_pen(edge, 2.8))
    for _outline, line in lines:
        painter.drawPolyline(line)
    for outline, line in lines:
        painter.setPen(_pen(outline.colour, 1.2, Qt.DashLine if outline.dashed else Qt.SolidLine))
        painter.drawPolyline(line)


def _draw_limb(painter, g, canvas, palette, labels):
    cx, cy, r = g.limb()
    centre = canvas.point(cx, cy)
    painter.setBrush(Qt.NoBrush)
    painter.setPen(_pen(palette["text_3"]))
    painter.drawEllipse(centre, r * canvas.scale, r * canvas.scale)
    if g.fov_rsun > RINGS_FROM:
        for n in reversed(RINGS):  # (from the widest: on a tiny Sun only that one has room for its label)
            radius = n * r * canvas.scale
            painter.setPen(_pen(palette["text_3"], style=Qt.DashLine))
            painter.drawEllipse(centre, radius, radius)
            labels.draw(f"{n} R☉", palette["text_2"], [QPointF(centre.x() + 4, centre.y() - radius - 3)])


def _draw_events(painter, scene, canvas, palette, labels):
    g = scene.geometry
    limb = g.limb()[2] * canvas.scale
    small_disk = limb < AR_LABELS_FROM
    ring = max(FLARE_RING[0], min(FLARE_RING[1], limb / 3))
    rsun_true = RSUN_ARCSEC * scene.earth_scale
    flares, regions = [], []
    for marker in scene.markers:
        if not marker.active(scene.observed) or (small_disk and marker.kind == "AR"):
            continue
        where = marker.position(scene.observed, rsun_true)
        if where is None:
            continue  # rotated past the limb
        px, py = scene.pixel_from_earth(*where)
        if not g.contains(px, py):
            continue
        at = canvas.point(px, py)
        edge = QColor(Qt.black)
        edge.setAlpha(HALO)
        if marker.kind == "FL":
            painter.setBrush(Qt.NoBrush)
            for colour, width in ((edge, 3.5), (palette["warning"], 1.5)):  # (the brightest place of the image is under it)
                painter.setPen(_pen(colour, width))
                painter.drawEllipse(at, ring, ring)
            labels.taken.append(QRectF(at.x() - ring, at.y() - ring, 2 * ring, 2 * ring))
            flares.append((at, marker.label))
        else:
            for colour, width in ((edge, 3), (palette["text_3"], 1)):
                painter.setPen(_pen(colour, width))
                painter.setBrush(QBrush(QColor(colour)))
                painter.drawEllipse(at, 2, 2)
            regions.append((at, marker.label))
    # The labels once every ring is known: none is written over a flare
    for at, label in regions:
        labels.draw(label, palette["text"], labels.around(at, label, 5) + labels.around(at, label, 2 * ring + 4), needed=True)
    for at, label in flares:
        labels.draw(label, palette["warning"], labels.around(at, label, ring + 3), needed=True)


def _runs_round(line, frame) -> bool:
    """Whether the closed ``line`` has all of ``frame`` in it."""
    corners = (frame.topLeft(), frame.topRight(), frame.bottomLeft(), frame.bottomRight())
    return all(line.containsPoint(corner, Qt.OddEvenFill) for corner in corners)


def _draw_radio_field(painter, scene, canvas, frame, palette, labels):
    painter.setBrush(Qt.NoBrush)
    painter.setPen(_pen(palette["accent_text"], style=Qt.DashLine))
    if np.ndim(scene.radio_field) == 1:
        x1, y1, x2, y2 = scene.radio_field
        left, top = scene.pixel_from_earth(min(x1, x2), max(y1, y2))
        right, bottom = scene.pixel_from_earth(max(x1, x2), min(y1, y2))
        box = canvas.rect(left, top, right - left, bottom - top)
        painter.drawRect(box)
        all_round = box.contains(frame)
    else:
        line = scene.line_from_earth(np.asarray(scene.radio_field), canvas)
        painter.drawPolyline(line)
        box = line.boundingRect()
        all_round = _runs_round(line, frame)
    seen = box.intersected(frame)
    if seen.isEmpty() or all_round:
        return  # (no side of it is in view)
    # At a corner in view: over the box, in its top, under it, in its bottom; or beside a small one
    ascent, width = labels.metrics.ascent(), labels.width(scene.radio_label)
    lines = (seen.top() - 4, seen.top() + ascent + 3, seen.bottom() + ascent + 3, seen.bottom() - 4)
    corners = [QPointF(x, y) for y in lines for x in (seen.left() + 2, seen.right() - width - 2)]
    middle = seen.center().y() + ascent / 2
    beside = [QPointF(seen.left() - width - 6, middle), QPointF(seen.right() + 6, middle)]
    labels.draw(scene.radio_label, palette["accent_text"], corners + beside)


def sides_in_view(radio_field, geometry: Geometry) -> bool:
    """Whether a side of the ``radio_field`` of a Scene is in a picture of
    ``geometry``: not when it reaches as far as the picture all round, or further."""
    if np.ndim(radio_field) == 1:
        x1, y1, x2, y2 = radio_field
        radio_field = ((x1, y1), (x2, y1), (x2, y2), (x1, y2), (x1, y1))
    line = Scene(geometry).line_from_earth(np.asarray(radio_field, float), Canvas())
    frame = QRectF(0, 0, geometry.width, geometry.height)
    return line.boundingRect().intersects(frame) and not _runs_round(line, frame.adjusted(2, 2, -2, -2))


def _draw_ruler(painter, g, canvas, frame, palette, labels):
    """Ticks in true arcsec along the frame's left and bottom edges."""
    metrics = labels.metrics
    # The true arcsec in view
    x_left, y_top = g.true_of_pixel((frame.left() - canvas.dx) / canvas.scale, (frame.top() - canvas.dy) / canvas.scale)
    x_right, y_bottom = g.true_of_pixel((frame.right() - canvas.dx) / canvas.scale, (frame.bottom() - canvas.dy) / canvas.scale)
    step = tick_step(x_right - x_left, frame.width())
    bar_room = _scale_bar_room(painter, g, canvas, frame)  # the scale bar's corner
    tick, text = _pen(palette["text_3"]), palette["text_2"]
    # Bottom edge: Solar X
    value = math.ceil(x_left / step) * step
    while value <= x_right:
        px, _ = g.pixel_of_true(value, 0)
        x = canvas.point(px, 0).x()
        painter.setPen(tick)
        painter.drawLine(QPointF(x, frame.bottom() - 6), QPointF(x, frame.bottom()))
        label = _drawn(arcsec_text(value))
        box = QRectF(x - 40, frame.bottom() - 8 - metrics.height(), 80, metrics.height())
        if not box.intersects(bar_room) and box.left() >= frame.left() - 20 and box.right() <= frame.right() + 20:
            labels.draw(label, text, [QPointF(x - labels.width(label) / 2, box.top() + metrics.ascent())])
        value += step
    # Left edge: Solar Y
    value = math.ceil(y_bottom / step) * step
    while value <= y_top:
        _, py = g.pixel_of_true(0, value)
        y = canvas.point(0, py).y()
        painter.setPen(tick)
        painter.drawLine(QPointF(frame.left(), y), QPointF(frame.left() + 6, y))
        box = QRectF(frame.left() + 9, y - metrics.height() / 2, 80, metrics.height())
        if not box.intersects(bar_room) and box.top() > frame.top() + 2:
            labels.draw(_drawn(arcsec_text(value)), text, [QPointF(box.left(), box.top() + metrics.ascent())])
        value += step


def _scale_bar(g, canvas):
    """The scale bar's (length in arcsec, length in pixels, label)."""
    true_per_px = g.true_scale / canvas.scale
    length = bar_length(true_per_px)
    return length, length / true_per_px, _drawn(f"{arcsec_text(length)} = {group_digits(g.megametres(length))} Mm")


def _scale_bar_room(painter, g, canvas, frame):
    """The corner the scale bar and its label take, and a gap round them:
    the ruler's labels keep out of it (and only of it)."""
    _length, px, label = _scale_bar(g, canvas)
    if px > frame.width() - 24:
        return QRectF()  # (not drawn)
    width = max(px, QFontMetricsF(painter.font()).horizontalAdvance(label)) + 12 + SPACE_S
    return QRectF(frame.left(), frame.bottom() - 44, width, 44)


def _draw_scale_bar(painter, g, canvas, frame, palette, labels):
    """``500″ = 363 Mm`` at the bottom left."""
    length, px, label = _scale_bar(g, canvas)
    if px > frame.width() - 24:
        return
    x, y = frame.left() + 12, frame.bottom() - 14
    painter.setPen(_pen(palette["text"]))
    painter.drawLine(QPointF(x, y), QPointF(x + px, y))
    painter.drawLine(QPointF(x, y - 3), QPointF(x, y + 3))
    painter.drawLine(QPointF(x + px, y - 3), QPointF(x + px, y + 3))
    labels.draw(label, palette["text_2"], [QPointF(x, y - 6)])


def _draw_north(painter, frame, palette, labels):
    """An arrow and N at the top centre: solar north is up."""
    x = frame.center().x()
    top = frame.top()
    painter.setPen(_pen(palette["text_3"]))
    painter.drawLine(QPointF(x, top + 22), QPointF(x, top + 8))
    painter.drawLine(QPointF(x - 3, top + 12), QPointF(x, top + 8))
    painter.drawLine(QPointF(x + 3, top + 12), QPointF(x, top + 8))
    labels.draw("N", palette["text_2"], [QPointF(x + 5, top + 19)])


# ---------------------------------------------------------------- the limb check


def grey_array(image: QImage, longest: int = 1024) -> np.ndarray:
    """``image`` as a grey float array, no wider than ``longest`` pixels."""
    if max(image.width(), image.height()) > longest:
        image = image.scaled(longest, longest, Qt.KeepAspectRatio, Qt.FastTransformation)
    image = image.convertToFormat(QImage.Format_Grayscale8)
    pointer = image.constBits()
    pointer.setsize(image.byteCount())
    rows = np.frombuffer(pointer, dtype=np.uint8).reshape(image.height(), image.bytesPerLine())
    return rows[:, : image.width()].astype(float)


def measure_limb(grey: np.ndarray, cx: float, cy: float, expected: float) -> Optional[float]:
    """The radius, in pixels, of the steepest fall in brightness around
    (``cx``, ``cy``) within 30% of ``expected``: the limb, on a disk
    image. None when there is nothing to measure."""
    h, w = grey.shape
    room = min(cx, cy, w - cx, h - cy)  # beyond the image there is nothing to average
    low, high = expected * 0.7, min(expected * 1.3, room - 1)
    if high < 4 or high <= low:
        return None
    yy, xx = np.ogrid[:h, :w]
    r = np.hypot(xx - cx, yy - cy)
    mask = (r >= low) & (r < high)
    if not mask.any():
        return None
    bins = (r[mask] - low).astype(int)
    counts = np.bincount(bins)
    profile = np.bincount(bins, weights=grey[mask]) / np.maximum(1, counts)
    if len(profile) < 5 or profile.max() - profile.min() < 8:
        return None  # flat: no disk here
    smooth = np.convolve(profile, np.ones(3) / 3, mode="valid")  # bin i of this is bin i + 1 of the profile
    fall = np.gradient(smooth)
    return float(low + np.argmin(fall[1:-1]) + 2 + 0.5)


def check_limb(image: QImage, geometry: Geometry) -> Optional[Tuple[float, float]]:
    """(measured, expected) limb radius in image pixels, or None when the
    limb is not in the image to measure."""
    if not geometry.limb_inside():
        return None
    grey = grey_array(image)
    factor = grey.shape[1] / geometry.width
    cx, cy, r = geometry.limb()
    measured = measure_limb(grey, cx * factor, cy * factor, r * factor)
    if measured is None:
        return None
    return measured / factor, r


# ---------------------------------------------------------------- the view


class FrameView(ImageZoomView):
    """The window's picture: one frame at a time on black (the stored pixmaps
    are only shown, never changed), the overlays drawn over it, the pointer's
    Solar X/Y told, a box drawn round the part to show ("reframing")."""

    frame_changed = pyqtSignal()  # another frame (or none) is shown
    pointer = pyqtSignal(object)  # Pointer, or None off the image
    region_changed = pyqtSignal(object)  # Region while dragging, None when there is none
    reframe_requested = pyqtSignal(object)  # Region: a box was drawn, to be shown
    reframe_ended = pyqtSignal()  # there is no box to be drawn any more: it was, or Esc
    limb_checked = pyqtSignal(float, float)  # measured, expected radius (px) on the first ready frame
    limb_unknown = pyqtSignal()  # a new load: nothing is measured yet
    frame_step = pyqtSignal(int)  # Left (-1) or Right (1) pressed on the whole image

    def __init__(self, parent=None, settings: Optional[QSettings] = None):
        super().__init__(parent)
        self.setAccessibleName("Picture of the Sun")
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self._frame = None
        self._geometry: Optional[Geometry] = None
        self._placed = (None, None)  # geometry and size of the picture last placed in the view
        self._drawn = None  # the overlays as they were drawn last, and where: (canvas, size, ratio), pixmap
        self._markers: List[Marker] = []
        self._radio_field = None
        self._radio_label = "Radio map"
        self._contours = ()
        self._name = ()
        self.observer = ""
        self.earth_view = True
        self.coordinates_known = True  # False for frames with no geometry (OVRO-LWA's movie): no overlays, no readout
        self._settings = settings
        self.overlays = {name: self._saved(name) for name in OVERLAYS}
        self._limb_checked = False
        # Reframe mode
        self.reframing = False
        self._region: Optional[Region] = None
        self._drag_from: Optional[QPointF] = None
        self._box = QGraphicsRectItem()
        self._box.setZValue(2)
        self._box.hide()
        self.scene().addItem(self._box)
        self._style_box(palette_for("dark"))  # (on the image's black in either theme, as the overlays)
        themed(self, lambda _palette: self._redraw())

    # -- settings

    def _saved(self, name) -> bool:
        settings = self._settings or QSettings(*SETTINGS)
        return settings.value(SETTINGS_KEY.format(name), name not in OFF_AT_FIRST, type=bool)

    def set_overlay(self, name: str, on: bool):
        """Turn the overlay ``name`` (one of ``OVERLAYS``) on or off, and remember it."""
        self.overlays[name] = bool(on)
        settings = self._settings or QSettings(*SETTINGS)
        settings.setValue(SETTINGS_KEY.format(name), bool(on))
        self._redraw()

    # -- what is shown

    @property
    def frame(self):
        return self._frame

    @property
    def frame_geometry(self) -> Optional[Geometry]:
        """The current frame's ``Geometry`` (the widget's own ``geometry()`` is its place on screen)."""
        return self._geometry

    def set_frame(self, frame, difference=False):
        """Show ``frame``'s pixmap (None clears the well): the picture's
        pixmap changes, nothing else is rebuilt. A ``difference`` has no
        limb to measure."""
        self._frame = frame
        pixmap = frame.pixmap if frame is not None else None
        if pixmap is None or pixmap.isNull():
            self._picture.setPixmap(QPixmap())
            self._geometry = None
            self._redraw()
            self.frame_changed.emit()
            return
        middle = self.mapToScene(self.viewport().rect().center())
        resized = pixmap.size() != self._picture.pixmap().size()
        self._picture.setPixmap(pixmap)
        self._geometry = Geometry.of_frame(frame, pixmap) if self.coordinates_known else None
        if resized:
            self._place(middle)
        self._redraw()
        self.frame_changed.emit()
        if not self._limb_checked and self._geometry is not None and not difference:
            self._limb_checked = True
            QTimer.singleShot(0, lambda: self._check_limb(pixmap, self._geometry))

    def _place(self, middle: QPointF):
        """Fit a picture of another size, or the first after an empty well.
        Zoomed in, the part of the Sun about ``middle`` stays in view (another
        instrument); a picture of another field (a region, a preset) comes whole."""
        before, now = self._placed, (self._geometry, self._picture.pixmap().size())
        self._placed = now
        self.scene().setSceneRect(self._picture.boundingRect())
        old, new = before[0], now[0]
        known = old is not None and new is not None  # (OVRO-LWA's movie has no geometry)
        if self._fitted or not (new.same_field(old) if known else before == now):
            self.fit()
        elif known:
            x, y = old.normalised_of_pixel(middle.x(), middle.y())
            self._zoom_by(new.image_scale / old.image_scale)
            if not self._fitted:
                self.centerOn(*new.pixel_of_normalised(x, y))

    def set_events(self, rows: Sequence[dict]):
        """The HEK rows (``helioviewer_api.events``) to mark: active regions
        by number, flares ringed while they last."""
        self._markers = markers_of(rows)
        self._redraw()

    def set_radio_field(self, corners_true, label: str = "Radio map"):
        """Draw the radio image's field: ``(x1, y1, x2, y2)`` in true arcsec, or
        the points round it (n, 2), or None."""
        self._radio_field = tuple(corners_true) if isinstance(corners_true, (tuple, list)) else corners_true
        self._radio_label = label
        self._redraw()

    def set_contours(self, contours):
        """The radio image's contours (``helioviewer_radio.Outline``)."""
        self._contours = tuple(contours)
        self._redraw()

    def set_name(self, *lines):
        """What the picture says of itself: its instrument and its time."""
        if lines != self._name:
            self._name = lines
            self._redraw()

    def set_observer(self, observatory: str):
        """Who saw the image, for the readout ("SDO", "Solar Orbiter"); from
        far off the Earth's line of sight the Earth-view overlays stay off."""
        self.observer = observer_name(observatory)
        self.earth_view = (observatory or "") not in FAR_OBSERVATORIES
        self._redraw()

    def set_coordinates_known(self, known: bool):
        """Whether the frames shown have a geometry (Helioviewer's do; a
        movie's do not): without one there are no overlays and no readout."""
        self.coordinates_known = bool(known)
        if self._frame is not None:
            self.set_frame(self._frame)

    def reset_limb_check(self):
        """The next frame shown is checked again (a new load)."""
        self._limb_checked = False
        self.limb_unknown.emit()

    def overlay_scene(self) -> Optional[Scene]:
        """What the overlays describe now, for the export's painter."""
        if self._geometry is None:
            return None
        return Scene(
            self._geometry,
            self._frame.observed if self._frame is not None else None,
            self._markers,
            self._radio_field,
            self._radio_label,
            dict(self.overlays),
            self.earth_view,
            self._contours,
            self._name,
        )

    def canvas(self) -> Canvas:
        """Image pixels → viewport pixels, as the view stands."""
        origin = self.mapFromScene(QPointF(0, 0))
        return Canvas(self.transform().m11(), origin.x(), origin.y())

    def _redraw(self):
        """What lies on the picture has changed."""
        self._drawn = None
        self.viewport().update()

    def drawForeground(self, painter, rect):
        """The overlays, from the pixmap they were drawn on: the turning ring
        of a job on the picture asks for its spot some fifteen times a second."""
        if self._geometry is None:
            return
        size, ratio = self.viewport().size(), self.devicePixelRatioF()
        where = (self.canvas(), size, ratio)
        if self._drawn is None or self._drawn[0] != where:
            drawn = QPixmap(size * ratio)
            drawn.setDevicePixelRatio(ratio)
            drawn.fill(Qt.transparent)
            on_it = QPainter(drawn)
            draw_overlays(on_it, self.overlay_scene(), self.canvas(), QRectF(self.viewport().rect()))
            on_it.end()
            self._drawn = (where, drawn)
        painter.save()
        painter.setWorldMatrixEnabled(False)
        painter.drawPixmap(0, 0, self._drawn[1])
        painter.restore()

    # -- the limb check

    def _check_limb(self, pixmap, geometry):
        if geometry is None or pixmap is None or pixmap.isNull():
            return
        try:
            result = check_limb(pixmap.toImage(), geometry)
        except Exception as e:  # a check, never in the way of the image
            logger.warning("Could not measure the limb: %s", e)
            return
        if result is not None:
            self.limb_checked.emit(*result)

    # -- the pointer

    def pointer_at(self, scene_pos: QPointF) -> Optional[Pointer]:
        g = self._geometry
        if g is None or not g.contains(scene_pos.x(), scene_pos.y()):
            return None
        x, y = g.true_of_pixel(scene_pos.x(), scene_pos.y())
        return Pointer(x, y, g.rsun_of_pixel(scene_pos.x(), scene_pos.y()))

    def mouseDoubleClickEvent(self, event):
        if not self.reframing:  # (then a click has to do with its box)
            super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event):
        where = self.mapToScene(event.pos())
        if self.reframing and self._drag_from is not None:
            self._extend_region(where)
        else:
            super().mouseMoveEvent(event)
        self.pointer.emit(self.pointer_at(where))

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.pointer.emit(None)

    # -- a box round the part to show

    def _style_box(self, palette):
        self._box.setPen(_pen(palette["accent_text"]))
        fill = QColor(palette["accent_soft"])
        fill.setAlpha(90)
        self._box.setBrush(QBrush(fill))

    def start_reframe(self):
        """A drag on the picture draws a box, and its end asks for what is in
        it; Esc leaves."""
        if self._geometry is None:
            return
        self.reframing = True
        self._region = None
        self._drag_from = None
        self._box.hide()
        self.setDragMode(QGraphicsView.NoDrag)
        self.viewport().setCursor(Qt.CrossCursor)
        self.setFocus()
        self.region_changed.emit(None)

    def cancel_reframe(self):
        if not self.reframing:
            return
        self._leave_reframe()
        self.reframe_ended.emit()

    def _leave_reframe(self):
        self.reframing = False
        self._drag_from = None
        self._region = None
        self._box.hide()
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.viewport().unsetCursor()
        self.region_changed.emit(None)

    @property
    def region(self) -> Optional[Region]:
        """The region drawn, if any."""
        return self._region

    def _begin_region(self, where: QPointF):
        self._drag_from = where
        self._region = None
        self._box.setRect(QRectF(where, where))
        self._box.show()

    def _box_rect(self, where: QPointF) -> QRectF:
        g = self._geometry
        rect = QRectF(self._drag_from, where).normalized()
        return rect.intersected(QRectF(0, 0, g.width, g.height))

    def _extend_region(self, where: QPointF):
        if self._drag_from is None or self._geometry is None:
            return
        rect = self._box_rect(where)
        self._box.setRect(rect)
        self._region = region_of_pixels(self._geometry, rect.left(), rect.top(), rect.right(), rect.bottom())
        self.region_changed.emit(self._region)

    def _end_region(self, where: QPointF):
        if self._drag_from is None:
            return
        rect = self._box_rect(where)
        too_small = rect.width() * self.transform().m11() < LEAST_DRAG or rect.height() * self.transform().m11() < LEAST_DRAG
        self._drag_from = None
        if too_small:
            self._region = None
            self._box.hide()
            self.region_changed.emit(None)
            return
        region = region_of_pixels(self._geometry, rect.left(), rect.top(), rect.right(), rect.bottom())
        self._leave_reframe()
        self.reframe_requested.emit(region)
        self.reframe_ended.emit()

    def mousePressEvent(self, event):
        if self.reframing and event.button() == Qt.LeftButton and self._geometry is not None:
            self._begin_region(self.mapToScene(event.pos()))
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if self.reframing and self._drag_from is not None and event.button() == Qt.LeftButton:
            self._end_region(self.mapToScene(event.pos()))
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape and self.reframing:
            self.cancel_reframe()
            event.accept()
            return
        if self._fitted and event.key() in (Qt.Key_Left, Qt.Key_Right) and event.modifiers() == Qt.NoModifier:
            self.frame_step.emit(1 if event.key() == Qt.Key_Right else -1)  # (zoomed in, they pan)
            return
        super().keyPressEvent(event)


# ---------------------------------------------------------------- the readout


class _Coordinates(ElidedLabel):
    """What the pointer is at, in brief where the longest reading has no room: else its end
    is cut off, the distance from the Sun's centre."""

    def __init__(self):
        super().__init__(NO_POINTER, role="SecondaryText", mode=Qt.ElideRight)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)  # (the window goes no smaller than it needs)

    def minimumSizeHint(self):
        return self._with_margins(self.fontMetrics().horizontalAdvance(LEAST_READING) + 2)

    def elided(self, mode, width):
        text, metrics = self._full, self.fontMetrics()
        if metrics.horizontalAdvance(LONGEST_READING) > width - 2:
            text = IN_BRIEF.get(text) or text.replace("Solar ", "", 1)
        return metrics.elidedText(text, mode, max(0, width - 2))


class _Scale(QLabel):
    """The picture's scale. The window is not wider for it: ``Readout.show_scale``."""

    def __init__(self):
        super().__init__()
        self.setObjectName("Label")
        self.setContentsMargins(SPACE_S, 0, 0, 0)

    def minimumSizeHint(self):
        return QSize(0, super().minimumSizeHint().height())


class Readout(QWidget):
    """What the pointer is at: Solar X/Y and the distance from disk centre in
    solar radii; at the right the picture's scale, in true arcsec too. While a
    box is drawn, how large it is and where; a note when the limb drawn misses
    the disk."""

    def __init__(self, view: FrameView, parent=None):
        super().__init__(parent)
        self.view = view
        layout = QHBoxLayout(self)
        layout.setContentsMargins(SPACE_S, 0, 0, 0)
        layout.setSpacing(0)
        self.coords = _Coordinates()
        layout.addWidget(self.coords, 1)
        self.note = ElidedLabel(role="Hint", mode=Qt.ElideRight)
        self.note.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)
        self.note.hide()
        layout.addWidget(self.note)
        self.aside = _Scale()
        layout.addWidget(self.aside)
        view.pointer.connect(self.show_pointer)
        view.region_changed.connect(self.show_region)
        view.reframe_ended.connect(self._reframe_ended)
        view.limb_checked.connect(self.show_limb_check)
        view.limb_unknown.connect(self.note.hide)
        view.frame_changed.connect(self.show_frame)
        self._pointer_text = NO_POINTER
        self._image_shown = self._scale_shown = True
        self._scale_tip = self._origin = ""

    def show_scale(self, shown: bool):
        """The picture's scale at the right, or its room for the rest."""
        self._scale_shown = shown
        self.aside.setVisible(shown and self._image_shown and not self.view.reframing)

    def set_origin(self, words: str):
        """Which image of the archive it is, for those who ask the scale."""
        self._origin = words
        self._tell_scale()

    def _tell_scale(self):
        self.aside.setToolTip("\n\n".join(filter(None, (self._scale_tip, self._origin))) if self._scale_tip else "")

    def set_image_shown(self, shown: bool):
        """With a message in the image's place there is nothing to point at."""
        if shown != self._image_shown:
            self._image_shown = shown
            self.show_scale(self._scale_shown)
            self._pointer_text = self._blank()
            if not self.view.reframing:
                self.coords.setFullText(self._pointer_text)

    def _blank(self) -> str:
        """What stands in the coordinates' place without any to tell."""
        if not self._image_shown:
            return ""
        if self.view.frame is not None and not self.view.coordinates_known:
            return NO_COORDINATES
        return NO_POINTER

    def show_frame(self):
        """The aside follows the frame shown."""
        g = self.view.frame_geometry
        if g is None:
            self.aside.setText("")
            self._pointer_text = self._blank()
            if not self.view.reframing:
                self.coords.setFullText(self._pointer_text)
            return
        if self._pointer_text == NO_COORDINATES:  # (that was said of the picture before)
            self._pointer_text = self._blank()
            self.coords.setFullText(self._pointer_text)
        self.aside.setText(f"{scale_text(g.true_scale)}″/px")
        self._scale_tip = (
            f"The picture's scale. It is {arcsec_text(g.fov_true)} wide{', as seen from ' + self.view.observer if self.view.observer else ''}.\n"
            f"Helioviewer was asked for {scale_text(g.image_scale)}″/px and {arcsec_text(g.fov)}: in its arcsec the Sun's radius is always 959.63″"
        )
        self._tell_scale()

    def show_pointer(self, pointer):
        known = self.view.frame_geometry is not None and self._image_shown
        # (from near the Earth it goes without saying who sees it)
        observer = self.view.observer if not self.view.earth_view else ""
        self._pointer_text = (readout_text(pointer, observer) if pointer is not None else NO_POINTER) if known else self._blank()
        if not self.view.reframing:
            self.coords.setFullText(self._pointer_text)

    def show_region(self, region):
        if not self.view.reframing:
            return
        self.aside.hide()  # (its room is for the region's)
        self.coords.setFullText(DRAW_A_BOX if region is None else region.text())

    def _reframe_ended(self):
        self.show_scale(self._scale_shown)
        self.coords.setFullText(self._pointer_text)

    def show_limb_check(self, measured, expected):
        off = abs(measured - expected)
        if off > LIMB_TOLERANCE * expected + LIMB_BLUR:
            note = f"Limb drawn {off / expected * 100:.0f}% off the disk in this image"
            self.note.setFullText(note)
            self.note.setToolTip(
                f"{note}.\nThe disk's edge is at {measured:.0f} px from the centre, the limb drawn at {expected:.0f} px: "
                "Helioviewer's scale for this image may be off."
            )
            self.note.show()
        else:
            self.note.hide()


def overlay_painter(view: FrameView) -> Callable[[QPainter, QRectF], None]:
    """A painter for an exported frame at the image's own size: draws the
    overlays as the view shows them (``draw_overlays`` with a unit canvas), in
    the colours and the text that all files have. Its name and time a file has
    as a stamp, or not. Call it with a painter on the frame's QImage and that
    image's rect."""

    def paint(painter: QPainter, rect: QRectF, scene: Optional[Scene] = None):
        scene = scene or view.overlay_scene()
        if scene is not None:
            draw_overlays(painter, replace(scene, name=()), Canvas(), rect, figure_palette(dark=True), MARKS_TEXT)

    return paint
