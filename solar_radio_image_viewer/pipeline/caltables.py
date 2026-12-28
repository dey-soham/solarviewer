"""
What the window Calibration tables shows, read and worked out (no Qt here).

A CASA calibration table has a row per antenna, spectral window and solution
time: ANTENNA1 is the antenna, ANTENNA2 the reference antenna,
SPECTRAL_WINDOW_ID the window whose channels (CHAN_FREQ and CHAN_WIDTH of the
SPECTRAL_WINDOW subtable) the row's CPARAM has; FLAG and SNR go with CPARAM.
``read_caltable`` sorts the rows into one array per spectral window, by
solution, antenna, channel and polarization (``CalTable``).

casacore reads the table in a process of its own: it must not be loaded
beside Qt, and a read that hangs can be stopped.
"""

import errno
import io
import os
import pickle
import subprocess
import sys
import warnings
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

import numpy as np

# The path goes to this script as an argument and the arrays come back as
# NumPy .npz bytes, so no file name can break it and nothing is unpickled
_READ_CALTABLE_SCRIPT = """
import io, sys
import numpy as np
from casacore.tables import table

path = sys.argv[1]
tb = table(path, readonly=True, ack=False)
columns = tb.colnames()
arrays = {
    "columns": np.array(columns),
    "kind": np.array(str(tb.getkeywords().get("VisCal", ""))),
}
if {"CPARAM", "FLAG", "ANTENNA1", "SPECTRAL_WINDOW_ID", "TIME"} <= set(columns) and tb.nrows():
    for name in ("ANTENNA1", "ANTENNA2", "SPECTRAL_WINDOW_ID", "TIME"):
        if name in columns:
            arrays[name] = tb.getcol(name)
    # (a window at a time: the windows can have different numbers of channels)
    windows = table(path + "/SPECTRAL_WINDOW", readonly=True, ack=False)
    for window in np.unique(arrays["SPECTRAL_WINDOW_ID"]):
        rows = tb.selectrows(np.flatnonzero(arrays["SPECTRAL_WINDOW_ID"] == window))
        arrays[f"freq_{window}"] = windows.getcell("CHAN_FREQ", int(window))
        arrays[f"width_{window}"] = windows.getcell("CHAN_WIDTH", int(window))
        arrays[f"gain_{window}"] = rows.getcol("CPARAM")
        arrays[f"flag_{window}"] = rows.getcol("FLAG")
        if "SNR" in columns and rows.iscelldefined("SNR", 0):
            arrays[f"snr_{window}"] = rows.getcol("SNR")
    if "ANTENNA" in tb.keywordnames():
        arrays["names"] = np.array(table(path + "/ANTENNA", readonly=True, ack=False).getcol("NAME"))
buffer = io.BytesIO()
np.savez(buffer, **arrays)
sys.stdout.buffer.write(buffer.getvalue())
"""

READ_TIMEOUT_S = 300
SHOWN = (
    "This window shows CASA tables of complex gains, as bandpass (B Jones) and "
    "gaincal (G or T Jones) write them."
)
KINDS = {"B": "Bandpass", "G": "Gains", "T": "Gains", "D": "Leakage", "Df": "Leakage", "X": "Crosshand phase", "Xf": "Crosshand phase"}
CROSSPHASE_SHOWN = (
    "A crossphase file is a NumPy array of three rows: the frequency in Hz, the phase "
    "between X and Y in degrees, and flags (not 0: flagged)."
)
MEANINGS = {  # of what the lines of facts say
    "flagged": "Flagged: marked as bad, as where CASA found no good solution",
    "reference": "Reference: the antenna whose phase counts as zero",
    "in the fit": "Fit: a parabola through all channels but those flagged or far from the others",
}
MJD_EPOCH = np.datetime64("1858-11-17T00:00:00.000")  # (TIME counts its seconds)
SAME_TIME = 1e-3  # seconds: CASA's times of one solution can be a few microseconds apart


class NotShown(ValueError):
    """The table was read, but holds nothing that is shown."""


@dataclass
class SpectralWindow:
    """The solutions in one spectral window."""

    id: int
    freq: np.ndarray  # of each channel, MHz, rising
    width: np.ndarray  # of each channel, MHz
    time: np.ndarray  # of each solution, MJD seconds; NaN: none in this window
    gain: np.ndarray  # [solution, antenna, channel, polarization]; NaN: flagged
    snr: np.ndarray  # of each gain, or None: the table does not have it
    solved: np.ndarray  # [solution, antenna]: whether the table has a row for it

    def label(self):
        return f"{self.id} · {frequency_range(self.freq)}"


@dataclass
class CalTable:
    kind: str  # as CASA names it: "B Jones", "G Jones"…
    antennas: np.ndarray  # the ANTENNA1 of the rows, rising
    names: list  # of those antennas; None without an ANTENNA subtable
    references: list  # the reference antennas, as antenna_label names them
    windows: list  # SpectralWindow, by frequency
    times: np.ndarray  # [solution, (first, last)], MJD seconds

    @property
    def polarizations(self):
        """The table does not say which feeds the telescope has: X and Y
        stand for the first and the second polarization."""
        return ("X", "Y") if self.windows[0].gain.shape[3] > 1 else ("X and Y",)

    def antenna_name(self, index):
        return self.names[index] if self.names else str(self.antennas[index])

    def antenna_label(self, index):
        number = self.antennas[index]
        return f"{self.names[index]} ({number})" if self.names else f"Antenna {number}"

    @cached_property
    def _shown_of_a_time(self):
        """The part of a time as text: with the date if the table's differ,
        and with decimals if its times are closer than a second."""
        steps = np.diff(self.times[:, 0])
        finer = np.any((steps > SAME_TIME) & (steps < 1))
        dated = str(utc(self.times[0, 0]))[:10] != str(utc(self.times[-1, 1]))[:10]
        return slice(0 if dated else 11, 23 if finer else 19)

    def time_label(self, solution):
        """When ``solution`` is from, UTC."""
        begin, end = (
            str(utc(t))[self._shown_of_a_time].replace("T", " ") for t in self.times[solution]
        )
        return begin if begin == end else f"{begin}–{end}"

    def which(self, solution):
        """What tells ``solution`` from others of its time, " (1 of 2)": there
        are several where some were appended to the table."""
        starts = self.times[:, 0]
        first, end = np.searchsorted(starts, starts[solution] + np.array([-SAME_TIME, SAME_TIME]))
        return f" ({solution - first + 1} of {end - first})" if end - first > 1 else ""

    def called(self):
        """What kind of table it is, and in brackets CASA's name for that."""
        meant = KINDS.get(self.kind.removesuffix(" Jones"))
        return f"{meant} ({self.kind})" if meant else self.kind

    def flagged(self):
        """How much of it is flagged, and which antennas are altogether; "" if
        nothing is."""
        there, solved, seen = 0, 0, np.zeros(len(self.antennas), bool)
        for window in self.windows:
            finite = np.isfinite(window.gain)
            there += np.count_nonzero(finite)
            solved += np.count_nonzero(window.solved) * finite[0, 0].size
            seen |= finite.any(axis=(0, 2, 3))
        if there == solved:
            return ""
        share = round(100 * (1 - there / solved))
        text = f"{'under 1' if not share else 'over 99' if share == 100 and there else share}% flagged"
        lost = [self.antenna_name(antenna) for antenna in np.flatnonzero(~seen)]
        if not self.names:
            lost = [f"antenna {name}" for name in lost]
        if lost and there:
            text += f", all of {' and '.join(lost) if len(lost) < 3 else counted(len(lost), 'antenna')}"
        return text

    def facts(self):
        """What the table holds, on one line."""
        channels = [len(w.freq) for w in self.windows]
        first, last = (str(utc(t))[:19].replace("T", " ") for t in (self.times[0, 0], self.times[-1, 1]))
        if first != last:
            first += "–" + (last[11:] if last[:10] == first[:10] else last)
        solutions = len(self.times)
        return " · ".join(
            part for part in (
                self.called(),
                counted(len(self.antennas), "antenna"),
                self.flagged(),
                counted(len(self.windows), "spectral window") if len(self.windows) > 1 else "",
                (f"{sum(channels):,} channels, " if max(channels) > 1 else "")
                + frequency_range(np.concatenate([w.freq for w in self.windows])),
                (f"{solutions:,} solutions, " if solutions > 1 else "") + f"{first} UTC",
                f"reference {', '.join(self.references)}" if self.references else "",
            ) if part
        )


def explained(facts):
    """The ``facts`` of a line under each other, and what the words in them mean."""
    lines = [fact[:1].upper() + fact[1:] for fact in facts.split(" · ")]
    return "\n".join(lines + [meaning for words, meaning in MEANINGS.items() if words in facts])


def counted(number, thing):
    return f"{number} {thing}" if number == 1 else f"{number:,} {thing}s"


def utc(mjd_seconds):
    return MJD_EPOCH + np.round(np.asarray(mjd_seconds) * 1000).astype("timedelta64[ms]")


def frequency_range(freq):
    """The span of ``freq`` (MHz) as text."""
    low, high = (f"{f:.3f}".rstrip("0").rstrip(".") for f in (np.min(freq), np.max(freq)))
    return f"{low} MHz" if low == high else f"{low}–{high} MHz"


# ---------------------------------------------------------------- reading


def read_caltable(path, timeout=READ_TIMEOUT_S, on_start=None):
    """The CalTable of the CASA table ``path``. ``on_start(process)`` is
    given the process that reads it, so that it can be stopped by killing it."""
    if os.path.isdir(path) and not os.access(path, os.R_OK | os.X_OK):
        raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), path)
    if os.path.isdir(path) and not os.path.exists(os.path.join(path, "table.dat")):
        raise NotShown("It is a folder, but not a CASA table: choose the table's own folder.")
    process = subprocess.Popen(
        [sys.executable, "-c", _READ_CALTABLE_SCRIPT, str(Path(path).absolute())],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=os.getcwd() if os.access(os.getcwd(), os.W_OK) else os.path.expanduser("~"),
    )
    if on_start is not None:
        on_start(process)
    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate()
        raise RuntimeError(f"Reading the table took over {timeout} s; is the disk reachable?")
    if process.returncode != 0:
        # (the last line of a traceback: "RuntimeError: Table /x does not exist")
        lines = stderr.decode(errors="replace").strip().splitlines()
        said = lines[-1].removeprefix("RuntimeError: ") if lines else ""
        raise RuntimeError(said or f"The reader ended with code {process.returncode}")

    with np.load(io.BytesIO(stdout)) as arrays:
        return arrange({key: arrays[key] for key in arrays.files})


def arrange(arrays):
    """The CalTable of the columns read (raises NotShown if there is none)."""
    kind = str(arrays["kind"])
    if "TIME" not in arrays:
        raise NotShown(_why_not(set(arrays["columns"].tolist()), kind))
    if kind.endswith("Mueller"):  # (blcal's: ANTENNA1 is only one of the two)
        raise NotShown(f"Its gains ({kind}) are per baseline, not per antenna.")
    antenna, window_id, time = arrays["ANTENNA1"], arrays["SPECTRAL_WINDOW_ID"], arrays["TIME"]
    reference = arrays.get("ANTENNA2", np.full(len(time), -1))
    antennas, column = np.unique(antenna, return_inverse=True)
    solution = solution_of_rows(time, antenna, window_id, reference)
    count = solution.max() + 1
    in_turn = np.lexsort((time, solution))
    first = np.unique(solution[in_turn], return_index=True)[1]
    times = time[in_turn][np.column_stack([first, np.r_[first[1:], len(time)] - 1])]

    windows = []
    for number in np.unique(window_id):
        here = window_id == number
        gain, flag = arrays[f"gain_{number}"], arrays[f"flag_{number}"]
        freq = arrays[f"freq_{number}"] / 1e6
        width = np.abs(arrays[f"width_{number}"]) / 1e6
        if gain.shape[1] == 1:  # (one solution for the whole window)
            freq, width = np.array([freq.mean()]), np.array([width.sum()])
        elif len(freq) != gain.shape[1]:
            raise NotShown(
                f"Its solutions in spectral window {number} have {gain.shape[1]:,} channels, "
                f"but the window has {len(freq):,}: their frequencies are not known."
            )
        rising = np.argsort(freq, kind="stable")
        place = solution[here], column[here]
        shape = (count, len(antennas)) + gain.shape[1:]

        def placed(values, blank):
            array = np.full(shape, blank, dtype=values.dtype)
            array[place] = np.where(flag, blank, values)[:, rising]
            return array

        solved = np.zeros(shape[:2], bool)
        solved[place] = True
        moment = np.full(count, np.nan)
        moment[solution[here]] = time[here]
        snr = arrays.get(f"snr_{number}")
        windows.append(SpectralWindow(
            int(number), freq[rising], width[rising], moment, placed(gain, np.nan),
            placed(snr, np.nan) if snr is not None else None, solved,
        ))
    windows.sort(key=lambda w: w.freq[0])

    known = arrays.get("names", np.array([])).tolist()
    names = [known[a] for a in antennas] if antennas[-1] < len(known) else None
    references = [
        known[r] if r < len(known) else f"antenna {r}"
        for r in np.unique(reference) if r >= 0  # (-1: none)
    ]
    return CalTable(kind, antennas, names, references, windows, times)


def _why_not(columns, kind):
    if "UVW" in columns:
        return "It is a Measurement Set, not a calibration table."
    if "FPARAM" in columns:
        return (
            f"It is a {kind or 'calibration'} table, which holds real numbers "
            "(delays, say), not complex gains."
        )
    if "POLY_COEFF_AMP" in columns:
        return "It holds the coefficients of polynomials (BPOLY) or splines (GSPLINE), not complex gains."
    missing = {"ANTENNA1", "CPARAM", "FLAG", "SPECTRAL_WINDOW_ID", "TIME"} - columns
    if "CPARAM" not in missing:
        return f"It has no {', '.join(sorted(missing))} column." if missing else "It has no solutions."
    return "It is a CASA table, but not a calibration table."


def solution_of_rows(time, antenna, window, reference):
    """The number (0, 1, …) of the solution each row belongs to.

    The rows of one time are one solution. So are those of times that follow
    one another as long as no antenna comes a second time in a window: spectral
    windows observed in turn are solved for at different times. One that comes
    a second time at the same time (solutions appended to a table) is another
    solution too. CASA sorts the rows of such a table: which of them belong
    together, only their reference antennas can tell."""
    in_turn = np.argsort(time, kind="stable")
    moment = np.empty(len(time), int)
    moment[in_turn] = np.cumsum(np.r_[0, np.diff(time[in_turn]) > SAME_TIME])

    pair = window.astype(np.int64) * (int(antenna.max()) + 1) + antenna
    # How many rows before have the same antenna, window and time
    order = np.lexsort((reference, pair, moment))
    new = np.flatnonzero(np.r_[True, (np.diff(moment[order]) != 0) | (np.diff(pair[order]) != 0)])
    repeat = np.empty(len(pair), int)
    repeat[order] = np.arange(len(pair)) - np.repeat(new, np.diff(np.r_[new, len(pair)]))

    by_time = np.lexsort((repeat, moment))
    pair = pair[by_time]
    # The place of the row before with the same antenna and window; -1: none
    order = np.argsort(pair, kind="stable")
    before = np.full(len(pair), -1)
    again = np.flatnonzero(pair[order][1:] == pair[order][:-1])
    before[order[again + 1]] = order[again]

    starts = np.flatnonzero(np.r_[True, (np.diff(moment[by_time]) != 0) | (np.diff(repeat[by_time]) != 0)])
    latest = np.maximum.reduceat(before, starts)
    numbers, number, first_row = [], 0, 0
    for row, last in zip(starts.tolist(), latest.tolist()):
        if last >= first_row and row:
            number, first_row = number + 1, row
        numbers.append(number)
    solution = np.empty(len(pair), int)
    solution[by_time] = np.repeat(numbers, np.diff(np.r_[starts, len(pair)]))
    return solution


# ------------------------------------------------- the numbers of the views


def amplitude_or_phase(gain, what):
    """``gain``'s amplitude or, for "Phase", its phase in degrees."""
    return np.angle(gain, deg=True) if what == "Phase" else np.abs(gain)


def unwrapped_phase(gain):
    """The phase in degrees along the channels of ``gain`` without jumps of
    360. Flagged channels stay blank and are passed over with the slope of the
    channels beside them: that of a delay can be more than half a turn there."""
    phase = np.angle(gain, deg=True)
    good = np.flatnonzero(np.isfinite(phase))
    if len(good) < 2:
        return phase
    apart, steps = np.diff(good), np.diff(phase[good])
    steps -= 360 * np.round(steps / 360)
    near = apart == 1
    total, count = (np.r_[0, np.cumsum(v)] for v in (np.where(near, steps, 0), near))
    here = np.arange(len(steps))
    begin, end = np.maximum(here - 16, 0), np.minimum(here + 17, len(steps))
    slope = (total[end] - total[begin]) / np.maximum(count[end] - count[begin], 1)
    steps += 360 * np.round(np.where(near, 0, slope * apart - steps) / 360)
    phase[good[1:]] = phase[good[0]] + np.cumsum(steps)
    return phase


def median_difference(gain, what):
    """How far each antenna (first axis) is from the median of them all, in
    each channel. The median phase is that about a first guess, the direction
    of the median cosine and sine, as phases wrap at 180 degrees."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)  # (a channel all flagged)
        if what != "Phase":
            return np.abs(gain) - np.nanmedian(np.abs(gain), axis=0)
        unit = gain / np.abs(gain)
        guess = np.nanmedian(unit.real, axis=0) + 1j * np.nanmedian(unit.imag, axis=0)
        about = np.angle(unit * np.conj(guess), deg=True)
        difference = about - np.nanmedian(about, axis=0)
        return 180 - (180 - difference) % 360  # (above -180, up to 180)


def xy_phase(gain):
    """The phase between the two polarizations (last axis), X - Y, degrees."""
    return np.angle(gain[..., 0] * np.conj(gain[..., 1]), deg=True)


def amplitude_rms(gains):
    """The RMS of the amplitude over the channels about its mean, for each
    antenna and polarization. ``gains``: [antenna, channel, polarization] of
    each window, whose levels can differ: each is taken about its own mean.
    Windows of one channel have no scatter of their own: they are left out
    or, if there are no others, taken together."""
    wide = [gain for gain in gains if gain.shape[1] > 1]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)  # (an antenna all flagged)
        offsets = [
            np.abs(gain) - np.nanmean(np.abs(gain), axis=1, keepdims=True)
            for gain in wide or [np.concatenate(gains, axis=1)]
        ]
        return np.sqrt(np.nanmean(np.concatenate(offsets, axis=1) ** 2, axis=1))


# ------------------------------------------------------------- crossphase

# What a pickle of arrays and numbers is made of
_OF_ARRAYS = {"_reconstruct", "_frombuffer", "scalar", "ndarray", "dtype"}


class _ArraysOnly(pickle.Unpickler):
    """Reads a pickle that holds arrays and numbers and refuses any other: a
    pickle can name whatever function it likes, to be called as it is read."""

    def find_class(self, module, name):
        if (module.split(".")[0] == "numpy" and name in _OF_ARRAYS) or (module, name) == ("_codecs", "encode"):
            return super().find_class(module, name)
        raise NotShown("It holds something else than numbers.")


def load_array(path):
    """The array in the .npy file ``path``, also one of objects, which numpy
    writes as a pickle and by itself reads only with whatever is in it."""
    try:
        return np.load(path)
    except ValueError:  # (it is one of objects, or no array at all)
        pass
    formats = np.lib.format
    with open(path, "rb") as file:
        if file.read(formats.MAGIC_LEN)[:-2] == formats.MAGIC_PREFIX:
            file.seek(0)
            version = formats.read_magic(file)
            (formats.read_array_header_1_0 if version == (1, 0) else formats.read_array_header_2_0)(file)
        else:
            file.seek(0)
        return _ArraysOnly(file).load()


def read_crossphase(path):
    """What the crossphase file ``path`` holds, with its fit."""
    loaded = load_array(path)
    if getattr(loaded, "ndim", 0) != 2 or len(loaded) < 3:
        raise NotShown("It holds something else than a crossphase.")
    freq = np.array(loaded[0] / 1e6, dtype=float)
    phase = np.array(loaded[1], dtype=float)
    flagged = np.array(loaded[2], dtype=float) != 0

    # The fit leaves out flagged channels, blank ones and outliers
    good = np.isfinite(phase) & ~flagged
    if good.sum() < 4:
        raise NotShown(f"A fit takes at least 4 channels, but {good.sum():,} of {len(phase):,} are not flagged.")
    deviation = np.abs(phase - np.median(phase[good]))
    used = good & (deviation <= 10 * np.median(deviation[good]))

    fit = np.poly1d(np.polyfit(freq[used], phase[used], 2))
    fitted = fit(freq[used])
    residuals = phase[used] - fitted
    scatter = np.sum((phase[used] - np.mean(phase[used])) ** 2)
    return {
        "freq": freq,
        "phase": phase,
        "flagged": flagged,
        "used": used,
        "fitted": fitted,
        "r_squared": 1 - np.sum(residuals**2) / scatter if scatter else np.nan,
        "std_residuals": np.std(residuals),
    }


def crossphase_facts(crossphase):
    """What a crossphase file holds, on one line."""
    channels, flagged = len(crossphase["freq"]), int(crossphase["flagged"].sum())
    return " · ".join((
        counted(channels, "channel") + (f" ({flagged} flagged)" if flagged else ""),
        frequency_range(crossphase["freq"]),
        f"{crossphase['used'].sum()} in the fit, with a scatter of {crossphase['std_residuals']:.3g}°",
    ))
