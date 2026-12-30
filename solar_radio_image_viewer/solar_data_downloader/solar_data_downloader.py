"""
Solar data download and preparation for SolarViewer.

Downloads images from the observatories below and prepares them so that
SolarViewer shows them correctly: one 2-D image per file in the primary HDU,
solar north up with the Sun at the reference pixel, exposure-normalised
where the data are raw counts, a standard WCS (HPLN-TAN/HPLT-TAN in
arcsec) and an ISO DATE-OBS. Every prepared image is saved as 32-bit
floats.

- SDO/AIA: level 1 to level 1.5 with aiapy (pointing update, optional PSF
  deconvolution, registration, degradation correction, DN/s)
- SDO/HMI: north up and Sun-centred at the native 0.504"/px
- IRIS slit-jaw images: one file per exposure with that exposure's time,
  pointing and exposure time, DN/s, north up
- SOHO/EIT: the level 1 product where SDAC has it (dark, flat, degridding,
  degradation and exposure corrected), else level 0 made DN/s, with the
  corrected start time of its header; north up
- SOHO/LASCO C2 and C3: level 0.5 calibrated to mean solar brightness as
  NRL's level 1 pipeline does (bias, exposure, calibration factor,
  vignetting, C3 stray-light ramp and mask, distortion), north up; see
  lasco_calibration.py and LASCO_CALIBRATION.md
- SOHO/MDI: north up (the level 1.8 product arrives in a tar file)
- GOES/SUVI: level 2 composites rewritten into the primary HDU; level 1b
  rotated north up
- STEREO/SECCHI: COR1 and COR2 polarizer triplets calibrated to mean solar
  brightness (on-board processing undone, bias, exposure, calibration
  factor, vignetting, Mueller combination, COR2 distortion, masks), north
  up, with the team's monthly minimum background in a second HDU; EUVI
  with its bias, filter and flat corrected, DN/s, north up; see
  secchi_calibration.py and SECCHI_CALIBRATION.md

Downloads go through SunPy's Fido (the VSO, NOAA) or, for SDO with an
email address registered at JSOC, through a JSOC export. Some networks
hand out IPv6 addresses that do not route; the downloader notices that
and prefers IPv4, which is the difference between a search taking seconds
and minutes.
"""

import asyncio
import errno
import os
import re
import shutil
import signal
import socket
import tarfile
import threading
import time
import warnings
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timedelta
from functools import partial
from urllib.error import HTTPError

import numpy as np
from astropy.io import fits
import astropy.units as u

from ..utils import left_files, network
from ..utils.network import NO_FOLDER_PAGE, folder_links, noted_reason, plain_reason
from ..utils.whole_files import whole_file

try:
    from aiapy.calibrate import register, update_pointing, correct_degradation
    from aiapy.calibrate.utils import get_pointing_table, get_correction_table
    from aiapy.psf import deconvolve as aia_deconvolve

    HAS_AIAPY = True
except ImportError:  # the AIA steps that need it are skipped, with a note
    HAS_AIAPY = False

# Default download settings
DEFAULT_MAX_CONN = 5  # simultaneous connections
DEFAULT_MAX_SPLITS = 3  # parallel parts per file
DEFAULT_MAX_RETRIES = 4  # retries of the files that failed
DEFAULT_TIMEOUT = 120  # seconds without data before a file is abandoned and retried

TIME_FORMAT = "%Y.%m.%d %H:%M:%S"

# SDO series at JSOC
AIA_SERIES = {"12s": "aia.lev1_euv_12s", "24s": "aia.lev1_uv_24s", "1h": "aia.lev1_vis_1h"}
WAVELENGTHS = {
    "12s": ["94", "131", "171", "193", "211", "304", "335"],
    "24s": ["1600", "1700"],
    "1h": ["4500"],
}
# HMI series: the key is what the interfaces call it. Only the 45 s series
# are served by the VSO; the 720 s ones need a JSOC export (an email).
HMI_SERIES = {
    "M_45s": "hmi.M_45s",
    "M_720s": "hmi.M_720s",
    "Ic_45s": "hmi.Ic_45s",
    "Ic_720s": "hmi.Ic_720s",
    "Ic_noLimbDark_720s": "hmi.Ic_noLimbDark_720s",
    "V_45s": "hmi.V_45s",
    "V_720s": "hmi.V_720s",
}
HMI_PHYSOBS = {"M": "LOS_magnetic_field", "Ic": "intensity", "V": "LOS_velocity"}
# The MDI series JSOC keeps for good (a JSOC export, an email): the level 1.8.2
# magnetograms every 96 min and the continuum every 6 h. The VSO serves the
# 1 min magnetograms and 12 min continuum where they were taken.
MDI_SERIES = {"M_96m": "mdi.fd_M_96m_lev182", "Ic_6h": "mdi.fd_ic_06h"}
JSOC_REGISTER = "http://jsoc.stanford.edu/ajax/register_email.html"  # where an address is registered for exports
EMAIL = re.compile(r"[^@\s,;<>]+@([^@\s.,;<>]+\.)+[^@\s.,;<>]+")


def _quiet():
    import logging

    warnings.filterwarnings("ignore")
    logging.getLogger("sunpy").setLevel(logging.ERROR)


class ArchiveError(RuntimeError):
    """An archive could not be searched, or sent none of the files it lists.
    (One that was searched and holds nothing gives an empty list.)"""


# ------------------------------------------------------------------ network
prefer_ipv4 = partial(network.prefer_ipv4, "sdac.virtualsolar.org")


def _downloader(max_conn, max_splits, timeout, progress):
    """A downloader that abandons a file when no data has arrived for
    ``timeout`` seconds (a stalled connection), so the retry loop can try it
    again. A slow file that keeps receiving data is never cut off."""
    import aiohttp
    from parfive import SessionConfig

    from .transfers import Downloader

    timeouts = aiohttp.ClientTimeout(total=None, sock_connect=timeout, sock_read=timeout)
    if prefer_ipv4():

        def session(config):
            return aiohttp.ClientSession(
                connector=aiohttp.TCPConnector(family=socket.AF_INET),
                timeout=timeouts,
                headers=config.headers,
            )

        config = SessionConfig(aiohttp_session_generator=session)
    else:
        config = SessionConfig(timeouts=timeouts)
    return Downloader(max_conn=max_conn, max_splits=max_splits, progress=progress, config=config)


@contextmanager
def _signals_given_back():
    """parfive takes SIGINT and SIGTERM over for its downloads and does not
    give them back: a stop asked before the next one, or while the files are
    prepared, would go unheard."""
    if threading.current_thread() is not threading.main_thread():
        yield  # (it only takes them in the main thread)
        return
    handlers = {number: signal.getsignal(number) for number in (signal.SIGINT, signal.SIGTERM)}
    try:
        yield
    finally:
        for number, handler in handlers.items():
            signal.signal(number, handler)


def _transfer(download):
    """The parfive Results of ``download()``. Told to stop, parfive removes
    the files it was in the middle of and lists them as failed."""
    with _signals_given_back():
        results = download()
    if any(isinstance(error.exception, asyncio.CancelledError) for error in results.errors):
        raise KeyboardInterrupt
    return results


def _count_of(number, one="file"):
    """"1 file", "1200 HMI files": without a comma, as the window reads its figures
    from these lines."""
    return f"{number} {one}{'' if number == 1 else 's'}"


def _worth_another_try(error):
    """Whether a file that failed may arrive the next time: not one that the
    archive gave no address for, nor one that the disk has no room for."""
    no_room = errno.ENOSPC, errno.EDQUOT, errno.EFBIG
    return bool(error.url) and getattr(error.exception, "errno", None) not in no_room


def _fetch(download, again, max_retries=DEFAULT_MAX_RETRIES):
    """The parfive Results of ``download()``, with ``again(results)`` for the
    files that failed, up to ``max_retries`` times."""
    results, given_up = _transfer(download), []
    for retry in range(1, max_retries + 1):
        given_up += [error for error in results.errors if not _worth_another_try(error)]
        results.errors[:] = [error for error in results.errors if _worth_another_try(error)]
        if not results.errors:
            break
        here = f"{_count_of(len(results))} {'is' if len(results) == 1 else 'are'} here"
        print(f"\nRetrying {_count_of(len(results.errors), 'failed download')} (attempt {retry}/{max_retries}); {here}", flush=True)
        time.sleep(2)
        results = _transfer(lambda: again(results))
    results.errors.extend(given_up)
    _report_errors(results)
    return results


def robust_fido_fetch(
    result,
    output_dir,
    max_conn=DEFAULT_MAX_CONN,
    max_splits=DEFAULT_MAX_SPLITS,
    max_retries=DEFAULT_MAX_RETRIES,
    timeout=DEFAULT_TIMEOUT,
    progress=True,
):
    """Fido.fetch of a search ``result`` (or a list of them) with retries
    of the files that failed, each retry with fewer connections. Returns
    the parfive Results (``.errors`` lists what still failed); raises
    ArchiveError when nothing arrived."""
    from sunpy.net import Fido

    results = result if isinstance(result, list) else [result]

    def download():
        path, downloader = os.path.join(output_dir, "{file}"), _downloader(max_conn, max_splits, timeout, progress)
        try:
            return Fido.fetch(*results, path=path, downloader=downloader)
        except PermissionError:  # (the folder's)
            raise
        except Exception as e:  # (a file that fails is in the Results: the VSO is asked first where the files are)
            raise ArchiveError(f"The archive did not say where the files are: {plain_reason(e)}") from e

    os.makedirs(output_dir, exist_ok=True)  # (made only now: a search that finds nothing leaves no folder)
    print(
        f"Fetching up to {max_conn} files at a time ({max_retries} more tries for one that fails or stalls for {timeout} s)",
        flush=True,
    )
    return _fetch(
        download,
        lambda failed: Fido.fetch(
            failed, downloader=_downloader(max(1, max_conn // 2), max_splits, timeout, progress)
        ),
        max_retries,
    )


def _report_errors(downloaded):
    """Say how many files arrived and why the others did not. Raises
    ArchiveError when none did."""
    failed = len(downloaded.errors)
    if not failed:
        print(f"\nSuccessfully downloaded {_count_of(len(downloaded))}.", flush=True)
        return
    reasons = Counter(
        plain_reason(error.exception) if error.url else "the archive gave no address for it" for error in downloaded.errors
    ).most_common(5)
    if not len(downloaded):
        none = "The file did not arrive" if failed == 1 else f"None of the {failed} files arrived"
        raise ArchiveError(f"{none}: {'; '.join(reason for reason, _ in reasons)}")
    print("\n" + "=" * 60 + f"\nWARNING: {_count_of(failed)} failed to download\n" + "=" * 60)
    for reason, n in reasons:
        print(f"  - {reason}" + (f" ({n} files)" if n > 1 else ""))
    print("\nThe provider may be slow or down: try again later, or with a coarser cadence.", flush=True)


def _fetch_urls(urls, output_dir, filenames=None, max_conn=DEFAULT_MAX_CONN, max_retries=DEFAULT_MAX_RETRIES):
    """Download plain URLs (a JSOC export) in parallel, with retries. Returns
    the paths that arrived; raises ArchiveError when none did."""
    os.makedirs(output_dir, exist_ok=True)
    downloader = _downloader(max_conn, 1, DEFAULT_TIMEOUT, True)
    for i, url in enumerate(urls):
        downloader.enqueue_file(url, path=output_dir, filename=filenames[i] if filenames else None)
    return [str(p) for p in _fetch(downloader.download, downloader.retry, max_retries)]


# -------------------------------------------------------------- time helpers
def _parse_time(text):
    """A 'YYYY.MM.DD HH:MM:SS' string (or ISO) as a datetime."""
    text = str(text).strip().replace("_", " ").replace("T", " ")
    for fmt in (
        TIME_FORMAT,
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M:%S.%f",
        "%Y.%m.%d %H:%M",
        "%Y-%m-%d %H:%M",
        "%Y.%m.%d",
        "%Y-%m-%d",
    ):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise ValueError(f"Cannot read the time {text!r}; use YYYY.MM.DD HH:MM:SS")


def _sample_attrs(sample):
    """The Fido attribute asking for one image every ``sample`` seconds, or
    nothing for every image."""
    from sunpy.net import attrs as a

    return [a.Sample(float(sample) * u.second)] if sample else []


def _jsoc_record(series, start_dt, end_dt, sample=None, wavelength=None):
    """A JSOC record set string for ``series`` over the time range, every
    ``sample`` seconds (the series' own cadence when None), e.g.
    aia.lev1_euv_12s[2022.05.19_12:00:00_UTC-2022.05.19_13:00:00_UTC@60s][171].
    JSOC rounds each end to the nearest record slot, so the set can reach a
    slot past either end: _jsoc_resolve trims it to the window. (A
    start/duration range counts whole slots instead, rounded down: 3 h of
    the 96 min MDI series is one record.)"""
    cadence = f"@{int(round(float(sample)))}s" if sample else ""
    stamp = "%Y.%m.%d_%H:%M:%S"
    record = f"{series}[{start_dt.strftime(stamp)}_UTC-{end_dt.strftime(stamp)}_UTC{cadence}]"
    if wavelength is not None:
        record += f"[{int(wavelength)}]"
    return record


def _trec_utc(t_rec):
    """A JSOC T_REC ('2005.03.02_00:00:00_TAI' or '2024-05-01T00:00:09Z')
    as a UTC datetime, or None."""
    from astropy.time import Time

    text = str(t_rec).strip()
    if not text[:4].isdigit():
        return None
    scale = "tai" if text.endswith("_TAI") else "utc"
    iso = text[:19].replace(".", "-", 2).replace("_", "T")
    try:
        return Time(iso, scale=scale).utc.to_datetime()
    except ValueError:
        return None


def _jsoc_query(record, key):
    """The keywords ``key`` of the records in ``record``."""
    import drms

    prefer_ipv4()
    try:
        return drms.Client().query(record, key=key)
    except Exception as e:
        raise ArchiveError(f"JSOC could not be searched: {plain_reason(e)}") from e


def _jsoc_resolve(record, start_dt, end_dt):
    """``record`` (from _jsoc_record) with its range set to the first and
    last record inside the window, so that what is counted and what is
    exported are the same records; '' when the window holds none. Raises
    ArchiveError when JSOC cannot be asked."""
    keys = _jsoc_query(record, "T_REC")
    # (without a record there is no column either)
    stamped = [(t, when) for t in keys.get("T_REC", ()) if (when := _trec_utc(t)) is not None]
    # a slot stamped in TAI (MDI, HMI) sits 32 to 37 s before the UTC hour it
    # is named for: allow half the spacing of the records, up to 40 s
    gaps = sorted((b[1] - a[1]).total_seconds() for a, b in zip(stamped, stamped[1:]))
    slack = timedelta(seconds=min(40.0, gaps[len(gaps) // 2] / 2 if gaps else 40.0))
    inside = [t for t, when in stamped if start_dt - slack <= when <= end_dt + slack]
    if not inside:
        return ""
    series, rest = record.split("[", 1)
    cadence = re.search(r"@[^\]]+", rest.split("]", 1)[0])
    return f"{series}[{inside[0]}-{inside[-1]}{cadence.group(0) if cadence else ''}]" + rest.split("]", 1)[1]


def aiaexport(wavelength, cadence, start_time, end_time, sample=None):
    """The JSOC record set for AIA ``wavelength`` at the series ``cadence``
    ('12s', '24s' or '1h')."""
    if cadence not in AIA_SERIES:
        raise ValueError(f"Invalid cadence '{cadence}'. Use '12s', '24s', or '1h'.")
    if str(wavelength) not in WAVELENGTHS[cadence]:
        raise ValueError(f"{wavelength} Å image not available for {cadence} cadence")
    return _jsoc_record(AIA_SERIES[cadence], _parse_time(start_time), _parse_time(end_time), sample, wavelength)


def hmiexport(series, start_time, end_time, sample=None):
    """The JSOC record set for the HMI ``series`` (a key of HMI_SERIES)."""
    if series not in HMI_SERIES:
        raise ValueError(f"Invalid HMI series '{series}'. Use one of: {', '.join(HMI_SERIES)}")
    return _jsoc_record(HMI_SERIES[series], _parse_time(start_time), _parse_time(end_time), sample)


def aia_cadence(wavelength):
    """The AIA series cadence ('12s', '24s' or '1h') that has ``wavelength``."""
    for cadence, wavelengths in WAVELENGTHS.items():
        if str(wavelength) in wavelengths:
            return cadence
    return None


def get_key(val, my_dict):
    """The key of ``my_dict`` whose value is ``val``, or None."""
    for key, value in my_dict.items():
        if val == value:
            return key
    return None


def get_time_list(start_time, end_time, interval_seconds=0.5):
    """'HH:MM:SS' strings from ``start_time`` to ``end_time`` every
    ``interval_seconds``."""
    stt, ett = _parse_time(start_time), _parse_time(end_time)
    times = []
    while stt <= ett:
        times.append(stt.strftime("%H:%M:%S"))
        stt += timedelta(seconds=interval_seconds)
    return times


# ----------------------------------------------------------- map preparation
def _roll_degrees(smap):
    """How far the map's pixel grid is turned from solar north, in degrees."""
    pc = smap.rotation_matrix
    return float(np.degrees(np.arctan2(pc[1, 0], pc[0, 0])))


def _north_up(smap, steps):
    """The map turned so that solar north is up and its reference
    coordinate (the Sun's centre for full-disk and coronagraph images) sits
    at the image centre. The map's own rotation matrix is what rotate()
    undoes when it is given no angle; the header then records no roll.
    Maps already north up are only re-centred when the reference pixel is
    off centre."""
    from sunpy.map import Map

    roll = _roll_degrees(smap)
    data = smap.data if smap.data.dtype.kind == "f" else smap.data.astype(np.float32)
    smap = Map(data, smap.meta)
    if abs(roll) > 0.01:
        turned = smap.rotate(recenter=True, missing=np.nan, order=3)
        steps.append(f"Rotated {-roll:.3f} deg to solar north, reference coordinate centred")
        return turned
    centre = ((smap.data.shape[1] - 1) / 2, (smap.data.shape[0] - 1) / 2)
    ref = (smap.reference_pixel.x.value, smap.reference_pixel.y.value)
    if abs(centre[0] - ref[0]) > 0.5 or abs(centre[1] - ref[1]) > 0.5:
        turned = smap.rotate(recenter=True, missing=np.nan, order=3)
        steps.append("Reference coordinate centred")
        return turned
    return smap


def _is_per_second(unit):
    unit = str(unit or "").replace(" ", "")
    return "/s" in unit or unit.endswith("s-1") or unit.endswith("s^-1")


def _per_second(smap, steps, exptime=None):
    """The map in counts per second, unless it already is or has no
    exposure time."""
    from sunpy.map import Map

    unit = str(smap.meta.get("bunit", "") or "")
    if _is_per_second(unit):
        return smap
    if exptime is None:
        try:
            exptime = float(smap.exposure_time.to_value(u.s))
        except Exception:
            return smap
    if not np.isfinite(exptime) or exptime <= 0:
        return smap
    meta = dict(smap.meta)
    meta["bunit"] = f"{unit or 'DN'}/s"
    steps.append(f"Divided by the exposure time ({exptime:.4g} s)")
    return Map(np.asarray(smap.data, dtype=np.float32) / np.float32(exptime), meta)


def _standard_header(smap, steps, extra=None):
    """The map with a header SolarViewer reads at face value: an ISO
    DATE-OBS (SOHO splits date and time), HPLN-TAN/HPLT-TAN axes in arcsec
    (SOHO writes SOLAR-X), and a HISTORY of what was done."""
    from sunpy.map import Map

    meta = dict(smap.meta)
    try:
        meta["date-obs"] = smap.date.isot
    except Exception:
        pass
    for key in ("time-obs", "date_obs"):
        meta.pop(key, None)
    if str(meta.get("ctype1", "")).upper().startswith("SOLAR"):
        meta["ctype1"], meta["ctype2"] = "HPLN-TAN", "HPLT-TAN"
    for key, unit in zip(("cunit1", "cunit2"), smap.spatial_units):
        meta[key] = unit.to_string("fits")  # (EIT writes none, which would mean degrees)
    if extra:
        meta.update(extra)
    history = meta.get("history")
    lines = list(history) if isinstance(history, (list, tuple)) else str(history).splitlines() if history else []
    lines += [f"SolarViewer: {step}" for step in steps]
    meta["history"] = "\n".join(lines)
    return Map(smap.data, meta)


def _save_map(smap, path):
    """Save ``smap`` as a plain FITS file: 32-bit floats in the primary HDU."""
    from sunpy.map import Map

    data = smap.data
    if data.dtype != np.float32:
        data = data.astype(np.float32)
    with whole_file(path) as unfinished:
        Map(data, smap.meta).save(unfinished, filetype="fits", overwrite=True)
    return path


def _strip_fits(name):
    for ending in (".fits.gz", ".fts.gz", ".fits.fz", ".fits", ".fts", ".fit"):
        if name.lower().endswith(ending):
            return name[: -len(ending)]
    return name


# Ends the name of a coronagraph or EUVI image that could not be calibrated, so
# that it does not take the place of one that was
UNCALIBRATED = "_uncalibrated"


def _out_name(path, output_dir, suffix="_prepped"):
    """The output path for the prepared version of ``path``."""
    return os.path.join(output_dir, f"{_strip_fits(os.path.basename(path))}{suffix}.fits")


def _clean_header(header):
    """A copy of a FITS ``header`` without the cards astropy cannot parse
    (SUVI level 1b has a broken CONTINUE card) and without comments."""
    clean = fits.Header()
    for card in header.cards:
        try:
            value = card.value
        except Exception:
            continue
        if card.keyword in ("", "COMMENT", "HISTORY", "CONTINUE"):
            continue
        try:
            clean[card.keyword] = (value, card.comment)
        except Exception:
            continue
    return clean


def _read_map(path):
    """``path`` as a sunpy Map, reading the first HDU with an image (SUVI
    level 1b and HMI keep theirs in the first extension) and cleaning the
    header when sunpy cannot read the file as it is."""
    from sunpy.map import Map

    try:
        return Map(path)
    except Exception:
        pass
    with fits.open(path) as hdul:
        for hdu in hdul:
            if hdu.data is not None and getattr(hdu.data, "ndim", 0) >= 2:
                return Map(np.array(hdu.data), _clean_header(hdu.header))
    raise ValueError(f"No image in {os.path.basename(path)}")


# per-instrument preparation ------------------------------------------------
def _eit_level_0(smap, steps):
    """An EIT level 0 map with what its header says in its own way and level 1
    has as a matter of course: that SOHO was upside down (for about half of
    each year since 2003), and the start time corrected for the clock on
    board, minutes from the DATE_OBS."""
    from sunpy.map import Map

    meta = dict(smap.meta, bunit="DN")
    meta["crota2"] = -float(meta.get("sc_roll") or 0)
    corrected = re.search(r"CORRECTED DATE_OBS\s*=\s*'([^']+)'", str(meta.get("comment", "")))
    if corrected:
        steps.append(f"Start time by the header's CORRECTED DATE_OBS (DATE_OBS is {meta.get('date_obs')})")
        meta["date_obs"] = corrected.group(1)
    steps.append("Level 0: not corrected for the dark current, grid, flat field and degradation")
    return Map(smap.data, meta)


def _prepare_generic(path, output_dir, options, per_second):
    """North up, reference coordinate centred, per second when asked,
    standard header."""
    steps = []
    smap = _read_map(path)
    if smap.meta.get("instrume") == "EIT" and not smap.meta.get("level"):
        smap = _eit_level_0(smap, steps)
    if per_second:
        smap = _per_second(smap, steps)
    smap = _north_up(smap, steps)
    smap = _standard_header(smap, steps)
    return [_save_map(smap, _out_name(path, output_dir))]


def _aia_level(options):
    """The level in the name of an AIA image prepared with ``options``: 1.5,
    and what sets it apart from the usual level 1.5, so that another
    processing does not replace the image that is there."""
    return (
        "lev1.5"
        + ("_psf" if options.get("apply_psf") else "")
        + ("" if options.get("apply_degradation", True) else "_nodeg")
        + ("" if options.get("apply_exposure_norm", True) else "_dn")
    )


def _prepare_aia(path, output_dir, options):
    """Level 1 to level 1.5 with aiapy."""
    from sunpy.map import Map

    steps = []
    smap = Map(path)
    header_pointing = "Pointing as in the level 1 header: "
    if options.get("pointing_table") is not None:
        try:
            smap = update_pointing(smap, pointing_table=options["pointing_table"])
            steps.append("Pointing updated from the JSOC master pointing table")
        except Exception as e:
            print(f"  - Warning: could not update the pointing: {plain_reason(e)}", flush=True)
            steps.append(header_pointing + noted_reason(e))
    else:
        steps.append(header_pointing + "the master pointing table could not be fetched")
    if options.get("apply_psf"):
        smap = aia_deconvolve(smap, iterations=25)
        steps.append("PSF deconvolved (Richardson-Lucy, 25 iterations)")
    smap = register(smap)
    steps.append("Registered: north up, 0.6 arcsec/pixel, Sun centred (level 1.5)")
    if options.get("apply_degradation", True):
        try:
            smap = correct_degradation(smap, correction_table=options.get("correction_table"))
            steps.append("Corrected for the instrument degradation")
        except Exception as e:
            print(f"  - Warning: could not correct the degradation: {plain_reason(e)}", flush=True)
            steps.append(f"Not corrected for the instrument degradation: {noted_reason(e)}")
            options = dict(options, apply_degradation=False)  # (its name says so)
    if options.get("apply_exposure_norm", True):
        smap = _per_second(smap, steps)
    smap = _standard_header(smap, steps, {"lvl_num": 1.5})
    base = _strip_fits(os.path.basename(path))
    out = f"{base[: -len('lev1')] if base.endswith('lev1') else base + '_'}{_aia_level(options)}.fits"
    return [_save_map(smap, os.path.join(output_dir, out))]


def _prepare_iris_sji(path, output_dir, options):
    """One 2-D file per slit-jaw exposure of an IRIS level 2 cube, each with
    its own time, exposure time and pointing from the cube's auxiliary
    table, in DN/s and turned north up. Exposures with no data are skipped,
    and those outside ``options["window"]``: a cube holds a whole
    observation, of hours. With a cadence set only one exposure per
    interval is kept."""
    from sunpy.map import Map

    outputs = []
    sample = float(options.get("sample") or 0)
    begin, end = options.get("window") or (datetime.min, datetime.max)
    with fits.open(path) as hdul:
        header = hdul[0].header
        cube = hdul[0].data
        if cube is None or cube.ndim != 3:
            raise ValueError("not an IRIS slit-jaw cube")
        aux, columns = None, {}
        if len(hdul) > 1 and hdul[1].data is not None and getattr(hdul[1].data, "ndim", 0) == 2:
            aux = np.asarray(hdul[1].data, dtype=float)
            skip = ("NAXIS", "NAXIS1", "NAXIS2", "BITPIX", "PCOUNT", "GCOUNT")
            columns = {
                k: int(hdul[1].header[k])
                for k in hdul[1].header
                if k not in skip and isinstance(hdul[1].header[k], (int, np.integer))
            }
        start = None
        for key in ("STARTOBS", "DATE_OBS", "DATE-OBS"):  # TIME counts from STARTOBS
            if header.get(key):
                try:
                    start = datetime.fromisoformat(str(header[key]).rstrip("Z"))
                    break
                except ValueError:
                    continue
        base = _strip_fits(os.path.basename(path))
        frame_header = _clean_header(header)
        for key in ("NAXIS3", "CTYPE3", "CUNIT3", "CRVAL3", "CRPIX3", "CDELT3", "PC3_1", "PC3_2", "PC3_3", "PC1_3", "PC2_3"):
            frame_header.remove(key, ignore_missing=True)
        frame_header["NAXIS"] = 2
        for key in ("CUNIT1", "CUNIT2"):
            if not frame_header.get(key):
                frame_header[key] = "arcsec"

        def column(name, i):
            if aux is None or name not in columns or columns[name] >= aux.shape[1]:
                return None
            value = aux[i, columns[name]]
            return float(value) if np.isfinite(value) else None

        last_kept = None
        for i in range(cube.shape[0]):
            frame = cube[i]
            if not np.any(frame > -199):  # a missing exposure is all -200
                continue
            seconds = column("TIME", i)
            when = start + timedelta(seconds=seconds) if (start is not None and seconds is not None) else None
            if when is not None and not begin <= when <= end:
                continue
            if sample and when is not None and last_kept is not None:
                if (when - last_kept).total_seconds() < sample - 0.5:
                    continue
            if when is not None:
                last_kept = when
            meta = frame_header.copy()
            if when is not None:
                meta["DATE-OBS"] = when.isoformat(timespec="milliseconds")
                meta["DATE_OBS"] = meta["DATE-OBS"]
            exptime = column("EXPTIMES", i)
            if exptime is not None and exptime > 0:
                meta["EXPTIME"] = exptime
            xcen, ycen = column("XCENIX", i), column("YCENIX", i)
            if xcen is not None and ycen is not None and (xcen, ycen) != (0.0, 0.0):
                meta["CRVAL1"], meta["CRVAL2"] = xcen, ycen
                meta["XCEN"], meta["YCEN"] = xcen, ycen
            pc = [column(k, i) for k in ("PC1_1IX", "PC1_2IX", "PC2_1IX", "PC2_2IX")]
            if all(v is not None for v in pc) and any(v != 0 for v in pc):
                meta["PC1_1"], meta["PC1_2"], meta["PC2_1"], meta["PC2_2"] = pc
            meta["FRAME"] = i
            data = np.array(frame, dtype=np.float32)
            data[data <= -199] = np.nan
            steps = [f"Exposure {i} of the IRIS level 2 cube {os.path.basename(path)}"]
            smap = Map(data, meta)
            smap = _per_second(smap, steps, exptime)
            smap = _north_up(smap, steps)
            smap = _standard_header(smap, steps)
            outputs.append(_save_map(smap, os.path.join(output_dir, f"{base}_frame{i:04d}.fits")))
    return outputs


def _prepare_secchi(paths, output_dir, options):
    """STEREO COR1, COR2 and EUVI calibrated by secchi_calibration.py: a
    COR polarizer triplet becomes one total-brightness image in mean solar
    brightness with the team's monthly minimum background in a BACKGROUND
    extension; EUVI becomes counts per second with the bias, filter and
    flat corrected; everything north up. When the calibration files
    cannot be fetched or the file is not one the port handles, the images
    are north up in counts per second (a triplet as 2/3 of the sum of its
    images), and their names and HISTORY say so."""
    from . import secchi_calibration

    paths = [paths] if isinstance(paths, str) else list(paths)
    try:
        return secchi_calibration.calibrate_files(paths, output_dir, warp=not options.get("no_warp"))
    except secchi_calibration.CalibrationError as e:
        print(f"  Warning: {', '.join(os.path.basename(p) for p in paths)} not calibrated ({e}); saving counts per second instead", flush=True)
        return _prepare_cor_group(paths, output_dir, options, note=f"Not calibrated to mean solar brightness: {e}")


def _prepare_cor_group(paths, output_dir, options, note=None):
    """The fallback for SECCHI files: a COR1/COR2 polarizer triplet (0, 120
    and 240 degrees) combined into total brightness, 2/3 of the sum of the
    three per-second images (Billings 1966), north up; a lone image is
    prepared on its own."""
    from sunpy.map import Map

    paths = sorted(paths)
    notes = [note] if note else []
    if len(paths) != 3:
        outputs = []
        for p in paths:
            steps = list(notes)
            smap = _read_map(p)
            smap = _per_second(smap, steps)
            smap = _north_up(smap, steps)
            smap = _standard_header(smap, steps)
            outputs.append(_save_map(smap, _out_name(p, output_dir, UNCALIBRATED)))
        return outputs
    maps = [_per_second(_read_map(p), []) for p in paths]
    reference = maps[1]
    if not all(m.data.shape == reference.data.shape for m in maps):
        return [out for p in paths for out in _prepare_cor_group([p], output_dir, options, note)]
    total = (2.0 / 3.0) * sum(np.asarray(m.data, dtype=np.float64) for m in maps)
    meta = dict(reference.meta)
    meta.pop("polar", None)
    steps = notes + [
        "Total brightness: 2/3 of the sum of the polarizer images at 0, 120 and 240 degrees ("
        + ", ".join(os.path.basename(p) for p in paths)
        + "), each divided by its exposure time"
    ]
    smap = Map(total.astype(np.float32), meta)
    smap = _north_up(smap, steps)
    smap = _standard_header(smap, steps)
    stem = re.sub(r"_[a-z]\dc[12][AB]$", "", _strip_fits(os.path.basename(paths[0])))
    detector = str(reference.meta.get("detector", "cor")).lower()
    craft = str(reference.meta.get("obsrvtry", "STEREO_A"))[-1].upper()
    return [_save_map(smap, os.path.join(output_dir, f"{stem}_{detector}{craft}_total_brightness{UNCALIBRATED}.fits"))]


def _cor_groups(paths):
    """COR images grouped into polarizer triplets taken within three minutes
    of each other at 0, 120 and 240 degrees; the rest as single files."""
    from .secchi_calibration import group_files

    return group_files(paths)


def _prepare_lasco(path, output_dir, options):
    """LASCO C2 and C3 calibrated to mean solar brightness (NRL level 1:
    bias, exposure, calibration factor, vignetting, C3 ramp and mask,
    distortion) and turned north up, with NRL's monthly minimum background
    in a BACKGROUND extension, by lasco_calibration.py. When the
    calibration files cannot be fetched, the image is prepared like the
    other SOHO data (north up, counts per second), and its name and HISTORY
    say so."""
    from . import lasco_calibration

    try:
        return [lasco_calibration.calibrate_file(path, output_dir, warp=not options.get("no_warp"))]
    except lasco_calibration.CalibrationError as e:
        print(f"  Warning: {os.path.basename(path)} not calibrated ({e}); saving counts per second instead", flush=True)
        steps = [f"Not calibrated to mean solar brightness: {e}"]
        smap = _read_map(path)
        smap = _per_second(smap, steps)
        smap = _north_up(smap, steps)
        smap = _standard_header(smap, steps)
        return [_save_map(smap, _out_name(path, output_dir, UNCALIBRATED))]


PREPARERS = {
    "aia": _prepare_aia,
    "hmi": lambda p, d, o: _prepare_generic(p, d, o, per_second=False),
    "eit": lambda p, d, o: _prepare_generic(p, d, o, per_second=True),
    "lasco": _prepare_lasco,
    "mdi": lambda p, d, o: _prepare_generic(p, d, o, per_second=False),
    "suvi": lambda p, d, o: _prepare_generic(p, d, o, per_second=False),
    "euvi": _prepare_secchi,
    "cor": _prepare_secchi,
    "iris_sji": _prepare_iris_sji,
}


def _prepare_one(kind, item, output_dir, options):
    """Prepare one downloaded file (or file group) of ``kind``; returns
    (the output paths or None, the lines to print). Runs in a worker
    process."""
    _quiet()
    name = ", ".join(os.path.basename(p) for p in (item if isinstance(item, list) else [item]))
    try:
        outputs = PREPARERS[kind](item, output_dir, options)
        if not outputs:
            return outputs, [f"{name} holds no image from the time asked for"]
        return outputs, [f"Processed {name} -> {', '.join(os.path.basename(o) for o in outputs)}"]
    except Exception as e:
        return None, [f"Warning: could not process {name}: {e}"]


def prepare_files(kind, items, output_dir, options=None, keep_originals=False, workers=None):
    """Prepare the downloaded ``items`` (paths, or lists of paths for file
    groups) of ``kind`` for SolarViewer, several at a time in worker
    processes. Returns the output paths; an item that fails stays as it was
    downloaded and its path is returned instead. The originals are deleted
    unless ``keep_originals``: True, or the names of those to keep."""
    options = dict(options or {})
    items = list(items)
    if not items:
        return []
    originals = [item if isinstance(item, list) else [item] for item in items]

    def makes_way(path):  # (once it has been prepared)
        return keep_originals is not True and os.path.basename(path) not in (keep_originals or ())

    wanted = options.pop("workers", None) or 4
    if workers is None:
        workers = max(1, min(len(items), wanted, (os.cpu_count() or 2) // 2))
    results = [None] * len(items)
    many = f" ({workers} at a time)" if workers > 1 else ""
    print(f"Processing {_count_of(len(items))} for SolarViewer{many}...", flush=True)
    done = 0

    def finish(i, result):
        nonlocal done
        done += 1
        outputs, lines = result
        for line in lines:
            print(f"  [{done}/{len(items)}] {line}", flush=True)
        results[i] = outputs

    if workers > 1 and len(items) > 1:
        try:
            import multiprocessing
            from concurrent.futures import ProcessPoolExecutor

            context = multiprocessing.get_context("spawn")
            with ProcessPoolExecutor(max_workers=workers, mp_context=context) as pool:
                futures = {pool.submit(_prepare_one, kind, item, output_dir, options): i for i, item in enumerate(items)}
                for future in futures:
                    finish(futures[future], future.result())
        except Exception as e:
            print(f"  Worker processes failed ({e}); processing one by one.", flush=True)
            results, done = [None] * len(items), 0
            for i, item in enumerate(items):
                finish(i, _prepare_one(kind, item, output_dir, options))
    else:
        for i, item in enumerate(items):
            finish(i, _prepare_one(kind, item, output_dir, options))

    final, used = [], []
    for paths, outputs in zip(originals, results):
        final.extend(paths if outputs is None else outputs)
        for path in filter(makes_way, paths):
            if outputs is None or path in outputs:
                left_files.stays(path)  # (it is what the download gives)
            else:
                used.append(path)
    left_files.make_way(used)
    print(f"Successfully processed {sum(o is not None for o in results)} of {_count_of(len(items))}.", flush=True)
    return final


@contextmanager
def _originals_to_keep(keep_originals, output_dir):
    """Around the transfer of the files: what prepare_files is to keep of them.
    That is everything, or with ``keep_originals`` off what was in the folder
    before, which the user chose to keep then. (What a download that was stopped
    has left is no such file.)"""
    from .transfers import Downloader

    if keep_originals:
        yield True
        return
    there = os.listdir(output_dir) if os.path.isdir(output_dir) else ()
    Downloader.to_stay = frozenset(name for name in there if not left_files.is_left(os.path.join(output_dir, name)))
    try:
        yield Downloader.to_stay
    finally:
        Downloader.to_stay = True


def _was_there(path):
    """Whether the file ``path``, which a download has used, was in the folder
    before and is to stay (``_originals_to_keep``)."""
    from .transfers import Downloader

    return Downloader.to_stay is not True and os.path.basename(path) in Downloader.to_stay


def _unpack_archives(paths, output_dir):
    """FITS files inside any tar archives among ``paths`` (MDI arrives that
    way) moved next to the others; the archives are removed, but for one that
    was there before."""
    from .transfers import Downloader

    out = []
    for p in paths:
        if not re.search(r"\.(tar|tar\.gz|tgz)$", p, re.I):
            out.append(p)
            continue
        try:
            with tarfile.open(p, "r:*") as tar:
                for member in tar.getmembers():
                    if not member.isfile() or not re.search(r"\.(fits|fts|fit)(\.gz)?$", member.name, re.I):
                        continue
                    target = os.path.join(output_dir, os.path.basename(member.name))
                    with whole_file(target) as unfinished, tar.extractfile(member) as src, open(unfinished, "wb") as dst:
                        shutil.copyfileobj(src, dst)
                    Downloader.brought(target)
                    out.append(target)
            if not _was_there(p):
                os.remove(p)
        except Exception as e:
            print(f"Warning: could not unpack {os.path.basename(p)}: {e}")
            out.append(p)
    return out


def _fits_extension(paths):
    """Downloaded files renamed to end in .fits when they are FITS files
    without an extension (SDAC's EIT level 0 files). One that is to stay, for
    it was in the folder before, is copied: it keeps its name, and what is
    prepared makes way."""
    from .transfers import Downloader

    out = []
    for p in paths:
        if re.search(r"\.(fits|fts|fit|fz|gz|tar|tgz)$", p, re.I):
            out.append(p)
            continue
        try:
            with fits.open(p):
                pass
            if _was_there(p):
                with whole_file(p + ".fits") as unfinished:
                    shutil.copyfile(p, unfinished)
            else:
                os.rename(p, p + ".fits")
            Downloader.brought(p + ".fits")
            out.append(p + ".fits")
        except Exception:
            out.append(p)
    return out


def _print_search(label, start_time, end_time, sample):
    cadence = f", one image every {int(sample)} s" if sample else ""
    print(f"Searching for {label} data from {start_time} to {end_time}{cadence}", flush=True)


def _no_data(label, start_time, end_time):
    print("\n" + "=" * 60 + "\nNO DATA FOUND\n" + "=" * 60)
    print(f"  {label}: the archive has no images from {start_time} to {end_time}")
    if _parse_time(end_time) > datetime.utcnow():
        print("  The end time is in the future (times are UTC)")


def _ask(client, *query):
    """What sunpy's ``client`` finds, as Fido gives it, and why some of it may
    be missing. (Fido itself drops an empty answer of the VSO, and with it the
    error that made it empty.)"""
    from sunpy.net.fido_factory import UnifiedResponse

    with warnings.catch_warnings(record=True) as said:
        warnings.simplefilter("always")
        table = client().search(*query)
    reasons = [plain_reason(error) for error in getattr(table, "errors", None) or []]
    for warning in said:
        # An archive behind the VSO that fails is told in a warning alone, as
        # "VSO-C500 :soap:Server : why" (D4..: one that does not have such data)
        text = str(warning.message)
        if warning.category.__name__ == "SunpyUserWarning" and not text.startswith("VSO-D4"):
            why = re.sub(r"^VSO-\w+[\s:]*(soap:[\w.]+[\s:]*)?", "", text)
            reasons.append(f"an archive it asks failed ({why})")
    return UnifiedResponse(table), list(dict.fromkeys(reasons))


def _search(label, *query, archive="The VSO", client=None):
    """What ``archive`` has of ``label``, as Fido gives it. Raises
    ArchiveError when nothing was found because it could not be asked (which
    is not the same as there being no data)."""
    from sunpy.net.vso import VSOClient

    try:
        result, reasons = _ask(client or VSOClient, *query)
    except Exception as e:
        raise ArchiveError(f"{archive} could not be searched for {label}: {plain_reason(e)}") from e
    reasons = "; ".join(reasons[:3])
    if reasons and not result.file_num:
        raise ArchiveError(f"{archive} could not be searched for {label}: {reasons}")
    if reasons:
        print(f"  Warning: {archive} could only be searched in part for {label}: {reasons}", flush=True)
    return result


def _search_by_hour(attrs, start_dt, end_dt, label):
    """Search for ``attrs`` over each hour of the range: the results that
    found something. Raises ArchiveError when none did and an hour could not
    be searched. The VSO's MDI provider (SHA) answers a search longer than
    about an hour with an arbitrary slice of it (00:00 to 06:00 lists one
    magnetogram, 00:00 to 01:00 alone lists 45)."""
    from sunpy.net import attrs as a

    hours, begin = [], start_dt
    while begin < end_dt:
        hours.append((begin, min(begin + timedelta(hours=1), end_dt)))
        begin += timedelta(hours=1)
    results, failures = [], []
    for i, (begin, stop) in enumerate(hours):
        if len(hours) > 1:
            print(f"  Searching hour {i + 1} of {len(hours)}", flush=True)
        if i < len(hours) - 1:
            stop -= timedelta(seconds=1)  # the next hour lists its first image
        try:
            result = _search(label, a.Time(begin, stop), *attrs)
        except ArchiveError as e:
            failures.append(e)
            continue
        if result.file_num:
            results.append(result)
    if failures and not results:  # (the images may be in the hours that failed)
        raise failures[0]
    if failures:
        print(f"  Warning: {len(failures)} of {len(hours)} hours were not searched. {failures[0]}", flush=True)
    return results


def _found(result):
    """Print and return how many files a Fido result (or one of its tables, or a count) lists."""
    total = result if isinstance(result, int) else result.file_num if hasattr(result, "file_num") else len(result)
    if total:
        print(f"Found {_count_of(total)}.", flush=True)
    return total


def _thin_times(times, sample, hold=0):
    """Indices of ``times`` (datetimes in any order) keeping one image (or
    one sequence of up to ``hold`` seconds) in each ``sample`` second slot
    counted from the first image, in time order. Slots, rather than the
    time since the last image kept, keep the count at one per interval when
    the cadence is not a multiple of the instrument's (15 min of 4 min
    composites: 00:00, 00:16, 00:32, 00:48, 01:00, ...). A result can list
    its rows out of time order, one provider or satellite after another,
    so they are sorted first."""
    keep, first, last_slot, sequence = [], None, None, None
    for i in sorted(range(len(times)), key=times.__getitem__):
        when = times[i]
        first = first or when
        slot = int((when - first).total_seconds() // float(sample))
        if sequence is not None and (when - sequence).total_seconds() <= hold:
            keep.append(i)  # the rest of the sequence kept
            last_slot = slot
        elif slot != last_slot:
            keep.append(i)
            last_slot, sequence = slot, when
    return keep


def _table(result):
    """The table of a Fido result of one provider (a table stays itself)."""
    if hasattr(result, "file_num"):
        return result[0] if len(result) else []
    return result


def _row_times(table):
    return [row["Start Time"].to_datetime() for row in _table(table)]


def _thin_rows(table, sample, hold=0):
    """Row indices of a Fido result ``table`` keeping one image (or one
    sequence of up to ``hold`` seconds) every ``sample`` seconds."""
    return _thin_times(_row_times(table), sample, hold)


def _listed(found, hold=0):
    """What a dry run returns: the ISO times of the images a search found
    (a Fido result, a table or datetimes), one per sequence of up to
    ``hold`` seconds, in time order."""
    found = _table(found)
    if len(found) and not isinstance(found[0], datetime):
        found = _row_times(found)
    times, last = [], None
    for when in sorted(found):
        if last is None or (when - last).total_seconds() > hold:
            times.append(when.strftime("%Y-%m-%dT%H:%M:%S"))
            last = when
    return times


def _jsoc_window(record, start_time, end_time):
    """``record`` resolved to the window (_jsoc_resolve), saying so when
    the window holds nothing."""
    resolved = _jsoc_resolve(record, _parse_time(start_time), _parse_time(end_time))
    if resolved == "":
        _no_data(record.split("[")[0], start_time, end_time)
    return resolved


def _jsoc_times(record):
    """The record times a JSOC record set holds images for (a dry run of an
    export; no email needed). A record without DATE-OBS is an empty slot
    (no image taken) and is left out."""
    keys = _jsoc_query(record, "T_REC,DATE__OBS")
    taken = ~keys["DATE__OBS"].astype(str).str.strip().isin(["", "nan", "None", "MISSING"])
    times = [when for t in keys["T_REC"][taken] if (when := _trec_utc(t)) is not None]
    return _listed(times)


# ------------------------------------------------------------------ SDO / AIA
def _aia_tables(start_dt, end_dt, apply_degradation):
    """The JSOC pointing table and degradation correction table for the time
    range, fetched once for all the files (None where unavailable)."""
    pointing_table = correction_table = None
    print("Fetching the AIA pointing and degradation tables...", flush=True)
    for source in ("jsoc", "lmsal"):
        try:
            pointing_table = get_pointing_table(
                source, time_range=(start_dt - timedelta(hours=12), end_dt + timedelta(hours=12))
            )
            break
        except Exception:
            continue
    if pointing_table is None:
        print("  - Warning: the pointing table could not be fetched; the header pointing is kept")
    if apply_degradation:
        for source in ("JSOC", "SSW"):
            try:
                correction_table = get_correction_table(source)
                break
            except Exception:
                continue
        if correction_table is None:
            print("  - Warning: the degradation table could not be fetched; aiapy will try itself per file")
    return pointing_table, correction_table


def _finish_aia(files, output_dir, start_dt, end_dt, skip_calibration, apply_psf, apply_degradation, apply_exposure_norm, keep_originals):
    files = [str(p) for p in files]
    if skip_calibration or not files:
        if files:
            print(f"Successfully downloaded {_count_of(len(files), 'AIA level 1 file')}.", flush=True)
        return files
    if not HAS_AIAPY:
        print("  Calibration: DISABLED (aiapy not installed; pip install aiapy)")
        return files
    print("  Calibration: ENABLED (aiapy level 1.5)", flush=True)
    pointing_table, correction_table = _aia_tables(start_dt, end_dt, apply_degradation)
    options = dict(
        pointing_table=pointing_table,
        correction_table=correction_table,
        apply_psf=apply_psf,
        apply_degradation=apply_degradation,
        apply_exposure_norm=apply_exposure_norm,
        workers=1 if apply_psf else 2,  # a 4k image needs about 1 GB while it is registered
    )
    return prepare_files("aia", files, output_dir, options, keep_originals)


def download_aia_with_fido(
    wavelength,
    start_time,
    end_time,
    output_dir,
    skip_calibration=False,
    apply_psf=False,
    apply_degradation=True,
    apply_exposure_norm=True,
    sample=None,
    keep_originals=False,
    dry_run=False,
):
    """Download AIA ``wavelength`` images through the VSO (no email needed)
    and prepare them to level 1.5. ``sample`` is the cadence in seconds
    (every image when None). Returns the output paths, none when the
    archive has no such images; with ``dry_run`` only searches and returns
    the image times. Raises ArchiveError when the archive cannot be
    searched or sends nothing. Every download function here does so."""
    from sunpy.net import attrs as a

    _quiet()
    prefer_ipv4()
    start_dt, end_dt = _parse_time(start_time), _parse_time(end_time)
    label = f"AIA {wavelength} Å"
    _print_search(label, start_time, end_time, sample)
    result = _search(
        label,
        a.Time(start_dt, end_dt),
        a.Instrument("AIA"),
        a.Wavelength(int(wavelength) * u.angstrom),
        *_sample_attrs(sample),
    )
    if not _found(result):
        _no_data(label, start_time, end_time)
        return []
    if dry_run:
        return _listed(result)
    with _originals_to_keep(keep_originals or skip_calibration or not HAS_AIAPY, output_dir) as keep_originals:
        downloaded = _fetch_sdo(result, output_dir)
    return _finish_aia(downloaded, output_dir, start_dt, end_dt, skip_calibration, apply_psf, apply_degradation, apply_exposure_norm, keep_originals)


def _fetch_sdo(result, output_dir):
    """robust_fido_fetch for AIA and HMI, whose files JSOC exports too."""
    try:
        return robust_fido_fetch(result, output_dir)
    except ArchiveError as e:
        raise ArchiveError(f"{e}. A JSOC export (with an email address registered there) is the other way to them") from e


def _jsoc_export(record, email, output_dir, segment=None):
    """Export ``record`` from JSOC as FITS files with full headers and
    download them in parallel. Returns the paths; raises ArchiveError when
    JSOC does not do the export."""
    import drms

    prefer_ipv4()
    if not email:
        raise ValueError(f"A JSOC export needs an email address registered there ({JSOC_REGISTER})")
    try:
        client = drms.Client(email=email)  # (asks JSOC whether it knows the address)
    except Exception as e:
        if type(e) is ValueError:  # (drms's, for one it does not know: an answer that cannot be read is a kind of it)
            # (not which one: the log beside the images names nobody)
            raise ArchiveError(f"JSOC does not know this email address: register it at {JSOC_REGISTER}") from None
        raise ArchiveError(f"JSOC could not be asked for the export: {plain_reason(e)}") from e
    print(f"Requesting a JSOC export of {record}", flush=True)
    try:
        response = client.export(record, method="url", protocol="fits")
        print("Waiting for the JSOC export to be ready...", flush=True)
        response.wait()
        table = response.urls
    except Exception as e:
        raise ArchiveError(f"JSOC did not do the export: {plain_reason(e)}") from e
    if table is None or len(table) == 0:
        raise ArchiveError("JSOC's export holds no files")
    if segment:
        table = table[table["filename"].str.contains(segment)]
    urls, names = list(table["url"]), list(table["filename"])
    print(f"Found {_count_of(len(urls))}. Downloading...", flush=True)
    return _fetch_urls(urls, output_dir, names)


def download_aia(
    wavelength,
    cadence=None,
    start_time=None,
    end_time=None,
    output_dir=None,
    email=None,
    interval_seconds=None,
    skip_calibration=False,
    sample=None,
    apply_psf=False,
    apply_degradation=True,
    apply_exposure_norm=True,
    keep_originals=False,
    dry_run=False,
):
    """Download AIA ``wavelength`` images with a JSOC export (``email`` must
    be registered at JSOC) and prepare them to level 1.5. ``cadence`` is
    the series ('12s', '24s', '1h'), found from the wavelength when None;
    ``sample`` the cadence in seconds. Returns the output paths."""
    _quiet()
    cadence = cadence or aia_cadence(wavelength)
    if sample is None and interval_seconds:
        sample = interval_seconds
    record = _jsoc_window(aiaexport(wavelength, cadence, start_time, end_time, sample), start_time, end_time)
    if not record:
        return []
    if dry_run:
        return _jsoc_times(record)
    with _originals_to_keep(keep_originals or skip_calibration or not HAS_AIAPY, output_dir) as keep_originals:
        files = _jsoc_export(record, email, output_dir, segment="image")
    start_dt, end_dt = _parse_time(start_time), _parse_time(end_time)
    return _finish_aia(files, output_dir, start_dt, end_dt, skip_calibration, apply_psf, apply_degradation, apply_exposure_norm, keep_originals)


# ------------------------------------------------------------------ SDO / HMI
def _finish_hmi(files, output_dir, skip_calibration, keep_originals):
    files = [str(p) for p in files]
    if skip_calibration or not files:
        if files:
            print(f"Successfully downloaded {_count_of(len(files), 'HMI file')}.", flush=True)
        return files
    print("  Processing: north up, Sun centred, native 0.504 arcsec/pixel", flush=True)
    return prepare_files("hmi", files, output_dir, {"workers": 2}, keep_originals)


def download_hmi_with_fido(series, start_time, end_time, output_dir, skip_calibration=False, sample=None, keep_originals=False, dry_run=False):
    """Download an HMI 45 s ``series`` ('M_45s', 'Ic_45s', 'V_45s') through
    the VSO and turn the images north up. The 720 s series are not at the
    VSO; use download_hmi (JSOC) for them."""
    from sunpy.net import attrs as a

    _quiet()
    prefer_ipv4()
    series = str(series)
    if "720" in series:
        raise ValueError(f"The VSO serves only the 45 s HMI series; {series} needs a JSOC export (an email)")
    physobs = HMI_PHYSOBS.get(series.split("_")[0], "LOS_magnetic_field")
    start_dt, end_dt = _parse_time(start_time), _parse_time(end_time)
    label = f"HMI {series}"
    _print_search(label, start_time, end_time, sample)
    result = _search(label, a.Time(start_dt, end_dt), a.Instrument("HMI"), a.Physobs(physobs), *_sample_attrs(sample))
    if not _found(result):
        _no_data(label, start_time, end_time)
        return []
    if dry_run:
        return _listed(result)
    with _originals_to_keep(keep_originals or skip_calibration, output_dir) as keep_originals:
        downloaded = _fetch_sdo(result, output_dir)
    return _finish_hmi(downloaded, output_dir, skip_calibration, keep_originals)


def download_hmi(series, start_time, end_time, output_dir, email=None, interval_seconds=None, skip_calibration=False, sample=None, keep_originals=False, dry_run=False):
    """Download an HMI ``series`` (a key of HMI_SERIES) with a JSOC export and
    turn the images north up."""
    _quiet()
    if sample is None and interval_seconds:
        sample = interval_seconds
    record = _jsoc_window(hmiexport(series, start_time, end_time, sample), start_time, end_time)
    if not record:
        return []
    if dry_run:
        return _jsoc_times(record)
    with _originals_to_keep(keep_originals or skip_calibration, output_dir) as keep_originals:
        files = _jsoc_export(record, email, output_dir)
    return _finish_hmi(files, output_dir, skip_calibration, keep_originals)


def download_mdi(series, start_time, end_time, output_dir, email=None, skip_calibration=False, sample=None, keep_originals=False, dry_run=False):
    """Download an MDI ``series`` (a key of MDI_SERIES: 'M_96m' or 'Ic_6h')
    with a JSOC export (``email`` registered at JSOC) and turn the images
    north up with the Sun centred."""
    _quiet()
    if series not in MDI_SERIES:
        raise ValueError(f"Invalid MDI series '{series}'. Use one of: {', '.join(MDI_SERIES)}")
    record = _jsoc_record(MDI_SERIES[series], _parse_time(start_time), _parse_time(end_time), sample)
    record = _jsoc_window(record, start_time, end_time)
    if not record:
        return []
    if dry_run:
        return _jsoc_times(record)
    with _originals_to_keep(keep_originals or skip_calibration, output_dir) as keep_originals:
        files = [str(p) for p in _jsoc_export(record, email, output_dir)]
    if skip_calibration or not files:
        if files:
            print(f"Successfully downloaded {_count_of(len(files), 'MDI file')}.", flush=True)
        return files
    print("  Processing: north up, Sun centred", flush=True)
    return prepare_files("mdi", files, output_dir, {}, keep_originals)


def update_hmi_pointing(hmi_map):
    """An HMI map turned north up with the Sun centred (the old name)."""
    return _north_up(hmi_map, [])


# ----------------------------------------------------------------------- IRIS
def _row_wavelength(row):
    """The wavelength (Å) a VSO result row names, as an int, or None."""
    try:
        value = row["Wavelength"]
        value = value[0] if getattr(value, "shape", ()) else value
        return int(round(float(getattr(value, "value", value))))
    except Exception:
        return None


def download_iris(start_time, end_time, output_dir, obs_type="SJI", wavelength=None, skip_calibration=False, sample=None, keep_originals=False, dry_run=False):
    """Download IRIS level 2 slit-jaw cubes (``wavelength`` 1330, 1400, 2796
    or 2832 Å, any when None) and split them into one north-up image per
    exposure in the time range. Rasters are spectra, which SolarViewer does
    not show, so only slit-jaw images are offered. ``sample`` thins the
    exposures to one per that many seconds."""
    from sunpy.net import attrs as a

    _quiet()
    prefer_ipv4()
    if str(obs_type).lower() != "sji":
        raise ValueError("Only IRIS slit-jaw images (SJI) are supported: rasters are spectra, not images")
    start_dt, end_dt = _parse_time(start_time), _parse_time(end_time)
    label = "IRIS SJI" + (f" {wavelength} Å" if wavelength else "")
    _print_search(label, start_time, end_time, sample)
    query = [a.Time(start_dt, end_dt), a.Instrument("IRIS"), a.Physobs("intensity")]
    if wavelength:
        query.append(a.Wavelength(int(wavelength) * u.angstrom))
    result = _search(label, *query)
    # Each row is a whole observation's cube; drop the raster archives
    table = result[0] if len(result) else []
    rows = [i for i, row in enumerate(table) if not str(row["fileid"]).lower().startswith("raster")]
    if wavelength:
        rows = [i for i in rows if _row_wavelength(table[i]) == int(wavelength)]
    if not rows:
        _no_data(label, start_time, end_time)
        return []
    if dry_run:  # one time per observation (a cube of exposures)
        return _listed(table[rows])
    print(f"Found {_count_of(len(rows))}. Downloading...", flush=True)
    with _originals_to_keep(keep_originals or skip_calibration, output_dir) as keep_originals:
        downloaded = robust_fido_fetch(result[0, rows], output_dir)
    files = [str(p) for p in downloaded]
    if skip_calibration or not files:
        if files:
            print(f"Successfully downloaded {_count_of(len(files), 'IRIS file')}.", flush=True)
        return files
    print("  Processing: one file per exposure, counts per second, north up", flush=True)
    return prepare_files("iris_sji", files, output_dir, {"sample": sample, "window": (start_dt, end_dt), "workers": 2}, keep_originals)


# ----------------------------------------------------------------------- SOHO
def download_soho(instrument, start_time, end_time, output_dir, wavelength=None, detector=None, skip_calibration=False, sample=None, physobs=None, keep_originals=False, dry_run=False):
    """Download SOHO data through the VSO and prepare it: EIT (``wavelength``
    171, 195, 284 or 304; the level 1 product when SDAC has it; counts per
    second otherwise), LASCO (``detector`` C2 or C3; calibrated to mean
    solar brightness) or MDI (``physobs`` 'magnetogram' or 'continuum').
    Everything is turned north up."""
    from sunpy.net import attrs as a

    _quiet()
    prefer_ipv4()
    instrument = str(instrument).upper()
    if instrument not in ("EIT", "LASCO", "MDI"):
        raise ValueError(f"Invalid SOHO instrument '{instrument}'. Use 'EIT', 'LASCO', or 'MDI'.")
    start_dt, end_dt = _parse_time(start_time), _parse_time(end_time)
    query = [a.Time(start_dt, end_dt), a.Instrument(instrument), *_sample_attrs(sample)]
    label = f"SOHO/{instrument}"
    if instrument == "EIT":
        query.append(a.Provider("SDAC"))
        if wavelength:
            query.append(a.Wavelength(int(wavelength) * u.angstrom))
            label += f" {wavelength} Å"
    elif instrument == "LASCO":
        if detector:
            query.append(a.Detector(str(detector).upper()))
            label += f" {str(detector).upper()}"
    elif instrument == "MDI" and physobs:
        continuum = any(s in str(physobs).lower() for s in ("cont", "int"))
        query.append(a.Physobs("intensity" if continuum else "LOS_magnetic_field"))
        label += " continuum" if continuum else " magnetogram"
    _print_search(label, start_time, end_time, sample)
    if instrument == "MDI":
        # the cadence is applied here, across the hours, not by the VSO
        attrs = [attr for attr in query[1:] if not isinstance(attr, a.Sample)]
        results = _search_by_hour(attrs, start_dt, end_dt, label)
        if sample and results:
            rows = [(k, i, when) for k, result in enumerate(results) for i, when in enumerate(_row_times(result))]
            chosen = {}
            for j in _thin_times([row[2] for row in rows], sample):
                chosen.setdefault(rows[j][0], []).append(rows[j][1])
            results = [_table(results[k])[sorted(rows_kept)] for k, rows_kept in sorted(chosen.items())]
    else:
        if instrument == "EIT":
            # SDAC lists each image twice (level 0 and 1) and the VSO's
            # cadence samples both: the cadence is applied here instead
            query = [attr for attr in query if not isinstance(attr, a.Sample)]
        result = _search(label, *query)
        if instrument == "EIT" and len(result):
            # SDAC lists level 0 (lz) and level 1 (l1) of each image: take
            # the calibrated level 1 where it exists
            table = result[0]
            l1 = [i for i, row in enumerate(table) if "/l1/" in str(row["fileid"])]
            if l1:
                print(f"  Taking the {len(l1)} EIT level 1 files (calibrated) of {len(table)} listed", flush=True)
                result = result[0, l1]
            elif len(table):
                print("  Warning: SDAC has only level 0 of these EIT images: counts, without dark, flat-field and degradation correction", flush=True)
            if sample:
                result = _table(result)[_thin_rows(result, sample)]
        results = [result]
    if not _found(sum(len(_table(result)) for result in results)):
        _no_data(label, start_time, end_time)
        return []
    if dry_run:
        return _listed([when for result in results for when in _row_times(result)])
    with _originals_to_keep(keep_originals or skip_calibration, output_dir) as keep_originals:
        downloaded = robust_fido_fetch(results, output_dir)
        files = _unpack_archives(_fits_extension([str(p) for p in downloaded]), output_dir)
    if skip_calibration or not files:
        if files:
            print(f"Successfully downloaded {_count_of(len(files), f'SOHO/{instrument} file')}.", flush=True)
        return files
    kind = instrument.lower()
    if kind == "lasco":
        print("  Processing: calibrated to mean solar brightness (NRL level 1), distortion removed, north up, F corona background in a second HDU", flush=True)
    else:
        per_second = ", counts per second" if kind == "eit" else ""
        print(f"  Processing: north up, Sun centred{per_second}", flush=True)
    return prepare_files(kind, files, output_dir, {}, keep_originals)


# ------------------------------------------------------------------ GOES SUVI
# NOAA's SUVI archive. sunpy's client knows neither GOES-19 nor the level 2
# files named dn_ (not dr_) since 2025, so its directory pages are read here
SUVI_ARCHIVE = "https://data.ngdc.noaa.gov/platforms/solar-space-observing-satellites/goes"
SUVI_SATELLITES = (19, 16, 18, 17)  # the order that settles a tie: GOES-East first
SUVI_WAVELENGTHS = ("94", "131", "171", "195", "284", "304")
_SUVI_FILES = {
    "2": (re.compile(r'href="(d[a-z]_suvi-l2-ci\d{3}_g(\d{2})_s(\d{8}T\d{6})Z_e[^"]*\.fits)"'), "%Y%m%dT%H%M%S"),
    "1b": (re.compile(r'href="(OR_SUVI-L1b-(?:Fe|He)\d{3}_G(\d{2})_s(\d{13})\d_e[^"]*\.fits(?:\.gz)?)"'), "%Y%j%H%M%S"),
}


def _suvi_folder(satellite, level, wavelength, day):
    if level == "2":
        path = f"l2/data/suvi-l2-ci{int(wavelength):03d}"
    else:
        path = f"l1b/suvi-l1b-{'he' if str(wavelength) == '304' else 'fe'}{int(wavelength):03d}"
    return f"{SUVI_ARCHIVE}/goes{satellite}/{path}/{day:%Y/%m/%d}/"


def _folder_page(url):
    """The page of a web folder, "" where there is none, and the error that
    left it unknown what the folder holds (else None)."""
    from urllib.request import urlopen

    try:
        with urlopen(url, timeout=60) as response:
            page = response.read().decode("utf-8", "replace")
        return page, None if folder_links(page) is not None else OSError(NO_FOLDER_PAGE)
    except HTTPError as e:  # 404: no such folder
        return "", None if e.code == 404 else e
    except Exception as e:
        return "", e


def _suvi_files(start_dt, end_dt, wavelength=None, level="2"):
    """The SUVI files NOAA holds in the time range as (time, wavelength,
    satellite, url), in time order, all from one satellite (the one with
    the most files, GOES-East on a tie) so that no image comes twice.
    Raises ArchiveError when there is none and a page could not be read."""
    from concurrent.futures import ThreadPoolExecutor

    prefer_ipv4()
    level = "2" if str(level) == "2" else "1b"
    pattern, stamp = _SUVI_FILES[level]
    waves = [str(int(wavelength))] if wavelength else list(SUVI_WAVELENGTHS)
    days, day = [], start_dt.replace(hour=0, minute=0, second=0, microsecond=0)
    while day <= end_dt:
        days.append(day)
        day += timedelta(days=1)

    def read(job):  # (no page: that satellite has no such day)
        url = _suvi_folder(job[0], level, job[1], job[2])
        return job, url, *_folder_page(url)

    jobs = [(sat, wave, day) for sat in SUVI_SATELLITES for wave in waves for day in days]
    with ThreadPoolExecutor(8) as pool:
        pages = list(pool.map(read, jobs))
    by_satellite = {}
    for (sat, wave, _), url, page, _ in pages:
        for match in pattern.finditer(page):
            when = datetime.strptime(match.group(3), stamp)
            if start_dt <= when <= end_dt:
                by_satellite.setdefault(sat, []).append((when, wave, sat, url + match.group(1)))
    errors = [error for *_, error in pages if error is not None]
    if errors and not by_satellite:  # (the images may be behind the page that failed)
        raise ArchiveError(f"NOAA's SUVI archive could not be read: {plain_reason(errors[0])}") from errors[0]
    if errors:
        print(f"  Warning: {len(errors)} of {len(pages)} pages of the archive could not be read ({plain_reason(errors[0])})", flush=True)
    if not by_satellite:
        return []
    best = max(by_satellite, key=lambda sat: (len(by_satellite[sat]), -SUVI_SATELLITES.index(sat)))
    return sorted(by_satellite[best])


def download_goes_suvi(start_time, end_time, output_dir, wavelength=None, level="2", skip_calibration=False, sample=None, keep_originals=False, dry_run=False):
    """Download GOES SUVI images from NOAA (``wavelength`` 94, 131, 171, 195,
    284 or 304 Å, all six when None; ``level`` '2' composites or '1b'
    single exposures) from one satellite, and prepare them: level 2 goes
    into the primary HDU as it is, level 1b is turned north up."""
    _quiet()
    start_dt, end_dt = _parse_time(start_time), _parse_time(end_time)
    label = f"GOES SUVI level {level}" + (f" {wavelength} Å" if wavelength else "")
    _print_search(label, start_time, end_time, sample)
    found = _suvi_files(start_dt, end_dt, wavelength, level)
    if sample and found:  # one image per interval in each channel
        keep = []
        for wave in sorted({row[1] for row in found}):
            rows = [row for row in found if row[1] == wave]
            keep += [rows[i] for i in _thin_times([row[0] for row in rows], sample)]
        found = sorted(keep)
    if not found:
        _no_data(label, start_time, end_time)
        return []
    if dry_run:
        return _listed([row[0] for row in found])
    print(f"Found {_count_of(len(found))} from GOES-{found[0][2]}. Downloading...", flush=True)
    with _originals_to_keep(keep_originals or skip_calibration, output_dir) as keep_originals:
        files = _fetch_urls([row[3] for row in found], output_dir)
    if skip_calibration or not files:
        if files:
            print(f"Successfully downloaded {_count_of(len(files), 'GOES SUVI file')}.", flush=True)
        return files
    print("  Processing: image into the primary HDU" + (", north up" if str(level) != "2" else ""), flush=True)
    return prepare_files("suvi", files, output_dir, {}, keep_originals)


# --------------------------------------------------------------------- STEREO
def download_stereo(start_time, end_time, output_dir, spacecraft="A", instrument="EUVI", wavelength=None, skip_calibration=False, sample=None, keep_originals=False, dry_run=False):
    """Download STEREO SECCHI data through the VSO: EUVI (``wavelength`` 171,
    195, 284 or 304 Å) with its bias, filter and flat corrected, DN/s,
    north up; or COR1/COR2 whose polarizer triplets become total-brightness
    images in mean solar brightness, north up, with the team's monthly
    minimum background in a second HDU (secchi_calibration.py).
    STEREO-B ended in 2014."""
    from sunpy.net import attrs as a

    _quiet()
    prefer_ipv4()
    start_dt, end_dt = _parse_time(start_time), _parse_time(end_time)
    spacecraft, instrument = str(spacecraft).upper(), str(instrument).upper()
    source = f"STEREO_{spacecraft}"
    label = f"{source}/{instrument}" + (f" {wavelength} Å" if instrument == "EUVI" and wavelength else "")
    _print_search(label, start_time, end_time, sample)
    query = [a.Time(start_dt, end_dt), a.Source(source), a.Instrument("SECCHI"), a.Detector(instrument)]
    if instrument == "EUVI":
        if wavelength:
            query.append(a.Wavelength(int(wavelength) * u.angstrom))
        query += _sample_attrs(sample)
    result = _search(label, *query)
    if instrument != "EUVI" and sample and len(result):
        # keep whole polarizer sequences (three images within three minutes)
        result = result[0, _thin_rows(result[0], sample, hold=180)]
    if not _found(result):
        _no_data(label, start_time, end_time)
        return []
    if dry_run:  # one time per COR sequence
        return _listed(result, hold=0 if instrument == "EUVI" else 180)
    with _originals_to_keep(keep_originals or skip_calibration, output_dir) as keep_originals:
        downloaded = robust_fido_fetch(result, output_dir)
    files = [str(p) for p in downloaded]
    if skip_calibration or not files:
        if files:
            print(f"Successfully downloaded {_count_of(len(files), f'{source}/{instrument} file')}.", flush=True)
        return files
    if instrument == "EUVI":
        print("  Processing: on-board processing undone, bias, filter and flat corrected, counts per second, north up", flush=True)
        return prepare_files("euvi", files, output_dir, {}, keep_originals)
    print("  Processing: polarizer triplets calibrated to mean solar brightness (SECCHI level 1), north up, monthly background in a second HDU", flush=True)
    return prepare_files("cor", _cor_groups(files), output_dir, {}, keep_originals)


# ----------------------------------------------------------------------- GONG
GONG_ARCHIVE = "https://gong2.nso.edu/oQR/zqs/"


def download_gong(start_time, end_time, output_dir, sample=None, skip_calibration=True, keep_originals=False, dry_run=False):
    """Download GONG synoptic magnetograms (Carrington maps of the
    line-of-sight field, Gauss, one about every hour) from NSO through
    sunpy's GONG client. The files are kept as the archive sends them:
    they are already in physical units and a synoptic map has no north to
    turn up (``skip_calibration`` and ``keep_originals`` are accepted for
    the interfaces and change nothing). NSO's server is not always
    reachable."""
    from sunpy.net import attrs as a
    from sunpy.net.dataretriever import GONGClient

    _quiet()
    prefer_ipv4()
    start_dt, end_dt = _parse_time(start_time), _parse_time(end_time)
    label = "GONG synoptic magnetograms"
    _print_search(label, start_time, end_time, sample)
    # sunpy's GONG client takes no Sample attribute (with one, no client
    # answers the query): the cadence is applied to the rows instead
    query = a.Time(start_dt, end_dt), a.Instrument("GONG"), a.Physobs("LOS_magnetic_field")
    result = _search(label, *query, archive="NSO's archive", client=GONGClient)
    # (sunpy takes a fault of the server, or a notice in place of a folder's
    # page, for folders with no file in them)
    error = None if result.file_num else _folder_page(GONG_ARCHIVE)[1]
    if error is not None:
        raise ArchiveError(f"NSO's archive could not be searched for {label}: {plain_reason(error)}")
    if sample and len(result):
        result = result[0, _thin_rows(result[0], sample)]
    if not _found(result):
        _no_data(label, start_time, end_time)
        return []
    if dry_run:
        return _listed(result)
    downloaded = robust_fido_fetch(result, output_dir)
    files = [str(p) for p in downloaded]
    print(f"Successfully downloaded {_count_of(len(files), 'GONG synoptic magnetogram file')} (Gauss, as the archive sends them).", flush=True)
    return files


# ------------------------------------------------------------------------ CLI
_EUV = ("171", "195", "284", "304")
# The values --wavelength and --detector can have, by instrument (the first
# detector is what is downloaded without the option)
_WAVELENGTH_CHOICES = {
    "AIA": tuple(w for group in WAVELENGTHS.values() for w in group),
    "EIT": _EUV,
    "SUVI": SUVI_WAVELENGTHS,
    "STEREO": _EUV,
    "IRIS": ("1330", "1400", "2796", "2832"),
}
_DETECTOR_CHOICES = {"LASCO": ("C2", "C3"), "STEREO": ("EUVI", "COR1", "COR2")}
# The options of one instrument alone: whose each is, and what it is when not given
_OWN_OPTIONS = {
    "soho_instrument": ("SOHO", "EIT"), "series": ("HMI", "M_45s"), "physobs": ("MDI", "magnetogram"), "level": ("SUVI", "2"),
    "spacecraft": ("STEREO", "A"), "psf": ("AIA", False), "no_degradation": ("AIA", False), "no_exposure_norm": ("AIA", False),
}


def _time_option(text):
    import argparse

    try:
        return _parse_time(text).strftime(TIME_FORMAT)
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e))


def _cadence_option(text):
    import argparse

    try:
        seconds = float(text)
    except ValueError:
        seconds = 0
    if not 0 < seconds < float("inf"):
        raise argparse.ArgumentTypeError(f"{text!r} is not a number of seconds above 0")
    return seconds


def main():
    """Command line: python -m solar_radio_image_viewer.solar_data_downloader --instrument aia ..."""
    import argparse

    parser = argparse.ArgumentParser(
        prog="python -m solar_radio_image_viewer.solar_data_downloader",
        description="Download solar images and prepare them for SolarViewer. Without any option, on a terminal, a menu asks for them.",
    )
    parser.add_argument("--instrument", required=True, choices=["aia", "hmi", "iris", "soho", "suvi", "stereo", "gong"])
    parser.add_argument("--start", required=True, type=_time_option, help="start time (UTC), YYYY.MM.DD HH:MM:SS")
    parser.add_argument("--end", required=True, type=_time_option, help="end time (UTC), YYYY.MM.DD HH:MM:SS")
    parser.add_argument("--output", default="./solar_data", help="output folder")
    parser.add_argument("--wavelength", help="AIA/EIT/SUVI/EUVI/IRIS wavelength in Å")
    parser.add_argument("--series", choices=list(HMI_SERIES), help="HMI series (M_45s when omitted)")
    parser.add_argument("--soho-instrument", choices=["EIT", "LASCO", "MDI"], help="SOHO instrument (EIT when omitted)")
    parser.add_argument("--detector", type=str.upper, help="LASCO detector (C2, C3) or STEREO instrument (EUVI, COR1, COR2)")
    parser.add_argument("--spacecraft", choices=["A", "B"], help="STEREO spacecraft (A when omitted)")
    parser.add_argument(
        "--physobs", choices=["magnetogram", "continuum", *MDI_SERIES],
        help="MDI product: magnetogram (when omitted) or continuum (VSO), M_96m or Ic_6h (JSOC, needs --email)",
    )
    parser.add_argument("--level", choices=["2", "1b"], help="SUVI level (2 when omitted)")
    parser.add_argument("--sample", type=_cadence_option, help="cadence in seconds (every image when omitted)")
    parser.add_argument("--email", help="email registered at JSOC (for its exports)")
    parser.add_argument("--use-jsoc", action="store_true", help="export from JSOC instead of the VSO (needs --email)")
    parser.add_argument("--no-process", action="store_true", help="keep the files as downloaded")
    parser.add_argument("--keep-originals", action="store_true", help="keep the downloaded files next to the prepared ones")
    parser.add_argument("--psf", action="store_true", help="AIA: deconvolve the PSF (slow)")
    parser.add_argument("--no-degradation", action="store_true", help="AIA: skip the degradation correction")
    parser.add_argument("--no-exposure-norm", action="store_true", help="AIA: keep DN instead of DN/s")
    args = parser.parse_args()

    if _parse_time(args.end) <= _parse_time(args.start):
        parser.error("--end must be after --start")
    name = (args.soho_instrument or "EIT") if args.instrument == "soho" else args.instrument.upper()
    for option, (owner, default) in _OWN_OPTIONS.items():
        if not getattr(args, option):
            setattr(args, option, default)
        elif owner not in (name, args.instrument.upper()):
            parser.error(f"--{option.replace('_', '-')} is for {owner}, not for {name}")
    for option, value, choices in (
        ("--wavelength", args.wavelength, _WAVELENGTH_CHOICES.get(name)),
        ("--detector", args.detector, _DETECTOR_CHOICES.get(name)),
    ):
        if value is not None and choices is None:
            parser.error(f"{option} does not apply to {name}")
        if value is not None and value not in choices:
            parser.error(f"{option} for {name} is one of {', '.join(choices)}")
    detector = args.detector or _DETECTOR_CHOICES.get(name, (None,))[0]
    if args.instrument == "aia" and not args.wavelength:
        parser.error("--wavelength is required for AIA")
    if args.use_jsoc and name not in ("AIA", "HMI", "MDI"):
        parser.error(f"JSOC has no {name} data: leave --use-jsoc out")
    jsoc = args.use_jsoc or (name == "HMI" and "720" in args.series) or (name == "MDI" and args.physobs in MDI_SERIES)
    if jsoc and name == "MDI" and args.physobs not in MDI_SERIES:
        parser.error(f"JSOC exports MDI as --physobs {' or '.join(MDI_SERIES)}")
    if jsoc and not EMAIL.fullmatch(args.email or ""):
        parser.error(f"a JSOC export needs --email, an address registered at {JSOC_REGISTER}")

    common = dict(
        start_time=args.start,
        end_time=args.end,
        output_dir=args.output,
        skip_calibration=args.no_process,
        sample=args.sample,
        keep_originals=args.keep_originals,
    )
    try:
        if args.instrument == "aia":
            aia = dict(apply_psf=args.psf, apply_degradation=not args.no_degradation, apply_exposure_norm=not args.no_exposure_norm)
            if jsoc:
                files = download_aia(args.wavelength, email=args.email, **common, **aia)
            else:
                files = download_aia_with_fido(args.wavelength, **common, **aia)
        elif args.instrument == "hmi":
            if jsoc:
                files = download_hmi(args.series, email=args.email, **common)
            else:
                files = download_hmi_with_fido(args.series, **common)
        elif args.instrument == "iris":
            files = download_iris(wavelength=args.wavelength, **common)
        elif args.instrument == "soho":
            if jsoc:
                files = download_mdi(args.physobs, email=args.email, **common)
            else:
                files = download_soho(name, wavelength=args.wavelength, detector=detector, physobs=args.physobs, **common)
        elif args.instrument == "suvi":
            files = download_goes_suvi(wavelength=args.wavelength, level=args.level, **common)
        elif args.instrument == "stereo":
            files = download_stereo(spacecraft=args.spacecraft, instrument=detector, wavelength=args.wavelength, **common)
        else:
            files = download_gong(**common)
    except KeyboardInterrupt:
        print("\nStopped.")
        return 130
    except Exception as e:
        print(f"Error: {e}")
        return 1
    print(f"\n{_count_of(len(files))} in {args.output}" if files else "\nNothing was downloaded.")
    for f in files:
        print("  " + f)
    return 0 if files else 1


if __name__ == "__main__":
    import sys

    sys.exit(main())
