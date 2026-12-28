"""
Solar Data Downloader

Downloads images from SDO (AIA, HMI), IRIS, SOHO (EIT, LASCO, MDI), GOES
(SUVI) and STEREO (EUVI, COR1, COR2) and prepares them for SolarViewer.

- solar_data_downloader.py: the download and preparation functions
- transfers.py: how the files are fetched
- lasco_calibration.py: LASCO C2/C3 level 0.5 to level 1 (mean solar
  brightness) with NRL's monthly background in a second HDU; also a
  command line, see LASCO_CALIBRATION.md
- secchi_calibration.py: STEREO COR1/COR2 polarizer triplets to total
  brightness in mean solar brightness with the SECCHI team's monthly
  background in a second HDU, EUVI corrected to DN/s; also a command
  line, see SECCHI_CALIBRATION.md
- solar_data_downloader_cli.py: an interactive terminal menu, which python -m
  solar_radio_image_viewer.solar_data_downloader shows without options
- solar_data_downloader_gui.py: the side of the window "Get data" for them
"""

# Importing these takes seconds (sunpy, aiapy), so the package itself imports
# nothing: the viewer's menu reaches launch_gui at once, and it can show the wait
_FUNCTIONS = {
    "calibrate_lasco_file": ("lasco_calibration", "calibrate_file"),
    "calibrate_secchi_files": ("secchi_calibration", "calibrate_files"),
    **{
        name: ("solar_data_downloader", name)
        for name in (
            "download_aia",
            "download_aia_with_fido",
            "download_goes_suvi",
            "download_gong",
            "download_hmi",
            "download_hmi_with_fido",
            "download_iris",
            "download_soho",
            "download_stereo",
            "prepare_files",
        )
    },
}
_LIBRARIES = ("numpy", "astropy.io.fits", "astropy.units", "sunpy", "drms", __name__ + ".solar_data_downloader")

__all__ = [*sorted(_FUNCTIONS), "launch_gui"]


def __getattr__(name):
    if name not in _FUNCTIONS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    from importlib import import_module

    module, function = _FUNCTIONS[name]
    return getattr(import_module(f"{__name__}.{module}"), function)


def launch_gui(parent=None, initial_datetime=None, until=None, source=None):
    """Show "Get data" on its side with the images of the Sun (see
    ui.download_window.show_get_data)."""
    from ..ui.download_window import IMAGES, show_get_data

    return show_get_data(IMAGES, parent, initial_datetime, until, source)


def load_side(parent):
    """The class of that side, None if its loading is cancelled."""
    from ..ui.download_parts import load_downloader

    gui = load_downloader(parent, "Opening Get data…", _LIBRARIES, __name__ + ".solar_data_downloader_gui")
    return gui and gui.SolarSide
