"""
The example on the start page: images of a burst on the Sun and its dynamic
spectrum, for somebody who has none at hand. **Nothing in it was observed.** It is
computed here, always the same, and its files say so (``TELESCOP``, ``OBJECT`` and
``HISTORY``), and with them the titles of its images.

It is made to be measured, though: what can be read from it is of the size it has in
images of LOFAR. The quiet Sun has a brightness temperature of 0.5 to 0.8 million
kelvin, with a brighter region and a darker one. From above the brighter region a
burst of type III goes out. Such a burst is a beam of fast electrons, here at 0.15 of
the speed of light. It makes the corona shine at twice the plasma frequency, which
falls as the corona gets thinner. So it is seen at 110 MHz first, at 80 and at 60 MHz
seconds later, and each time further from the Sun.
"""

import math
import os
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

import numpy as np

from .plasma import LIGHT_KM_S, R_SUN_KM, emission_height

VERSION = 2  # of what is written: files of another version are written anew
NOISE = 1  # begins the random numbers: every version has the same noise
MADE_UP = "Made-up example"  # what the headers name as the telescope, and the titles say

FREQUENCIES = 60.0, 80.0, 110.0  # MHz: of the images
BEGINS = datetime(2024, 6, 21, 12, 0, 0)  # UTC
COUNT = 24  # images at each frequency, a second apart
SHOWN_FIRST = 110.0, 7  # the frequency, and which of its images: the burst begins there
PIXELS, PIXEL = 176, 30.0  # along a side, and arcsec
RIGHT_ASCENSION, DECLINATION = 90.2907, 23.4345  # degrees (J2000): the Sun's centre then, from LOFAR
SITE = 3825154.0, 460579.3, 5066001.5  # metres from the Earth's centre: LOFAR's core (OBSGEO-X, -Y, -Z)
SUN_RADIUS = 15.73  # arcmin, on that day

CHANNELS, LOWEST, CHANNEL = 200, 40.0, 0.4  # MHz: of the dynamic spectrum
SPECTRUM_BEGINS, SAMPLES, SAMPLE = -60.0, 480, 0.25  # seconds after BEGINS
DISTURBED = {48.2: 9.0, 87.8: 14.0}  # MHz: channels with interference, and how strong it is, in sfu

BOLTZMANN = 1.380649e-23
JANSKY = 1e-26
SFU = 1e4  # Jy

BEAM_AT_80 = 5.5, 4.1  # arcmin: the beam (it is as wide as the wavelength is long)
BEAM_ANGLE = 17.0  # degrees from north to east
SPEED = 0.15 * LIGHT_KM_S / R_SUN_KM  # of the electrons: solar radii a second
WAY_OUT = math.radians(35)  # the direction they take on the sky: from the west to the north
BURST_BEGINS = 6.8  # seconds after BEGINS, at 110 MHz


class Example(NamedTuple):
    """The files of the example."""

    first: str  # the image to begin with
    spectrum: str
    images: int  # how many there are


def example_folder():
    """Where the example is kept: in the user's own folder of SolarViewer."""
    return Path.home() / ".solarviewer" / "example"


def is_of_example(path):
    """Whether the file ``path`` is one of those that make_example() keeps there."""
    return bool(path) and Path(example_folder()) in Path(path).parents


def is_made_up(header):
    """Whether an image with this FITS ``header`` is one of the example, or was made
    of one (converted to Solar X/Y, say, which keeps the telescope's name)."""
    return header is not None and str(header.get("TELESCOP") or "").strip() == MADE_UP


# ------------------------------------------------------------------- the Sun
def height(mhz):
    """How far from the Sun's centre, in solar radii, the burst is emitted at ``mhz``:
    where twice the plasma frequency is that, in Newkirk's corona."""
    return emission_height(mhz, harmonic=2, model="Newkirk")


def burst_flux(mhz, seconds):
    """The burst's flux density in Jy at ``mhz`` and so many ``seconds`` after BEGINS
    (a number or an array): it rises fast and fades slowly, the slower the lower the
    frequency."""
    rise = 2.0 * 80 / mhz
    begins = BURST_BEGINS + (height(mhz) - height(110.0)) / SPEED
    since = np.maximum((np.asarray(seconds, float) - begins) / rise, 0)
    return 4 * SFU * (80 / mhz) ** 1.5 * since**2 * np.exp(2 * (1 - since))


def burst_place(mhz, seconds):
    """Where the burst is seen, in arcmin west and north of the Sun's centre. At one
    frequency it moves out a little as it fades, as the radio waves are scattered."""
    out = height(mhz) * SUN_RADIUS + 0.25 * max(0.0, seconds - BURST_BEGINS)
    return out * math.cos(WAY_OUT), out * math.sin(WAY_OUT)


def _offsets():
    """The pixels' places, in arcmin west and north of the middle."""
    steps = (np.arange(PIXELS) - PIXELS // 2) * PIXEL / 60
    return np.meshgrid(steps, steps)


def _bump(west, north, at, across):
    """A Gaussian of height 1 at ``at``, ``across`` arcmin wide at half its height."""
    return np.exp(-4 * math.log(2) * ((west - at[0]) ** 2 + (north - at[1]) ** 2) / across**2)


def quiet_sun(mhz):
    """The brightness temperature in kelvin of the Sun without the burst, and of its
    brighter region alone, at each pixel."""
    west, north = _offsets()
    apart = np.hypot(west, north) / SUN_RADIUS
    edge = 1.2 * (80 / mhz) ** 0.24  # solar radii: the corona is larger at lower frequencies
    disc = 0.65e6 * (mhz / 80) ** 0.65 / (1 + np.exp((apart - edge) / 0.05))
    disc *= 1 - 0.45 * _bump(west, north, (-3.5, -4.5), 9.0)  # (a coronal hole)
    disc *= 1 + 0.35 * _bump(west, north, (-9.0, 4.0), 6.0)
    brighter = 1.4e6 * (mhz / 80) ** 0.3 * _bump(west, north, (7.5, 5.2), 4.5)
    return disc + brighter, brighter


def in_jansky(kelvin, mhz, steradians):
    """The flux density in Jy of a brightness temperature over a solid angle."""
    wavelength = LIGHT_KM_S * 1e-3 / mhz  # metres
    return 2 * BOLTZMANN * kelvin * steradians / wavelength**2 / JANSKY


def quiet_flux(mhz):
    """The flux density of the whole Sun without the burst, in Jy."""
    return float(in_jansky(quiet_sun(mhz)[0].sum(), mhz, math.radians(PIXEL / 3600) ** 2))


# ---------------------------------------------------------------- the images
def beam(mhz):
    """The beam's longer and shorter width at half its height, in arcmin."""
    return tuple(width * 80 / mhz for width in BEAM_AT_80)


def _width_matrix(longer, shorter):
    """The widths of an ellipse at BEAM_ANGLE as a matrix, west and north: those of two
    that are convolved add up."""
    east, north = math.sin(math.radians(BEAM_ANGLE)), math.cos(math.radians(BEAM_ANGLE))
    along, over = np.array([-east, north]), np.array([north, east])
    return longer**2 * np.outer(along, along) + shorter**2 * np.outer(over, over)


def _ellipse(widths, west, north):
    """A Gaussian of height 1 with the ``widths`` of a matrix, at each pixel."""
    a, b, c = np.linalg.inv(widths)[[0, 0, 1], [0, 1, 1]]
    return np.exp(-4 * math.log(2) * (a * west**2 + 2 * b * west * north + c * north**2))


class _Telescope:
    """What the images at ``mhz`` have in common."""

    def __init__(self, mhz):
        self.mhz = mhz
        self.west, self.north = _offsets()
        self.widths = _width_matrix(*beam(mhz))
        shape = _ellipse(self.widths, self.west, self.north)
        self._blur = np.fft.rfft2(np.fft.ifftshift(shape))
        self.beam_pixels = shape.sum()
        self.steradians = self.beam_pixels * math.radians(PIXEL / 3600) ** 2
        # Noise that went through the beam, to have the noise of one pixel at 1
        self._evened = 1 / math.sqrt((shape**2).sum())
        kelvin, brighter = quiet_sun(mhz)
        self.quiet, self.brighter = (
            in_jansky(self._seen(sky) / self.beam_pixels, mhz, self.steradians) for sky in (kelvin, brighter))

    def _seen(self, sky):
        return np.fft.irfft2(np.fft.rfft2(sky) * self._blur, sky.shape)

    def _noise(self, generator):
        return self._seen(generator.standard_normal(self.quiet.shape)) * self._evened

    def image(self, seconds, generator):
        """Stokes I and V in Jy/beam, so many ``seconds`` after BEGINS."""
        widths = self.widths + np.eye(2) * (7.5 * 80 / self.mhz) ** 2  # (as wide as the burst looks)
        west, north = burst_place(self.mhz, seconds)
        flux = float(burst_flux(self.mhz, seconds)) * math.sqrt(np.linalg.det(self.widths) / np.linalg.det(widths))
        burst = flux * _ellipse(widths, self.west - west, self.north - north)
        total = self.quiet + burst
        polarized = 0.02 * self.brighter + 0.07 * burst
        # (what is bright disturbs the rest of an image: its noise grows with it)
        noise = self.quiet.max() / 110
        total = total + (noise + 0.002 * burst.max()) * self._noise(generator)
        polarized = polarized + (noise + 0.0005 * burst.max()) * self._noise(generator)
        return np.stack([total, polarized])


def _header(mhz, when):
    """The header of an image, as those of LOFAR have it."""
    from astropy.io import fits

    header = fits.Header()
    longer, shorter = beam(mhz)
    header.update(
        BUNIT="JY/BEAM", BMAJ=longer / 60, BMIN=shorter / 60, BPA=BEAM_ANGLE, EQUINOX=2000.0, LONPOLE=180.0,
        BTYPE="Intensity", TELESCOP=MADE_UP, OBSERVER="nobody", OBJECT=f"{MADE_UP} of SolarViewer",
        ORIGIN="SolarViewer",
        CTYPE1="RA---SIN", CRPIX1=PIXELS // 2 + 1.0, CRVAL1=RIGHT_ASCENSION, CDELT1=-PIXEL / 3600, CUNIT1="deg",
        CTYPE2="DEC--SIN", CRPIX2=PIXELS // 2 + 1.0, CRVAL2=DECLINATION, CDELT2=PIXEL / 3600, CUNIT2="deg",
        CTYPE3="FREQ", CRPIX3=1.0, CRVAL3=mhz * 1e6, CDELT3=195312.5, CUNIT3="Hz",
        CTYPE4="STOKES", CRPIX4=1.0, CRVAL4=1.0, CDELT4=3.0, CUNIT4="",
        SPECSYS="TOPOCENT",
    )  # fmt: skip
    header["DATE-OBS"] = when.isoformat(timespec="milliseconds")
    for axis, metres in zip("XYZ", SITE):
        header[f"OBSGEO-{axis}"] = metres
    _say_it_is_made_up(header)
    return header


def _say_it_is_made_up(header):
    header["HISTORY"] = "Made up by SolarViewer, to be tried with: nothing here was observed."
    header["HISTORY"] = "A quiet Sun with a brighter region, and a burst of type III going out."
    header["HISTORY"] = f"Example {VERSION} of SolarViewer (processing/example_data.py)"


def _write(hdus, path):
    """Write ``path`` whole, or not at all."""
    path.parent.mkdir(parents=True, exist_ok=True)
    unfinished = path.with_name(f".{path.name}.{os.getpid()}")
    try:
        hdus.writeto(unfinished, overwrite=True)
        os.replace(unfinished, path)
    finally:
        unfinished.unlink(missing_ok=True)


@lru_cache(maxsize=1)
def one_image():
    """The values of the image to begin with, computed at once and written nowhere: for
    a small picture of what a colormap or a stretch makes of an image."""
    mhz, number = SHOWN_FIRST
    values = _Telescope(mhz).image(float(number), np.random.default_rng(NOISE))[0]
    values.setflags(write=False)  # (the same one is given out each time)
    return values


def _write_images(mhz, folder):
    from astropy.io import fits

    telescope, paths = _Telescope(mhz), []
    generator = np.random.default_rng([NOISE, round(mhz)])
    for number in range(COUNT):
        when = BEGINS + timedelta(seconds=number)
        image = telescope.image(float(number), generator)
        hdu = fits.PrimaryHDU(image[:, None].astype("float32"), _header(mhz, when))
        # In two bytes a value: 1/32,000 of the brightest is far below the noise
        hdu.scale("int16", bscale=float(np.abs(image).max()) / 32000, bzero=0)
        path = folder / f"FREQ_{mhz:06.2f}MHz" / f"Example_TIME_{when:%Y-%m-%dT%H-%M-%S}_FREQ_{mhz:06.2f}MHz.fits"
        _write(hdu, path)
        paths.append(path)
    return paths


# ------------------------------------------------------------- the spectrum
def _write_spectrum(folder):
    """The dynamic spectrum of the same burst, as those of LOFAR are written."""
    from astropy.io import fits

    mhz = LOWEST + CHANNEL * (np.arange(CHANNELS) + 0.5)
    seconds = SPECTRUM_BEGINS + SAMPLE * (np.arange(SAMPLES) + 0.5)
    some = np.linspace(mhz[0], mhz[-1], 9)
    quiet = np.interp(mhz, some, [quiet_flux(each) for each in some])
    flux = (quiet[:, None] + np.array([burst_flux(each, seconds) for each in mhz])) / SFU
    generator = np.random.default_rng([NOISE, 0])
    flux *= 1 + 0.02 * generator.standard_normal(flux.shape)
    for channel, strength in DISTURBED.items():
        nearest = int(np.argmin(np.abs(mhz - channel)))
        flux[nearest] += strength * generator.random(SAMPLES) ** 2
    header = fits.Header()
    header["EXTNAME"], header["BUNIT"] = "DYNAMIC_SPECTRUM", "sfu"
    header["CTYPE1"], header["CTYPE2"] = "FREQ", "TIME"
    for key, at in (("DATE-OBS", 0), ("DATE-END", SAMPLES * SAMPLE)):
        header[key] = (BEGINS + timedelta(seconds=SPECTRUM_BEGINS + at)).isoformat(timespec="milliseconds")
    header["TIMEREF"], header["TELESCOP"], header["OBJECT"] = "bin centre", MADE_UP, f"{MADE_UP} of SolarViewer"
    header["POL"], header["BINWIDTH"] = "I", SAMPLE
    _say_it_is_made_up(header)
    midnight = datetime(1858, 11, 17)  # (from which the days of MJD are counted)
    whens = [BEGINS + timedelta(seconds=float(each)) for each in seconds]
    times = fits.BinTableHDU.from_columns([
        fits.Column("TIME_MJD", "D", "d", array=[(when - midnight) / timedelta(days=1) for when in whens]),
        fits.Column("UTC", "23A", array=[when.isoformat(timespec="milliseconds") for when in whens]),
    ], name="TIME_AXIS")
    channels = fits.BinTableHDU.from_columns([fits.Column("FREQ_MHz", "D", "MHz", array=mhz)], name="FREQ_AXIS")
    path = folder / "dynamic_spectrum" / f"Example_dynamic_spectrum_{BEGINS:%Y-%m-%d}.fits"
    _write(fits.HDUList([fits.PrimaryHDU(flux.T.astype("float32"), header), times, channels]), path)
    return path


# --------------------------------------------------------------- all of it
def make_example(folder=None):
    """The :class:`Example` in ``folder`` (example_folder): made there if it is not,
    in about a second. Other files in it are left alone."""
    folder = Path(folder or example_folder())
    made = folder / f".made-{VERSION}"  # (written last: without it something may be missing)
    names = made.read_text().splitlines() if made.is_file() else []
    if not names or not all((folder / name).is_file() for name in names):
        images = {mhz: _write_images(mhz, folder) for mhz in FREQUENCIES}
        mhz, number = SHOWN_FIRST
        paths = [images[mhz][number], _write_spectrum(folder), *sum(images.values(), [])]
        names = [path.relative_to(folder).as_posix() for path in paths]
        made.write_text("\n".join(names))
    first, spectrum, *images = (str(folder / name) for name in names)
    return Example(first, spectrum, len(images))
