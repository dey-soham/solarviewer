"""
Automatic RFI flagging of dynamic spectra: ConvRFI (Zhang, Offringa, Zucca,
Kozarev & Mancini 2023, MNRAS 521, 630; https://github.com/peijin94/ConvRFI),
done with numpy and scipy instead of PyTorch.

Six fixed convolution kernels find what solar bursts don't look like:
broadband spikes one sample long and narrowband lines one channel wide (3x3
line kernels), and sharp edges (5x5). A pixel is flagged where a kernel's
response is positive, grown along the kernel's bright side. The thresholds
compare a pixel with its neighbours as a ratio, so the data must be positive
power (raw, not background-subtracted), at full resolution: a burst only a
few samples wide looks like RFI.

Every kernel is a time profile times a frequency profile, so each
convolution is two 1-D passes.
"""

from dataclasses import dataclass, replace

import numpy as np
from scipy.ndimage import correlate1d, maximum_filter1d, minimum_filter1d

# ConvRFI's defaults: the line kernels' weights (transient, narrow band) and
# the edge kernels' (time, frequency); larger flags more
DEFAULT_FACTORS = (1.6, 1.65, 0.5, 0.5)


def factors_for(sensitivity, edges=True):
    """Kernel weights for a sensitivity from 0 (gentle) to 1 (strong); 0.5
    gives ConvRFI's defaults. A line is flagged when brighter than its
    neighbours by 1.43x (gentle) to 1.11x (strong); edges likewise by 1.67x
    to 1.11x. Without ``edges`` only lines are flagged."""
    s = min(max(float(sensitivity), 0.0), 1.0) - 0.5
    lines = (1.6 + 0.4 * s, 1.65 + 0.4 * s)
    edge = 0.5 + 0.2 * s if edges else 0.0
    return lines + (edge, edge)


FEW_CHANNELS = 32
COARSE_STEP = 0.01  # from a channel to the next, as a share of the frequency
UNEVEN_SHARE = 0.05  # of the channels, next to a step half as wide again (or as narrow)
APART = 0.2  # a step this large a share of the frequency has no neighbours at its ends


def why_no_edges(freqs, count):
    """Why the edge kernels are better left out for a file of ``count``
    channels at ``freqs`` (None if not known), in words that follow "with";
    "" when they suit it.

    They compare three channels with the next two, so the wider those five
    are, the more the bursts' own spectra and the receiver's response look
    like edges. Of made-up bursts without any RFI in fine channels over 20 to
    80 MHz they flag 9%, in channels 1% of the frequency apart 13%, and 2.6%
    apart 25% (the line kernels: 0.4% in all of them)."""
    if count < FEW_CHANNELS:
        return f"only {count} channels" if count != 1 else "one channel only"
    if freqs is None:
        return ""
    freqs = np.sort(np.asarray(freqs, np.float64))
    steps = np.diff(freqs)
    if np.median(steps / np.maximum((freqs[1:] + freqs[:-1]) / 2, 1e-12)) > COARSE_STEP:
        step = float(np.median(steps))
        return f"channels {step:.2g} MHz apart" if step >= 0.01 else f"channels {step * 1000:.2g} kHz apart"
    near = np.sort(np.stack([steps[1:], steps[:-1]]), axis=0)
    if (near[1] > 1.5 * near[0]).mean() > UNEVEN_SHARE:
        return "unevenly spaced channels"
    return ""


def channels_alone(freqs):
    """The numbers of the channels at ``freqs`` whose neighbour on one side or
    the other is too far away to be compared with (a tuple).

    Of made-up bursts without any RFI in channels up to 9% of the frequency
    apart the line kernels flag 0.5% at most, 20% apart 2.5%, and at the eight
    frequencies of a flux monitor (245 MHz to 15 GHz) 27%."""
    if freqs is None or len(freqs) < 2:
        return ()
    freqs = np.asarray(freqs, np.float64)
    far = np.abs(np.diff(freqs)) > APART * np.abs(freqs[1:] + freqs[:-1]) / 2
    return tuple(np.flatnonzero(np.append(far, False) | np.append(False, far)).tolist())


def _nearest(bad):
    """Along axis 0, the index of the nearest that is not ``bad``, and how
    far it is (the axis's length or more: there is none)."""
    n = len(bad)
    rows = np.arange(n, dtype=np.int32)[:, None]
    before = np.maximum.accumulate(np.where(bad, -n, rows), axis=0)
    after = np.minimum.accumulate(np.where(bad, 2 * n, rows)[::-1], axis=0)[::-1]
    index = np.where(rows - before <= after - rows, before, after)
    return index.clip(0, n - 1), np.abs(index - rows)


def _filled(data):
    """``data`` as positive power everywhere: a sample without any (blank, or
    zero, as gaps are often filled) has that of the nearest that has some, in
    its channel or at its time. So what lies beside a gap is compared with
    its like, as at a page's edges, and not flagged for lying next to
    nothing."""
    x = np.asarray(data, dtype=np.float32)
    bad = ~((x > 0) & np.isfinite(x))
    if bad.all():
        return np.zeros_like(x)
    nt, nf = x.shape
    while bad.any():  # (again for where a blank channel crosses a gap in time)
        in_time, rows = _nearest(bad)
        in_freq, channels = (a.T for a in _nearest(bad.T))
        closer = np.where(channels < rows, np.take_along_axis(x, in_freq, 1), np.take_along_axis(x, in_time, 0))
        x = np.where(bad, closer, x)
        bad &= (rows >= nt) & (channels >= nf)
    return x


def _pass(data, weights, axis, mode):
    return correlate1d(data, np.asarray(weights, data.dtype), axis=axis, mode=mode, cval=0.0)


def _grow(flags, time_weights, freq_weights):
    """Binary dilation by a separable box (zero outside)."""
    grown = _pass(_pass(flags, time_weights, 0, "constant"), freq_weights, 1, "constant")
    return grown > 0


# Rows a flag can depend on either side (line 2, edge 2 + growth 2, nearness
# of lines 3): blocks overlapping by more give the flags of the whole
OVERLAP = 8
BLOCK_VALUES = 4_000_000  # values flagged at a time (bounds memory)


def flag_rfi(data, factors=DEFAULT_FACTORS, padding="nearest", alone=()):
    """Boolean RFI flags of ``data`` ((time, freq), positive linear power or
    log-scaled digits; gaps are first filled with what is next to them).

    ``padding``: "nearest" repeats the edge samples, so a page's first and
    last samples aren't flagged for lying next to nothing; "constant" pads
    with zeros as ConvRFI does (the same flags as the original).
    ``alone``: the channels in which no narrow line is looked for
    (:func:`channels_alone`).

    Large data is flagged in overlapping blocks of time (the same flags,
    memory for a block at a time)."""
    nt, nf = data.shape
    rows = max(4 * OVERLAP, BLOCK_VALUES // max(nf, 1))
    if nt <= rows + 2 * OVERLAP:
        return _flag_block(data, factors, padding, alone)
    flags = np.zeros((nt, nf), dtype=bool)
    for start in range(0, nt, rows):
        stop = min(start + rows, nt)
        lo, hi = max(0, start - OVERLAP), min(nt, stop + OVERLAP)
        block = _flag_block(data[lo:hi], factors, padding, alone)
        flags[start:stop] = block[start - lo : stop - lo]
    return flags


def _flag_block(data, factors, padding, alone=()):
    x = _filled(data)
    mode = "constant" if padding == "constant" else padding
    a0, a1, a2, a3 = (float(f) for f in factors)

    # Sums over 3 and 5 neighbours, shared by the kernels
    sum3_freq = _pass(x, [1, 1, 1], 1, mode)
    sum3_time = _pass(x, [1, 1, 1], 0, mode)
    sum5_freq = _pass(x, [1] * 5, 1, mode)
    sum5_time = _pass(x, [1] * 5, 0, mode)

    # Lines: a broadband spike (one time sample) and a narrow band (one channel)
    transient = _pass(sum3_freq, [-1, a0, -1], 0, mode) > 0
    narrow = _pass(sum3_time, [-1, a1, -1], 1, mode) > 0
    narrow[:, list(alone)] = False
    flags = _grow(transient, [1], [1, 1, 1]) | _grow(narrow, [1, 1, 1], [1])

    # Edges: a step at earlier/later times or lower/higher channels, where
    # no line was found nearby
    ones5 = [1] * 5
    near = (_grow(transient, ones5, ones5), _grow(narrow, ones5, ones5))
    edge_kernels = (
        (0, [a2, a2, a2, -1, -1], [1, 1, 1, 0, 0]),  # brighter at earlier times
        (0, [-1, -1, a2, a2, a2], [0, 0, 1, 1, 1]),  # later times
        (1, [a3, a3, a3, -1, -1], [1, 1, 1, 0, 0]),  # lower channels
        (1, [-1, -1, a3, a3, a3], [0, 0, 1, 1, 1]),  # higher channels
    )
    for axis, weights, bright in edge_kernels:
        if axis == 0:
            edge = (_pass(sum5_freq, weights, 0, mode) > 0) & ~near[0]
            flags |= _grow(edge, bright, ones5)
        else:
            edge = (_pass(sum5_time, weights, 1, mode) > 0) & ~near[1]
            flags |= _grow(edge, ones5, bright)
    return flags


# ---------------------------------------------------------------------------
# SumThreshold (Offringa et al. 2010, MNRAS 405, 155; as in AOFlagger)
# ---------------------------------------------------------------------------

def _block_background(x, axis, block=16):
    """A smooth background of ``x`` along ``axis``: medians of blocks of
    ``block`` samples, interpolated linearly between the blocks' centres
    (robust to RFI and bursts narrower than a block; far faster than a
    running median)."""
    x = np.moveaxis(x, axis, -1)
    n = x.shape[-1]
    blocks = -(-n // block)
    padded = np.concatenate([x, np.repeat(x[..., -1:], blocks * block - n, axis=-1)], axis=-1)
    medians = np.median(padded.reshape(*x.shape[:-1], blocks, block), axis=-1)
    if blocks == 1:
        return np.moveaxis(np.repeat(medians, n, axis=-1), -1, axis)
    # Linear between the blocks' centres, and beyond the outer ones
    position = (np.arange(n) - (block - 1) / 2) / block
    j = np.clip(np.floor(position).astype(int), 0, blocks - 2)
    frac = position - j
    nxt = j + 1
    background = medians[..., j] * (1 - frac) + medians[..., nxt] * frac
    return np.moveaxis(background, -1, axis)


def _robust_sigma(r):
    sample = r[np.isfinite(r)]
    if sample.size > 1_000_000:
        sample = sample[:: sample.size // 1_000_000]
    if not sample.size:
        return 1.0
    center = np.median(sample)
    mad = np.median(np.abs(sample - center))
    # (no spread: most values equal; then any departure stands out)
    return float(1.4826 * mad) or float(1e-6 * abs(center)) or 1e-12


def _sum_threshold_1d(r, axis, chi1, rho=1.5, windows=(1, 2, 4, 8, 16, 32, 64)):
    """Flags along ``axis`` where runs of 1, 2, 4... samples of ``r`` sum
    above M * chi1 / rho**log2(M) (positive excess only: RFI adds power).
    Samples already flagged count as the threshold in longer runs."""
    r = np.ascontiguousarray(np.moveaxis(np.nan_to_num(r, nan=0.0), axis, -1), dtype=np.float64)
    n = r.shape[-1]
    flags = np.zeros(r.shape, bool)
    for m in windows:
        if m > n:
            break
        chi = chi1 / rho ** np.log2(m)
        v = np.where(flags, chi, r)
        cs = np.cumsum(v, axis=-1)
        sums = cs[..., m - 1 :].copy()  # windows ending at m-1 .. n-1
        sums[..., 1:] -= cs[..., : n - m]
        starts = np.zeros(r.shape, bool)
        starts[..., : n - m + 1] = sums > m * chi  # a window from each start
        # Every sample a flagged window covers: a start among the m before it
        flags |= maximum_filter1d(starts, m, axis=-1, origin=(m - 1) // 2, mode="constant", cval=0)
    return np.moveaxis(flags, -1, axis)


def sum_threshold(data, sensitivity=0.5):
    """SumThreshold flags of ``data`` ((time, freq), positive power) for
    narrowband RFI: on the excess over a background along frequency, in
    which bursts (broadband) are, run along time (lasting lines) and along
    frequency (a few channels). Spikes in time are left to ConvRFI: against
    a background along time, short bursts are excess too. The first
    threshold is 10 (gentle) to 5 (strong) robust sigmas."""
    x = np.asarray(data, np.float32)
    k = 10.0 - 5.0 * min(max(float(sensitivity), 0.0), 1.0)
    with np.errstate(all="ignore"):
        r = np.where((x > 0) & np.isfinite(x), x, np.nan) / _block_background(_filled(x), 1) - 1.0
    chi1 = k * _robust_sigma(r)
    return _sum_threshold_1d(r, 0, chi1) | _sum_threshold_1d(r, 1, chi1)


# ---------------------------------------------------------------------------
# The noise of each pixel (an image of standard deviations, e.g. LOFAR's)
# ---------------------------------------------------------------------------

def noise_flags(data, stddev, sensitivity=0.5):
    """Flags where a pixel's noise isn't what its power implies. The sky's
    (the Sun's too) noise is proportional to its power, std/mean depending
    only on the channel width and integration: about the same in
    neighbouring channels. RFI's often isn't: flagged where std/mean is off
    a smooth curve across the channels (block medians of each channel's)
    by more than 10 (gentle) to 5 (strong) robust deviations, either way;
    a channel off all the time is found too."""
    with np.errstate(all="ignore"):
        q = np.asarray(stddev, np.float32) / np.asarray(data, np.float32)
    q[~np.isfinite(q)] = np.nan
    known = np.isfinite(q).any(axis=0)
    per_channel = np.zeros(len(known), np.float32)
    per_channel[known] = np.nanmedian(q[:, known], axis=0)
    expected = _block_background(_filled(per_channel[None, :]), 1)[0]
    deviation = q - expected
    spread = _robust_sigma(deviation)
    k = 10.0 - 5.0 * min(max(float(sensitivity), 0.0), 1.0)
    with np.errstate(all="ignore"):
        return np.abs(deviation) > k * spread


# ---------------------------------------------------------------------------
# After the detectors
# ---------------------------------------------------------------------------

def fill_gaps(flags, eta=0.2):
    """The scale-invariant rank operator (Offringa et al. 2012, A&A 539,
    A95), along time and frequency: a sample is flagged when, in some
    interval around it, at least 1 - eta of the samples are."""
    if eta <= 0:
        return flags
    out = flags.copy()
    for axis in (0, 1):
        f = np.moveaxis(flags, axis, -1)
        v = np.where(f, eta, eta - 1.0)
        w = np.concatenate([np.zeros(f.shape[:-1] + (1,)), np.cumsum(v, axis=-1)], axis=-1)
        prefix_min = np.minimum.accumulate(w[..., :-1], axis=-1)  # min over W[0..i]
        suffix_max = np.maximum.accumulate(w[..., :0:-1], axis=-1)[..., ::-1]  # max over W[i+1..n]
        # (at least 1 - eta: ties count, whatever the sums' rounding)
        out |= np.moveaxis(suffix_max - prefix_min >= -1e-9, -1, axis)
    return out


def flag_whole(flags, channel_limit=0.5, time_limit=0.5):
    """Whole channels flagged more than ``channel_limit`` of the time, and
    whole times flagged in more than ``time_limit`` of the channels."""
    out = flags.copy()
    if channel_limit < 1:
        out[:, flags.mean(axis=0) > channel_limit] = True
    if time_limit < 1:
        out[flags.mean(axis=1) > time_limit, :] = True
    return out


PATCH = (4, 8)  # samples long and channels wide: no spike and no narrow line is both
FRONT_SHARE = 0.03  # of the channels, with such a patch in them


def patches_of(flags):
    """Where there are long and wide patches of ``flags`` ((time, freq); 1 in the middle of
    one, else 0). Channels flagged throughout don't count."""
    patches = flags.astype(np.uint8)
    patches[:, flags.mean(axis=0) > 0.5] = 0
    for axis, size in enumerate(PATCH):
        patches = minimum_filter1d(patches, size, axis=axis, mode="constant")
    return patches


def of_a_front(patches):
    """Whether these ``patches`` (patches_of) are in more than a few channels, as those of
    a burst's front are."""
    return bool(patches.any(axis=0).mean() > FRONT_SHARE)


def may_take_a_front(flags):
    """Whether part of a burst's front may be among ``flags`` ((time, freq), found
    with the edge kernels), as it rises as steeply as interference comes on: there are
    long and wide patches of them, in more than a few channels.

    Of 80 made-up spectra those with a burst whose front is taken have such patches in
    6% of the channels or more, those with interference alone in 0.5% at most."""
    return of_a_front(patches_of(flags))


# ---------------------------------------------------------------------------
# All of it
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class RfiSettings:
    """What automatic RFI flagging does (hashable: the viewer's cache key)."""

    sensitivity: float = 0.5  # 0 gentle .. 1 strong, for every detector
    convrfi: bool = True  # lines and edges (ConvRFI)
    edges: bool = True  # ConvRFI's edge kernels too
    sumthreshold: bool = False  # SumThreshold (for quiet data: it flags burst fine structure too)
    noise: bool = True  # std/mean, when the file has a noise image
    fill_gaps: float = 0.2  # scale-invariant rank operator's eta (0: off)
    channel_limit: float = 0.5  # flag a whole channel above this share (1: off)
    time_limit: float = 1.0  # flag a whole time above this share (1: off; a
    # burst can cover most channels at once, so off unless asked)
    alone: tuple = ()  # channels without a neighbour to compare with (channels_alone)


def flag_page(data, settings=RfiSettings(), stddev=None):  # noqa: B008 (frozen: safe to share)
    """RFI flags of ``data`` ((time, freq), positive power) by the detectors
    ``settings`` turns on, then filled and widened to whole channels/times;
    none where it has no values. ``stddev``: the page's noise image, if the
    file has one."""
    s = settings.sensitivity
    flags = np.zeros(data.shape, bool)
    if settings.convrfi:
        flags |= flag_rfi(data, factors_for(s, settings.edges), alone=settings.alone)
    if settings.sumthreshold:
        flags |= sum_threshold(data, s)
    if settings.noise and stddev is not None and stddev.shape == data.shape:
        flags |= noise_flags(data, stddev, s)
    flags = fill_gaps(flags, settings.fill_gaps)
    return flag_whole(flags, settings.channel_limit, settings.time_limit) & np.isfinite(data)


def search(data, settings=RfiSettings(), stddev=None):  # noqa: B008
    """(the flags of flag_page, those without its edge kernels, patches_of a burst's
    front that the edge kernels may have taken part of): the last two None if there is
    no such front."""
    flags = flag_page(data, settings, stddev)
    if not (settings.convrfi and settings.edges and may_take_a_front(flags)):
        return flags, None, None
    by_edges = flags
    if settings.sumthreshold or settings.noise and stddev is not None:  # (these find interference in patches too)
        by_edges = flag_page(data, replace(settings, sumthreshold=False, noise=False))
    patches = patches_of(by_edges)
    if not of_a_front(patches):
        return flags, None, None
    return flags, flag_page(data, replace(settings, edges=False), stddev), patches


# ---------------------------------------------------------------------------
# Filling flagged pixels (from good pixels around them, in time and frequency)
# ---------------------------------------------------------------------------

FILL_METHODS = ("median", "gaussian")


def fill_flagged(data, fill, method="median", reach=4, min_good=3, batch=250_000, alone=()):
    """``data`` ((time, freq); NaN where flagged or masked) with the pixels
    ``fill`` replaced from the good (finite) pixels around them in both
    time and frequency:

    "median": the median of the good pixels in a (2r+1) x (2r+1) window,
    r growing from 1 until it holds at least ``min_good`` of them (robust:
    leftover RFI next to a flag doesn't pull it);
    "gaussian": a Gaussian-weighted mean of the good pixels (sigma reach/2),
    normalised by the weight present (normalised convolution, as AOFlagger
    interpolates).

    Pixels farther than ``reach`` from any good pixel stay NaN (a wide
    flagged band isn't invented), as does NaN not in ``fill`` (masks): it is
    never a source either; filled pixels aren't sources. The channels
    ``alone`` (:func:`channels_alone`) are filled from other times only."""
    from scipy.ndimage import distance_transform_edt, gaussian_filter

    out = np.array(data, dtype=np.float32, copy=True)
    good = np.isfinite(out)
    fill = np.asarray(fill, bool) & ~good
    if alone:
        fill = fill.copy()
        for one in (np.s_[:, i : i + 1] for i in alone):
            if fill[one].any():
                out[one] = fill_flagged(data[one], fill[one], method, reach, min_good, batch)
                fill[one] = False
    if not fill.any() or not good.any():
        return out
    near = distance_transform_edt(~good) <= reach
    targets = fill & near
    if method == "gaussian":
        sigma = max(1.0, reach / 2.0)
        weight = gaussian_filter(good.astype(np.float32), sigma, mode="constant")
        total = gaussian_filter(np.where(good, out, 0.0).astype(np.float32), sigma, mode="constant")
        with np.errstate(invalid="ignore", divide="ignore"):
            mean = total / weight
        ok = targets & (weight > 1e-4)
        out[ok] = mean[ok]
        return out

    # Median of the good pixels in a growing window
    ti, fi = np.nonzero(targets)
    padded = np.pad(np.where(good, out, np.nan), reach, mode="constant", constant_values=np.nan)
    for r in range(1, int(reach) + 1):
        if not ti.size:
            break
        dy, dx = np.mgrid[-r : r + 1, -r : r + 1]
        keep = (dy != 0) | (dx != 0)
        dy, dx = dy[keep], dx[keep]
        left = np.zeros(ti.size, bool)
        for b0 in range(0, ti.size, batch):
            t = ti[b0 : b0 + batch, None] + reach + dy
            f = fi[b0 : b0 + batch, None] + reach + dx
            values = padded[t, f]
            enough = np.isfinite(values).sum(axis=1) >= min_good
            if enough.any():
                with np.errstate(all="ignore"):
                    out[ti[b0 : b0 + batch][enough], fi[b0 : b0 + batch][enough]] = np.nanmedian(
                        values[enough], axis=1
                    )
            left[b0 : b0 + batch] = ~enough
        ti, fi = ti[left], fi[left]
    return out
