"""
The Helioviewer API, for the browser and the context images: one place that
knows the endpoints, their parameters and what they answer.

Every request goes through the app's shared rate-limited session, which
says who is asking (``User-Agent: SolarViewer/<version>``). Times in and out
are naive UTC datetimes. Nothing here touches Qt, so it all runs on any
thread.

Helioviewer draws every image as if seen from 1 AU: a solar radius is
``RSUN_ARCSEC`` on every screenshot, whatever the spacecraft's distance. The
``imageScale``, ``x0``/``y0`` and event positions are in those normalised
arcsec; ``scaleCorrection`` from ``closest()`` turns them into the
observer's true arcsec.

Everything here takes ``y0`` as Solar Y, positive north. Helioviewer's own
``y0`` (and the site's ``centerY``) grows southward, like a row number, so
the sign is turned at the request: ``screenshot_url`` and
``helioviewer_link`` are the only places that know.
"""

import logging
import math
import os
import re
import threading
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Iterable, List, Optional, Sequence, Tuple
from urllib.parse import urlencode

from .utils.network import not_reached, refused
from .utils.reasons import NO_ANSWER, NOT_SECURE, because, why_failed

logger = logging.getLogger(__name__)

HELIOVIEWER = "Helioviewer"  # as messages name it
BASE = "https://api.helioviewer.org/v2/"
SITE = "https://helioviewer.org/"
TIMEOUT = 30  # s, for one request
RSUN_ARCSEC = 959.63
MOST_JPX_FRAMES = 1000  # the server thins a longer answer and says so in its message
EVENT_TYPES = ("FL", "AR")
EVENT_STEP = 10 * 60  # s, the most between the instants flares are asked at
MOST_EVENT_CALLS = 25  # (but no more requests than this: over a long range the instants lie further apart)
SMALL_SIDE = 1024  # px left of an archive image for the viewer, at least, unless it is asked for whole
FITS_HISTORY = "Helioviewer display values (8-bit log-scaled), not DN"
HEADER_TIME = "%Y-%m-%dT%H:%M:%S"
CLOSEST_TIME = "%Y-%m-%d %H:%M:%S"
ISO_Z = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?Z?$")


def earth_correction(when: datetime) -> float:
    """``scaleCorrection`` for an observer on the Earth at ``when``: 1 AU over
    the Earth's distance from the Sun (the Astronomical Almanac's short
    formula, good to 0.0001 AU)."""
    anomaly = math.radians(357.528 + 0.9856003 * (when - datetime(2000, 1, 1, 12)).total_seconds() / 86400)
    return 1 / (1.00014 - 0.01671 * math.cos(anomaly) - 0.00014 * math.cos(2 * anomaly))


def earth_tilt(when: datetime) -> float:
    """The B0 angle in degrees: the heliographic latitude that the Earth is over
    at ``when`` (Meeus, Astronomical Algorithms, chapter 29; good to 0.02
    degrees). For a grid on a picture: sunpy would take a second to load."""
    days = (when - datetime(2000, 1, 1, 12)).total_seconds() / 86400
    anomaly = math.radians(357.528 + 0.9856003 * days)
    longitude = 280.460 + 0.9856474 * days + 1.915 * math.sin(anomaly) + 0.020 * math.sin(2 * anomaly)
    node = 75.7604 + 0.0000382 * days  # where the Sun's equator crosses the ecliptic
    return math.degrees(math.asin(math.sin(math.radians(longitude - node)) * math.sin(math.radians(7.25))))


class HelioviewerError(Exception):
    """Helioviewer did not answer, or not with what was asked for."""


class NoImage(HelioviewerError):
    """Helioviewer answered: it has no image of that source at all."""


class WebPage(HelioviewerError):
    """A web page came where Helioviewer's answer was expected: the network
    of a hotel or a conference answers every request with its own page until
    its guest has logged in."""


# ---------------------------------------------------------------- what went wrong, in words


def plain_error(e: Exception, otherwise: str = "The request failed") -> str:
    """What went wrong with a request, as a sentence for the window (its full
    stop left to the window); ``otherwise`` begins the one about an error
    that is not the network's or Helioviewer's. Where the window has said what was
    not possible that is "", and such an error the end of a sentence ("the disk is
    full")."""
    import requests

    broken = requests.exceptions
    if _timed_out(e):
        return f"{HELIOVIEWER} could not be reached: {NO_ANSWER}"
    if isinstance(e, broken.SSLError):
        return f"{HELIOVIEWER} could not be reached: {NOT_SECURE}"
    if isinstance(e, requests.ConnectionError):
        return not_reached(HELIOVIEWER, e)
    if isinstance(e, (broken.ChunkedEncodingError, broken.ContentDecodingError)):
        return "Helioviewer's answer broke off"
    if isinstance(e, requests.HTTPError):
        return refused(HELIOVIEWER, _status(e))
    text = str(e).strip()
    if isinstance(e, (HelioviewerError, OSError, ValueError)) and text and not getattr(e, "errno", None):
        return text  # (raised to say so)
    return because(otherwise, why_failed(e)) if otherwise else why_failed(e)


def advice(e: Exception) -> str:
    """What the user can do about ``e``, beside "Try again": a sentence, or "" where
    that says it all."""
    import requests

    if _timed_out(e):
        return "It may be busy: try again in a moment, or ask for a shorter range."
    if may_want_login(e):
        return "This network may ask you to log in first: open any page in a web browser, then try again."
    if isinstance(e, requests.ConnectionError):
        return ""
    code = _status(e)
    if code == 429:
        return "It wants fewer requests: wait a minute, then try again."
    if code == 403:
        return "It takes no requests from this network at present: try again later."
    if code and code >= 500:
        return "The fault is on its side: try again later."
    return "Try again in a moment."


def explained(e: Exception) -> str:
    """What went wrong and what to do about it, in full."""
    return f"{plain_error(e)}. {advice(e)}".strip()


def may_want_login(e: Exception) -> bool:
    """Whether ``e`` is what a network says that wants its guests to log in."""
    import requests

    return isinstance(e, (WebPage, requests.exceptions.SSLError))


def no_way_there(e: Exception) -> bool:
    """Whether ``e`` says that requests do not reach Helioviewer at all: no
    network, no such name, nobody there, or a network's own page in its place."""
    import requests

    return isinstance(e, (WebPage, requests.ConnectionError))


def not_the_image(e: Exception) -> bool:
    """Whether ``e`` is the network's or the server's fault rather than the
    image's: the next request will most likely fail in the same way."""
    import requests

    if isinstance(e, requests.HTTPError):
        code = _status(e)
        return code is None or code >= 500 or code in (403, 429)
    return isinstance(e, (WebPage, requests.RequestException))


def _status(e: Exception) -> Optional[int]:
    return getattr(getattr(e, "response", None), "status_code", None)


def _timed_out(e: Exception) -> bool:
    """A timeout, also one while the answer was being read (requests calls
    that a ConnectionError)."""
    import requests
    from urllib3.exceptions import ReadTimeoutError

    return isinstance(e, requests.Timeout) or (isinstance(e, requests.ConnectionError) and bool(e.args) and isinstance(e.args[0], ReadTimeoutError))


def is_web_page(data) -> bool:
    """Whether ``data`` (bytes) is an HTML page: nothing here ever asks for one."""
    return isinstance(data, bytes) and data[:200].lstrip().lower().startswith((b"<!doctype html", b"<html"))


# ---------------------------------------------------------------- requests


def session():
    """The app's shared session: rate limited, with the SolarViewer User-Agent."""
    from . import utils

    return utils.get_global_session()


def get(url: str, timeout: float = TIMEOUT, stream: bool = False):
    """GET ``url`` on the shared session, without its response cache: these
    answers change by the minute, and images are binary. ``stream=True`` for
    a download read in chunks."""
    kwargs = {"timeout": timeout}
    if stream:
        kwargs["stream"] = True
    source = session()
    from .utils.rate_limiter import CachedSession, RateLimitedSession

    if isinstance(source, CachedSession):
        # Its rate limit and User-Agent, not its response cache: that would
        # write every PNG and JP2 to disk as text and read a stream whole
        response = RateLimitedSession.get(source, url, **kwargs)
    else:
        response = source.get(url, **kwargs)
    status = getattr(response, "status_code", 200)
    if status != 200:
        raise HelioviewerError(refused(HELIOVIEWER, status))
    if not stream and is_web_page(getattr(response, "content", b"")):
        raise WebPage("A web page came instead of Helioviewer's answer")
    return response


def url_of(endpoint: str, **params) -> str:
    """The address of ``endpoint`` with ``params``; None values are left out.
    Brackets, commas and colons stay as they are: Helioviewer reads
    ``[10,1,100]`` literally, and ``16:00:00Z`` is easier to read in a log."""
    query = urlencode({k: v for k, v in params.items() if v is not None}, safe="[],:")
    return f"{BASE}{endpoint}/?{query}"


def iso(when) -> str:
    """A naive UTC datetime as Helioviewer writes it: ``2024-05-14T16:00:00Z``.
    A string already in that form is passed through."""
    if isinstance(when, str):
        if not ISO_Z.match(when):
            raise ValueError(f"Not a UTC time: {when!r}")
        return when if when.endswith("Z") else when + "Z"
    if when.tzinfo is not None:
        when = when.astimezone(timezone.utc).replace(tzinfo=None)
    return when.strftime(HEADER_TIME) + "Z"


def parse_time(text: str) -> datetime:
    """``2024-05-14 16:49:57``, ``2024-05-14T16:49:57.352`` or with a ``Z``, as
    a naive UTC datetime."""
    text = str(text).strip().rstrip("Z").replace("T", " ")
    for form in (CLOSEST_TIME, CLOSEST_TIME + ".%f"):
        try:
            return datetime.strptime(text, form)
        except ValueError:
            pass
    raise ValueError(f"Not a Helioviewer time: {text!r}")


def from_unix(stamp) -> datetime:
    return datetime.fromtimestamp(float(stamp), timezone.utc).replace(tzinfo=None)


def to_unix_ms(when: datetime) -> int:
    return int(when.replace(tzinfo=timezone.utc).timestamp() * 1000)


def _json(response):
    try:
        return response.json()
    except ValueError as e:
        raise HelioviewerError("Helioviewer did not answer in its usual form") from e


# ---------------------------------------------------------------- sources, times


def data_sources() -> dict:
    """The ``getDataSources`` tree: observatory > instrument > [detector >]
    measurement > {sourceId, nickname, layeringOrder, start, end}."""
    data = _json(get(url_of("getDataSources")))
    if not isinstance(data, dict):
        raise HelioviewerError("Helioviewer sent no list of instruments")
    return data


def frame_times(source_id: int, start: datetime, end: datetime, cadence: Optional[int] = None) -> Tuple[List[datetime], str]:
    """The archive's image times between ``start`` and ``end``, from a linked
    JPX movie asked for verbosely (one request, no movie downloaded), and the
    server's message: it says when it had to thin the list to 1000 frames.
    ``cadence`` should be about the archive's own (a cadence of 1 s made the
    server skip frames)."""
    url = url_of(
        "getJPX",
        startTime=iso(start),
        endTime=iso(end),
        sourceId=int(source_id),
        cadence=int(cadence) if cadence else None,
        linked="true",
        verbose="true",
        jpip="true",
    )
    answer = _json(get(url))
    if not isinstance(answer, dict) or "frames" not in answer:
        raise HelioviewerError(f"Helioviewer gave no times of images: {str(answer)[:200]}")
    times = sorted(from_unix(stamp) for stamp in answer["frames"] or [])
    return times, str(answer.get("message") or "")


def data_coverage(source_id: int, start: datetime, end: datetime, resolution: str = "5m") -> List[datetime]:
    """When the archive has images between ``start`` and ``end``, from
    ``getDataCoverage``: at a fine ``resolution`` one entry per image, at a
    coarse one the start of each bin (repeated by its count)."""
    url = url_of(
        "getDataCoverage",
        startDate=to_unix_ms(start),
        endDate=to_unix_ms(end),
        imageLayers=f"[{int(source_id)},1,100]",
        resolution=resolution,
    )
    answer = _json(get(url))
    rows = answer if isinstance(answer, list) else []
    times = []
    for row in rows:
        if not isinstance(row, dict) or int(row.get("sourceId", -1)) != int(source_id):
            continue
        for stamp, count in row.get("data") or []:
            when = from_unix(int(stamp) / 1000)
            if start <= when <= end:
                times.extend([when] * int(count or 0))
    return sorted(times)


@dataclass
class Closest:
    """What ``getClosestImage`` says of the archive image nearest a time."""

    id: Optional[int]
    date: Optional[datetime]
    name: str = ""
    scale: Optional[float] = None  # normalised arcsec per pixel of the original
    scale_correction: float = 1.0  # true arcsec = normalised arcsec × this
    width: Optional[int] = None
    height: Optional[int] = None
    ref_pixel_x: Optional[float] = None
    ref_pixel_y: Optional[float] = None
    rotation: float = 0.0
    rsun: Optional[float] = None  # solar radius in the original's pixels
    dsun: Optional[float] = None  # observer's distance from the Sun, m
    raw: dict = field(default_factory=dict, repr=False)

    @property
    def field_arcsec(self) -> float:
        """How wide the original image is, in normalised arcsec."""
        return (self.width or 0) * (self.scale or 0)


def _number(value, kind=float):
    try:
        return kind(value)
    except (TypeError, ValueError):
        return None


def closest(source_id: int, when: datetime) -> Closest:
    """The archive image of ``source_id`` nearest ``when``, with its true
    time, id and geometry; raises ``NoImage`` when there is none."""
    answer = _json(get(url_of("getClosestImage", date=iso(when), sourceId=int(source_id))))
    if not isinstance(answer, dict) or "error" in answer:
        raise NoImage(f"Helioviewer has no image of it near {when:%Y-%m-%d %H:%M:%S} UTC")
    moment = None
    if answer.get("date"):
        try:
            moment = parse_time(answer["date"])
        except ValueError as e:
            logger.warning("Helioviewer gave an odd image time %r: %s", answer["date"], e)
    return Closest(
        id=_number(answer.get("id"), int),
        date=moment,
        name=str(answer.get("name") or ""),
        scale=_number(answer.get("scale")),
        scale_correction=_number(answer.get("scaleCorrection")) or 1.0,
        width=_number(answer.get("width"), int),
        height=_number(answer.get("height"), int),
        ref_pixel_x=_number(answer.get("refPixelX")),
        ref_pixel_y=_number(answer.get("refPixelY")),
        rotation=_number(answer.get("rotation")) or 0.0,
        rsun=_number(answer.get("rsun")),
        dsun=_number(answer.get("dsun")),
        raw=answer,
    )


# ---------------------------------------------------------------- images


def fov_scale(fov_arcsec: float, width_px: int) -> float:
    """The ``imageScale`` that fits ``fov_arcsec`` across ``width_px`` pixels."""
    return float(fov_arcsec) / max(1, int(width_px))


def _scale_text(value) -> str:
    """A number for a URL: no exponent, no trailing zeros, no ``-0``."""
    value = float(value)
    if value == 0:
        return "0"
    text = f"{value:.6f}".rstrip("0").rstrip(".")
    return text or "0"


def screenshot_url(layers: str, when, image_scale: float, x0: float = 0.0, y0: float = 0.0, width: int = 1024, height: Optional[int] = None) -> str:
    """A rendered PNG from ``takeScreenshot``: ``layers`` (``[10,1,100]`` or
    several, comma-joined) at ``when``, ``image_scale`` normalised arcsec per
    pixel, centred ``x0``, ``y0`` arcsec from disk centre (Solar Y, north
    positive: Helioviewer counts its ``y0`` southward, so the sign turns
    here), ``width`` by ``height`` pixels (square if ``height`` is None),
    without a watermark."""
    return url_of(
        "takeScreenshot",
        date=iso(when),
        imageScale=_scale_text(image_scale),
        layers=layers,
        x0=_scale_text(x0),
        y0=_scale_text(-float(y0)),
        width=str(int(width)),
        height=str(int(height if height is not None else width)),
        display="true",
        watermark="false",
    )


def helioviewer_link(when, image_scale: float, layers: str, x0: float = 0.0, y0: float = 0.0) -> str:
    """The same view on helioviewer.org, for the user to open or share
    (``y0`` Solar Y north positive; the site's ``centerY`` grows south)."""
    query = urlencode(
        {
            "date": iso(when),
            "imageScale": _scale_text(image_scale),
            "imageLayers": layers,
            "centerX": _scale_text(x0),
            "centerY": _scale_text(-float(y0)),
        },
        safe="[],:",
    )
    return f"{SITE}?{query}"


def jp2_image(image_id: int) -> bytes:
    """The archive's JPEG 2000 file of image ``image_id`` (about 1 MB)."""
    response = get(url_of("getJP2Image", id=int(image_id)))
    content = response.content
    if not content or content[:50].lstrip().startswith(b"{") or content[:50].lstrip().startswith(b"<"):
        raise HelioviewerError(f"Helioviewer sent no JP2 image for id {image_id}")
    return content


def jp2_header_xml(image_id: int) -> str:
    """The XML header of image ``image_id``: ``<meta><fits>…</fits><helioviewer>…</helioviewer></meta>``."""
    text = get(url_of("getJP2Header", id=int(image_id))).text
    if not text.strip() or text.lstrip().startswith("{"):
        raise HelioviewerError(f"Helioviewer sent no header for image {image_id}")
    return text


def header_from_xml(text: str):
    """The ``<fits>`` part of a JP2 header as an ``astropy.io.fits.Header``:
    numbers as numbers, the rest as strings; keys FITS cannot take are left out."""
    from astropy.io import fits

    root = ET.fromstring(text.strip())
    section = root.find("fits") if root.tag != "fits" else root
    if section is None:
        raise HelioviewerError("The JP2 header has no FITS section")
    header = fits.Header()
    for element in section:
        value = element.text
        if value is None:
            continue
        value = value.strip()
        for convert in (int, float):
            try:
                value = convert(value)
                break
            except ValueError:
                pass
        if isinstance(value, str) and value.upper() in ("T", "F") and element.tag in ("SIMPLE", "EXTEND"):
            value = value.upper() == "T"
        try:
            header[element.tag] = value
        except (ValueError, KeyError) as e:
            logger.debug("JP2 header key %s left out: %s", element.tag, e)
    return header


def jp2_header(image_id: int):
    """The FITS header of image ``image_id``, as astropy reads it."""
    return header_from_xml(jp2_header_xml(image_id))


# ---------------------------------------------------------------- events


def event_instants(start: datetime, end: datetime) -> List[datetime]:
    """The instants flares between ``start`` and ``end`` are asked at."""
    span = max(0.0, (end - start).total_seconds())
    gaps = min(MOST_EVENT_CALLS - 1, math.ceil(span / EVENT_STEP))
    return [start + timedelta(seconds=span * i / max(1, gaps)) for i in range(gaps + 1)]


def event_gap(start: datetime, end: datetime) -> float:
    """Seconds between two of those instants: a flare shorter than this can
    fall between them, and is then not among :func:`events`."""
    instants = event_instants(start, end)
    return (instants[1] - instants[0]).total_seconds() if len(instants) > 1 else 0.0


def events(start: datetime, end: datetime, types: Sequence[str] = EVENT_TYPES, check: Optional[Callable[[], None]] = None) -> List[dict]:
    """HEK events of ``types`` between ``start`` and ``end``, as Helioviewer's
    flat rows (``event_type``, ``frm_name``, ``event_starttime``,
    ``event_peaktime``, ``event_endtime``, ``hpc_x``, ``hpc_y``, ``fl_goescls``,
    ``ar_noaanum``, ``kb_archivid``…). Helioviewer only answers with the events
    active at one instant, so the range is asked at several
    (:func:`event_instants`). Active regions last the day, so one instant is
    enough for them. ``check`` is called between requests, to stop."""
    types = tuple(types)
    rows: dict = {}
    short = tuple(t for t in types if t != "AR")
    if "AR" in types:
        _add_events(rows, start + (end - start) / 2, ("AR",))
    if short:
        for when in event_instants(start, end):
            if check:
                check()
            _add_events(rows, when, short)
    return list(rows.values())


def _add_events(rows: dict, when: datetime, types: Iterable[str]):
    layers = ",".join(f"[{t},all,1]" for t in types)
    answer = _json(get(url_of("getEventsByEventLayers", startTime=iso(when), eventLayers=layers)))
    if not isinstance(answer, list):  # an error, which must not read as a quiet day
        raise HelioviewerError(f"Helioviewer gave no events: {str(answer)[:200]}")
    for row in answer:
        if not isinstance(row, dict):
            continue
        key = row.get("kb_archivid") or (row.get("event_type"), row.get("frm_name"), row.get("event_starttime"), row.get("hpc_x"))
        rows.setdefault(key, row)


def event_times(row: dict) -> Tuple[Optional[datetime], Optional[datetime], Optional[datetime]]:
    """An event row's (start, peak, end), None where it gives none."""
    out = []
    for key in ("event_starttime", "event_peaktime", "event_endtime"):
        try:
            out.append(parse_time(row[key]) if row.get(key) else None)
        except ValueError:
            out.append(None)
    return tuple(out)


# ---------------------------------------------------------------- science data, reachability


def sci_script(source_ids: Sequence[int], start: datetime, end: datetime, image_scale: float = 2.4, lang: str = "sunpy", provider: str = "vso") -> str:
    """A ready-to-run sunpy (or ``lang="sswidl"``) script that downloads the
    original science data of ``source_ids`` between ``start`` and ``end``."""
    url = url_of(
        "getSciDataScript",
        imageScale=_scale_text(image_scale),
        sourceIds="[" + ",".join(str(int(s)) for s in source_ids) + "]",
        startDate=iso(start),
        endDate=iso(end),
        lang=lang,
        provider=provider,
    )
    text = get(url).text
    if not text.strip():
        raise HelioviewerError("Helioviewer sent an empty script")
    return text


# ---------------------------------------------------------------- FITS from a JP2


def cache_root() -> Path:
    """Where Helioviewer files are kept: ``$XDG_CACHE_HOME/solarviewer/helioviewer``."""
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "solarviewer" / "helioviewer"


def fits_folder() -> Path:
    return cache_root() / "fits"


def safe_name(text: str) -> str:
    """``text`` as it can stand in a file name: ``AIA 171`` → ``AIA_171``."""
    return re.sub(r"[^A-Za-z0-9.+-]+", "_", text).strip("_")


def fits_path(name: str, observed: datetime, whole: bool = False, folder: Optional[Path] = None) -> Path:
    """Where the FITS file of an instrument's image is kept. The viewer names
    its tab after the file: ``AIA_171_20240514_164957.fits`` for the whole
    image, ``…_small.fits`` for a reduced one."""
    return Path(folder or fits_folder()) / f"{safe_name(name)}_{observed:%Y%m%d_%H%M%S}{'' if whole else '_small'}.fits"


def halvings(side: int) -> int:
    """How often an archive image ``side`` pixels across is halved for the
    viewer when it is not asked for whole: while ``SMALL_SIDE`` are left
    (4096 gives 1024, 3040 gives 1520, 1024 stays as it is)."""
    count = 0
    while side >> (count + 1) >= SMALL_SIDE:
        count += 1
    return count


def fits_from_jp2(jp2: bytes, header, reduce: Optional[int] = None, history: str = FITS_HISTORY):
    """A ``sunpy.map.Map`` of a JP2's pixels under its archive header.
    ``reduce`` is Pillow's: the number of JPEG 2000 resolution levels left
    out, each halving the image (``halvings`` unless given). The pixel
    scale and reference pixel are corrected for it. The picture's first row
    is its top (solar north); FITS counts rows from the bottom, so the rows
    are turned over, as sunpy's own JP2 reader does."""
    import io

    import numpy as np
    from PIL import Image

    image = Image.open(io.BytesIO(jp2))
    reduce = halvings(max(image.size)) if reduce is None else int(reduce)
    if reduce:
        image.reduce = reduce
    image.load()
    data = np.asarray(image.convert("L") if image.mode not in ("L", "I;16", "I") else image).astype(np.float32)
    data = np.ascontiguousarray(data[::-1])
    header = header.copy()
    factor = 2 ** reduce
    if factor > 1:
        for key in ("CDELT1", "CDELT2", "CD1_1", "CD1_2", "CD2_1", "CD2_2"):  # (some telescopes write a matrix alone)
            if key in header:
                header[key] = float(header[key]) * factor
        for key in ("CRPIX1", "CRPIX2"):
            if key in header:
                header[key] = (float(header[key]) - 0.5) / factor + 0.5
    header["NAXIS1"], header["NAXIS2"] = data.shape[1], data.shape[0]
    header["BITPIX"] = -32
    for key in ("BLANK", "BSCALE", "BZERO"):
        header.remove(key, ignore_missing=True)
    header.add_history(history)
    import sunpy.map

    return sunpy.map.Map(data, header)


def fits_for(frame, name: str, whole: bool = False, folder: Optional[Path] = None, check: Optional[Callable[[], None]] = None) -> Path:
    """A FITS file of the archive image behind ``frame`` of the instrument
    ``name``, written once into ``folder`` (the cache's ``fits`` folder by
    default) and reused after: the ``whole`` image, or one of about
    ``SMALL_SIDE`` pixels. The frame's ``image_id`` is looked up from its
    observed time if it has none, and set. ``check`` is called between
    requests, to stop."""
    path = fits_path(name, frame.observed, whole, folder)
    if path.exists():
        os.utime(path)  # used now: the cache's trim takes the oldest first
        return path
    check = check or (lambda: None)
    if getattr(frame, "image_id", None) is None:
        found = closest(frame.source_id, frame.observed)
        if found.id is None:
            raise HelioviewerError("Helioviewer has no file of this image")
        frame.image_id = found.id
        if found.date is not None and getattr(frame, "observed", None) != found.date:
            logger.info("Frame %s observed %s, archive image %s is of %s", frame.index, frame.observed, found.id, found.date)
    check()
    jp2 = jp2_image(frame.image_id)
    check()
    header = jp2_header(frame.image_id)
    check()
    solar_map = fits_from_jp2(jp2, header, 0 if whole else None)
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f".{os.getpid():x}.{threading.get_ident():x}.{path.name}.part")  # (a cancelled fetch can be at it still)
    try:
        solar_map.save(str(partial), filetype="fits", overwrite=True)
        partial.replace(path)
    except Exception:
        try:
            partial.unlink()
        except OSError:
            pass
        raise
    return path
