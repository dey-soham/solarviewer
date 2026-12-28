"""
The range of colours that a dynamic spectrum opens with, in which bursts show.

Transmitters on the ground are thousands of times stronger than the Sun, and
where they fill channels, even the middle 99 % of all values reach up to them:
the Sun and its bursts then have a few of the colours between them. Such
channels are found by what tells them from the Sun, and left out:

- they change much more than most channels do, and out of step with the channels
  beside them (a burst is in many channels at a time), or
- their level is far from those of the channels beside them, or from that of all
  others (as is that of a dead channel).

The range is the middle 99 % of what remains, with room over the channels with the
highest level for a burst to show in them too. It is only the range that is taken
without them: they are drawn, and every value is what the file has. No Qt here.
"""

from typing import NamedTuple

import numpy as np

FEW_CHANNELS, FEW_TIMES = 8, 16  # with fewer it cannot be told: all are used
RESTLESS = 8.0  # times the change that is usual in the quiet channels
IN_STEP = 0.5  # the correlation with a channel beside it, from which on it is no interference
BESIDE = 3  # channels either side, whose levels one is compared with
APART = 6.0  # times the usual difference of two levels beside each other
FENCE = 1.5  # interquartile ranges beyond the quartiles of all levels (Tukey's rule)
FEWEST_LEFT = 1 / 3  # of the channels: where more are left out, the rule does not suit the data
SAMPLES = 150_000  # values looked at
MIDDLE = 0.005, 0.995  # the shares of the values below the range, and below its end
MOST_ROOM = 2.0  # times the highest level: a strong burst may be brighter than all colours


class Look(NamedTuple):
    """What ``look_at`` found."""

    clear: np.ndarray  # which channels are without interference
    top: float = -np.inf  # the range ends here at the least


def _at(ranked, count, share):
    """The value that ``share`` of each column is below; of ``ranked`` columns
    the first ``count`` are values, the others NaN."""
    column = np.arange(ranked.shape[1])
    place = np.maximum(count - 1, 0) * share
    low = place.astype(int)
    high = np.minimum(low + 1, np.maximum(count - 1, 0))
    value = ranked[low, column] + (place - low) * (ranked[high, column] - ranked[low, column])
    return value.astype(np.float32)  # (what is worked out with it takes half as long so)


def _comparable(rows):
    """(``rows`` such that a difference means the same in a weak channel as in
    a strong one: the logarithms of what has no negative values; whether they
    are logarithms). A zero is no value there: the channel is dead, or the time
    is missing."""
    rows = np.where(np.isfinite(rows), rows, np.nan).astype(np.float32)
    with np.errstate(invalid="ignore", divide="ignore"):
        if (rows < 0).any() or not (rows > 0).any():
            return rows, False
        return np.log10(np.where(rows > 0, rows, np.nan)), True


def _stands_out(level):
    """By how much each of the ``level``s is above, or below, all of those beside
    it, on its left and on its right, but for one on each side: a line of
    interference may be two channels wide."""
    by = []
    for way in (level, -level):
        beside = np.sort(np.lib.stride_tricks.sliding_window_view(
            np.pad(way, BESIDE, constant_values=-np.inf), BESIDE), axis=1)[:, -2]
        by.append(way - np.maximum(beside[: len(way)], beside[BESIDE + 1 :]))
    return np.maximum(*by)


def _in_step(apart, change):
    """Which channels go up and down with one beside them, single spikes cut."""
    cut = np.nan_to_num(np.clip(apart, -3 * change, 3 * change))
    cut -= cut.mean(axis=0)
    size = np.sqrt((cut**2).mean(axis=0))
    with np.errstate(invalid="ignore", divide="ignore"):
        both = np.nan_to_num((cut[:, 1:] * cut[:, :-1]).mean(axis=0) / (size[1:] * size[:-1]))
    return np.maximum(np.append(both, 0), np.append(0, both)) >= IN_STEP


def range_of(data):
    """(low, high) of the range that ``data``, (time, frequency), opens with."""
    look = look_at(data)
    values = data[:, look.clear]
    values = values[np.isfinite(values)]
    if not values.size:
        return 0.0, 1.0
    low, high = np.percentile(values, [100 * share for share in MIDDLE])
    return float(low), float(max(high, look.top))


def look_at(data):
    """The ``Look`` of ``data``, (time, frequency)."""
    times, channels = data.shape
    nothing = Look(np.ones(channels, bool))
    step = max(1, times // max(SAMPLES // max(channels, 1), 100))
    values, logarithms = _comparable(data[::step])
    count = np.isfinite(values).sum(axis=0)
    known = count > 0
    if known.sum() < FEW_CHANNELS or len(values) < FEW_TIMES:
        return nothing

    level = _at(np.sort(values, axis=0), count, 0.5)
    apart = values - level
    ranked = np.sort(np.abs(apart), axis=0)
    # (of noise both are its standard deviation; what is there for a while alone is in the second)
    noise = 1.4826 * _at(ranked, count, 0.5)
    change = np.fmax(noise, _at(ranked, count, 0.95) / 1.96)
    moving = noise > 0
    if not moving.any():
        return nothing
    noise, usual = np.percentile(noise[moving], 25), np.percentile(change[moving], 25)

    clear = known & ((change <= RESTLESS * usual) | _in_step(apart, change))
    if clear.any():
        step = np.median(np.abs(np.diff(level[clear]))) if clear.sum() > 1 else 0.0
        clear[clear] = _stands_out(level[clear]) <= APART * max(step, noise)
    if clear.any():
        low, high = np.percentile(level[clear], (25, 75))
        reach = FENCE * max(high - low, 3 * noise)
        clear &= (level >= low - reach) & (level <= high + reach)
    if clear.sum() < FEWEST_LEFT * known.sum():
        return nothing

    highest = np.percentile(level[clear], 98)
    excess = apart[:, clear]
    excess = np.percentile(excess[np.isfinite(excess)], 100 * MIDDLE[1])
    if not logarithms:
        return Look(clear, float(highest + excess))
    return Look(clear, float(10 ** (highest + min(excess, np.log10(MOST_ROOM)))))
