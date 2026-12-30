"""The pictures of the README, drawn by SolarViewer itself.

    python resources/pictures.py

makes images of a type III burst over the quiet Sun in a temporary folder
(made up, not observed), opens them in windows that are not seen, and writes
main_window.png and light_curves.png beside this file. Your settings are
neither used nor changed.
"""

import atexit
import os
import shutil
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent


def own_home():
    """A home for this run alone, but for CASA's data: before Qt and
    SolarViewer are imported, and not in their worker processes, which import
    this file, too."""
    home = Path(tempfile.mkdtemp(prefix="solarviewer-pictures-"))
    atexit.register(shutil.rmtree, home, ignore_errors=True)
    folders = dict(XDG_CACHE_HOME=".cache", XDG_CONFIG_HOME=".config", XDG_DATA_HOME=".local/share")
    for name, folder in folders.items():
        (home / folder).mkdir(parents=True)
        os.environ[name] = str(home / folder)
    if (Path.home() / ".casa").exists():
        (home / ".casa").symlink_to(Path.home() / ".casa")
    os.environ["HOME"] = str(home)
    os.environ["PYTHONPATH"] = os.pathsep.join(filter(None, (str(HERE.parent), os.environ.get("PYTHONPATH"))))
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ["QT_SCALE_FACTOR"] = "1.5"  # (sharp on a display with small pixels, too)
    return home


if __name__ == "__main__":
    if sys.platform != "linux":  # (where settings are not in a folder that can be another one)
        sys.exit("The pictures are made on Linux")
    HOME = own_home()
sys.path.insert(0, str(HERE.parent))

import numpy as np
from astropy.io import fits
from astropy.time import Time

START, IMAGES, SHOWN = datetime(2025, 5, 14, 11, 42, 6), 60, 28  # one image a second, and which one is shown
FREQUENCIES = 38.1, 49.6, 64.5, 83.8, 109.0, 141.6, 184.1, 239.3  # MHz
SIZE, PIXEL = 280, 24.0  # of an image: pixels, and arcsec
RADIUS = 950.0  # of the Sun, arcsec
RANDOM = np.random.default_rng(3)


def seen(sky, beam):
    """``sky`` as a telescope with the ``beam`` (its axes in arcsec, its angle in radians) sees it."""
    kx, ky = np.meshgrid(*[np.fft.fftfreq(SIZE, PIXEL)] * 2)
    along, across = ky * np.cos(beam[2]) - kx * np.sin(beam[2]), kx * np.cos(beam[2]) + ky * np.sin(beam[2])
    kept = np.exp(-(np.pi**2) / (4 * np.log(2)) * ((along * beam[0]) ** 2 + (across * beam[1]) ** 2))
    return np.fft.ifft2(np.fft.fft2(sky) * kept).real


def spot(x, y, at, long, wide, angle):
    """A source at ``at``, ``long`` by ``wide`` arcsec, its long axis at ``angle`` degrees from solar west."""
    turn, dx, dy = np.radians(angle), x - at[0], y - at[1]
    along, across = dx * np.cos(turn) + dy * np.sin(turn), dy * np.cos(turn) - dx * np.sin(turn)
    return np.exp(-4 * np.log(2) * ((along / long) ** 2 + (across / wide) ** 2))


def sun_at(mhz, second, x, y):
    """The Sun at ``mhz`` in Jy/beam, ``second`` seconds after the start, and the beam it is seen with."""
    beam = 330 * 109 / mhz, 210 * 109 / mhz, np.radians(24)
    far, edge = np.hypot(x, 1.06 * y) / RADIUS, 1.02 + 0.30 * (109 / mhz) ** 0.6
    sky = (1 + 0.25 * (far / edge) ** 6) / (1 + np.exp((far - edge) / 0.05))
    sky -= 0.30 * spot(x, y, (-160, 600), 800, 420, 20) * (far < edge)  # a coronal hole
    sky += 1.1 * spot(x, y, (520, 210), 260, 200, 0) + 0.7 * spot(x, y, (-520, -280), 330, 220, 0)
    # The burst: the lower the frequency, the later, the longer and the higher up a bent field line
    lower = ((239.3 / mhz) ** 0.9 - 1) / ((239.3 / 38.1) ** 0.9 - 1)
    ago, lasts = second - 13 - 20 * lower, 1.8 + 3.9 * (38.1 / mhz) ** 0.8
    light = np.exp(-ago / lasts) if ago > 0 else np.exp(-0.5 * (ago / (0.45 * lasts)) ** 2)
    height = 1.05 + 1.25 * (38.1 / mhz) ** 0.75
    lean = np.radians(16 + 17 * (height - 1.05))
    at = RADIUS * height * np.cos(lean), RADIUS * height * np.sin(lean)
    sky += 26 * (109 / mhz) ** 1.1 * light * spot(x, y, at, 420 * (109 / mhz) ** 0.45, 240, 35)
    noise = seen(RANDOM.normal(size=(SIZE, SIZE)), (beam[0] / 1.4, beam[1] / 1.4, beam[2]))
    return 240 * (mhz / 109) ** 1.3 * (seen(sky, beam) + 0.012 * noise / noise.std()), beam


def write_images(folder):
    """A folder of images for each frequency."""
    from sunpy.coordinates.sun import P

    from solar_radio_image_viewer.coordinates.observer import radec_of, solar_axes

    north, east = (np.mgrid[0:SIZE, 0:SIZE] - (SIZE - 1) / 2) * PIXEL  # of the Sun's centre
    east = -east
    for second in range(IMAGES):
        when = START + timedelta(seconds=second)
        (ra, dec), turn = radec_of(solar_axes(None, Time(when))[0]), P(when).to_value("rad")
        x, y = north * np.sin(turn) - east * np.cos(turn), east * np.sin(turn) + north * np.cos(turn)
        for mhz in FREQUENCIES:
            pixels, beam = sun_at(mhz, second, x, y)
            header = fits.Header({
                "BUNIT": "JY/BEAM", "BMAJ": beam[0] / 3600, "BMIN": beam[1] / 3600, "BPA": 24.0, "EQUINOX": 2000.0,
                "CTYPE1": "RA---SIN", "CRPIX1": (SIZE + 1) / 2, "CRVAL1": ra, "CDELT1": -PIXEL / 3600,
                "CTYPE2": "DEC--SIN", "CRPIX2": (SIZE + 1) / 2, "CRVAL2": dec, "CDELT2": PIXEL / 3600,
                "CTYPE3": "FREQ", "CRPIX3": 1.0, "CRVAL3": mhz * 1e6, "CDELT3": 2e5, "CUNIT3": "Hz",
                "CTYPE4": "STOKES", "CRPIX4": 1.0, "CRVAL4": 1.0, "CDELT4": 1.0, "CUNIT1": "deg", "CUNIT2": "deg",
                "DATE-OBS": f"{when:%Y-%m-%dT%H:%M:%S}", "ORIGIN": "Simulated",
                "OBSGEO-X": 3826577.5, "OBSGEO-Y": 461022.6, "OBSGEO-Z": 5064892.5,
            })
            place = folder / f"{mhz}MHz"
            place.mkdir(parents=True, exist_ok=True)
            fits.writeto(place / f"sun_{when:%Y%m%d_%H%M%S}_{mhz}MHz.fits", np.float32(pixels[None, None]), header)


def wait(for_seconds=1.0, until=lambda: True):
    """Let the application work until it has been still, and ``until`` so, for ``for_seconds``."""
    from PyQt5.QtTest import QTest

    from solar_radio_image_viewer.ui.busy import is_busy

    end, still_since = time.monotonic() + 120, time.monotonic()
    while time.monotonic() - still_since < for_seconds:
        QTest.qWait(50)
        if is_busy() or not until():
            still_since = time.monotonic()
        if time.monotonic() > end:
            sys.exit("The application did not come to rest")


def save(window, name):
    path = HERE / name
    window.grab().save(str(path))
    print(f"{path}: {path.stat().st_size / 1e3:.0f} kB")


def draw(folder):
    """Both pictures, of the images in ``folder``."""
    from solar_radio_image_viewer.ui.app import create_app
    from solar_radio_image_viewer.viewer import CheckUpdateThread, SolarRadioImageViewerApp

    app = create_app(theme="dark", argv=["solarviewer"])
    CheckUpdateThread.run = lambda self: None  # (nothing is asked for here)
    window = SolarRadioImageViewerApp(str(sorted((folder / "109.0MHz").iterdir())[SHOWN]))
    window.setMinimumSize(1280, 800)  # (more than the screen that is not there has)
    window.show()
    window.open_start_image()
    wait()
    pane = window.tab_widget.currentWidget()
    pane.show_view("solar", None)
    wait()
    pane.show_solar_disk_checkbox.setChecked(True)
    pane.make_composite("frequencies")
    wait(3, until=lambda: pane.shown_composite() is not None)
    window.statusBar().clearMessage()
    save(window, "main_window.png")

    # The light curves of a region over all of the burst's places
    middle = (pane.current_image_data.shape[0] - 1) / 2
    pane.add_region("rect", tuple(round(middle + arcsec / PIXEL) for arcsec in (900, 380, 2150, 1900)))
    window.show_time_series()
    [series] = [one for one in app.topLevelWidgets() if type(one).__name__ == "TimeSeriesWindow"]
    series.setMinimumSize(1100, 700)
    done = lambda: not (series.model.measurer.reading or series.model.measurer.measuring)  # noqa: E731
    wait(until=done)
    series.model.take_beside()
    wait(3, until=done)
    save(series, "light_curves.png")


if __name__ == "__main__":
    write_images(HOME / "burst")
    draw(HOME / "burst")
    # Its worker processes end with it (and nothing else is left to be done)
    sys.stdout.flush()
    import psutil

    for worker in psutil.Process().children(recursive=True):
        worker.kill()
    shutil.rmtree(HOME, ignore_errors=True)
    os._exit(0)
