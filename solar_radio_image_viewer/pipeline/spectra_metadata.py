"""
The window Spectrum information: what the file of a dynamic spectrum says of itself,
in plain words and as the headers of all its parts.
"""

import numpy as np

from ..dialogs.file_info import HISTORY, FileInfoWindow
from ..processing.fits_io import history_lines
from .spectra_common import QUANTITIES, clock, length_text, utc

TITLE = "Spectrum information"  # as the menu calls it


class SpectrumInfo(FileInfoWindow):
    """Left open, it follows the viewer to the next file, its search kept."""

    def __init__(self, parent=None):
        super().__init__(TITLE, "spectrum_information", parent)

    def show_spectrum(self, path, headers, words):
        """``headers`` is [(name, header)] of the parts of the file ``path``, and
        ``words`` what they say (``in_words``)."""
        self.show_file(path, words, headers, _as_text(path, words, headers))


def in_words(header, times, freqs, channels):
    """What the ``header`` of a spectrum with so many ``channels`` says of it, and its
    ``times`` (MJD seconds) and ``freqs`` (MHz, or None): {section: {name: text}}, with
    what it says something of."""
    told = {
        "Observation": _observation(header, times),
        "Spectrum": _spectrum(header, times, freqs, channels),
        "Processing": _processing(header),
    }
    words = {}
    for section, rows in told.items():
        rows = {name: str(text).strip() for name, text in rows.items() if text is not None}
        words[section] = {name: text for name, text in rows.items() if text}
    return {section: rows for section, rows in words.items() if rows}


def _observation(header, times):
    first, last = times[0], times[-1]
    day, end = (f"{utc(when):%Y-%m-%d}" for when in (first, last))
    return {
        "Date/Time": f"{day} {clock(first, 0)} to {'' if day == end else end + ' '}{clock(last, 0)} UTC",
        "Length": length_text(last - first) if len(times) > 1 else None,
        "Telescope": header.get("TELESCOP"),
        "Instrument": header.get("INSTRUME"),
        "Observer": header.get("OBSERVER"),
        "Object": header.get("OBJECT"),
    }


def _spectrum(header, times, freqs, channels):
    unit = str(header.get("BUNIT", "")).strip()
    named = unit.lower() in QUANTITIES  # (what is measured, in the place of its unit)
    rows = {"Samples": f"{len(times):,}{_apart(times, _seconds)}"}
    unit_of_freqs = "MHz"
    if freqs is not None:
        if np.max(freqs) < 1:  # (as the window has it)
            freqs, unit_of_freqs = 1000 * freqs, "kHz"
        low, high = float(np.min(freqs)), float(np.max(freqs))
        rows["Frequency"] = f"{low:.6g}{f' to {high:.6g}' if channels > 1 else ''} {unit_of_freqs}"
    rows["Channels"] = f"{channels:,}{_apart(freqs, lambda step: f'{step:.4g} {unit_of_freqs}')}"
    rows["Polarization"] = header.get("POL")
    rows["Quantity"] = unit.capitalize() if named else header.get("BTYPE")
    rows["Units"] = None if named else unit
    return rows


def _processing(header):
    sets, failed = header.get("NMS"), header.get("NFAILED")
    read, flagged = (_number(header, key) for key in ("NSAMPLES", "NFLAGGED"))
    shortest, longest = (_number(header, key) for key in ("UVMIN", "UVMAX"))
    lengths = f"{shortest:g} to {longest:g}" if longest else f"{shortest:g} and longer"
    return {
        "Origin": header.get("ORIGIN"),
        "Measurement Sets": f"{sets}, {failed} failed" if sets and failed else sets,
        "Data column": header.get("DATACOL"),
        "Baselines": "None: autocorrelations" if header.get("AUTOCORR") is True
        else f"{lengths} wavelengths" if shortest or longest else None,
        "Flagged": f"{flagged / read:.1%} of what was read" if read and flagged else None,
        HISTORY: "\n".join(history_lines(header)),
    }


# --------------------------------------------------------- values as written
def _number(header, keyword):
    """The number ``header`` gives for ``keyword``, 0 for none."""
    try:
        value = float(header.get(keyword, 0))
    except (TypeError, ValueError):
        return 0.0  # (a header can hold anything)
    return value if np.isfinite(value) else 0.0


def _apart(along, written):
    """", 1 s apart" for what lies evenly ``along`` an axis, ", 1 s to 5 min apart"
    for what does not; "" for one alone, or without an axis."""
    if along is None or len(along) < 2:
        return ""
    steps = np.abs(np.diff(along))
    least, most = float(np.min(steps)), float(np.max(steps))
    if most - least <= 0.01 * most:  # (times in days are good to a microsecond)
        return f", {written(float(np.median(steps)))} apart"
    (low, of_low), (high, unit) = (written(step).split() for step in (least, most))
    return f", {low if of_low == unit else f'{low} {of_low}'} to {high} {unit} apart"


def _seconds(step):
    return f"{step:.4g} s" if step < 60 else length_text(step)


def _as_text(path, words, headers):
    """All of it, to be copied."""
    lines = [path]
    for title, rows in words.items():
        lines += ["", title]
        lines += [f"  {name}: {text}" for name, text in rows.items()]
    for name, header in headers:
        lines += ["", f"=== HDU: {name} ==="]
        lines += [line.rstrip() for line in header.tostring(sep="\n", padding=False).split("\n")]
    return "\n".join(lines).strip() + "\n"
