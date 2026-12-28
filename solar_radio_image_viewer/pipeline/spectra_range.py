"""
The range of colours that a dynamic spectrum opens with, in which bursts show.

Transmitters on the ground are thousands of times stronger than the Sun, and
where they fill channels, even the middle 99 % of all values reach up to them:
the Sun and its bursts then have a few of the colours between them. Such
channels are found by what tells them from the Sun, and left out:

- they change much more than most channels do, and out of step with the channels
  beside them (a burst is in many channels at a time), or
- their level is far from that of all others (as is that of a dead channel).

Only the range is taken without them. They are drawn, and every value is what
the file has. No Qt here.
"""

import numpy as np

FEW_CHANNELS, FEW_TIMES = 8, 16  # with fewer it cannot be told: all are used
RESTLESS = 8.0  # times the change that is usual in the quiet channels
IN_STEP = 0.5  # the correlation with a channel beside it, from which on it is no interference
FENCE = 1.5  # interquartile ranges beyond the quartiles of all levels (Tukey's rule)
FEWEST_LEFT = 1 / 3  # of the channels: where more are left out, the rule does not suit the data
SAMPLES = 300_000  # values looked at
LEVELS_APART = 10.0  # of the channels, highest to lowest: from here equal ratios are to be equal steps of colour
IN_LOGARITHMS = ("db", "dbm", "digit", "digits", "log")  # units whose values are logarithms already


def _at(ranked, count, share):
    """The value that ``share`` of each column is below; of ``ranked`` columns
    the first ``count`` are values, the others NaN."""
    column = np.arange(ranked.shape[1])
    place = np.maximum(count - 1, 0) * share
    low = place.astype(int)
    high = np.minimum(low + 1, np.maximum(count - 1, 0))
    return ranked[low, column] + (place - low) * (ranked[high, column] - ranked[low, column])


def _comparable(rows):
    """(``rows`` such that a difference means the same in a weak channel as in
    a strong one: the logarithms of what has no negative values; whether they
    are logarithms). A zero is no value there: the channel is dead, or the time
    is missing."""
    rows = np.where(np.isfinite(rows), rows, np.nan).astype(np.float64)
    with np.errstate(invalid="ignore", divide="ignore"):
        if (rows < 0).any() or not (rows > 0).any():
            return rows, False
        return np.log10(np.where(rows > 0, rows, np.nan)), True


def look_at(data, unit=""):
    """(which channels of ``data``, (time, frequency), are without interference;
    whether the levels of those are so far apart that a logarithmic scale suits
    them, their ``unit`` being no logarithm itself)."""
    times, channels = data.shape
    all_of_them = np.ones(channels, bool)
    step = max(1, times // max(SAMPLES // max(channels, 1), 100))
    values, logarithms = _comparable(data[::step])
    count = np.isfinite(values).sum(axis=0)
    known = count > 0
    if known.sum() < FEW_CHANNELS or len(values) < FEW_TIMES:
        return all_of_them, False

    level = _at(np.sort(values, axis=0), count, 0.5)
    apart = values - level
    ranked = np.sort(np.abs(apart), axis=0)
    # (of noise both are its standard deviation; what is there for a while alone is in the second)
    noise = 1.4826 * _at(ranked, count, 0.5)
    change = np.fmax(noise, _at(ranked, count, 0.95) / 1.96)
    moving = noise > 0
    if not moving.any():
        return all_of_them, False
    noise, usual = np.percentile(noise[moving], 25), np.percentile(change[moving], 25)

    # How far each goes with the one beside it, single spikes cut
    cut = np.nan_to_num(np.clip(apart, -3 * change, 3 * change))
    cut -= cut.mean(axis=0)
    size = np.sqrt((cut**2).mean(axis=0))
    with np.errstate(invalid="ignore", divide="ignore"):
        beside = np.nan_to_num((cut[:, 1:] * cut[:, :-1]).mean(axis=0) / (size[1:] * size[:-1]))
    in_step = np.maximum(np.append(beside, 0), np.append(0, beside)) >= IN_STEP

    clear = known & ~((change > RESTLESS * usual) & ~in_step)
    if clear.any():
        low, high = np.percentile(level[clear], (25, 75))
        reach = FENCE * max(high - low, 3 * noise)
        clear &= (level >= low - reach) & (level <= high + reach)
    if clear.sum() < FEWEST_LEFT * known.sum():
        return all_of_them, False
    far = level[clear].max() - level[clear].min() > np.log10(LEVELS_APART)
    return clear, bool(logarithms and far and unit.strip().lower() not in IN_LOGARITHMS)
