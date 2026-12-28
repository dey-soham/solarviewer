"""
Radio Data Downloader Package

Downloads solar radio dynamic spectra and writes them as FITS files for the
Dynamic Spectrum Viewer:
- RSTN spectrographs: Learmonth, San Vito, Palehua, Sagamore Hill, Holloman
- the e-CALLISTO network of spectrometers
- OVRO-LWA (15-85 MHz), read out of its daily file for the time asked
- spacecraft receivers: Wind/WAVES, STEREO/WAVES, Parker Solar Probe
  FIELDS/RFS and Solar Orbiter RPW, from NASA's SPDF

The package includes:
- Core downloader module (radio_data_downloader.py: RSTN, e-CALLISTO and
  the FITS output), ovro_lwa.py and space_radio.py
- The sources as the window offers them, one entry each (sources.py)
- The side of the window "Get data" for them (radio_data_downloader_gui.py)
"""

# Importing these takes a second or more (pandas, scipy), so the package
# itself imports nothing: the viewer's menu reaches launch_gui at once, and it
# can show the wait
_FUNCTIONS = ("download_learmonth", "srs_to_dataframe", "dataframe_to_fits")
_LIBRARIES = ("numpy", "pandas", "scipy.interpolate", "scipy.signal", __name__ + ".radio_data_downloader")

__all__ = [*_FUNCTIONS, "launch_gui"]


def __getattr__(name):
    if name not in _FUNCTIONS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    from importlib import import_module

    return getattr(import_module(__name__ + ".radio_data_downloader"), name)


def launch_gui(parent=None, initial_datetime=None, until=None, source=None):
    """Show "Get data" on its side with the radio spectra (see
    ui.download_window.show_get_data)."""
    from ..ui.download_window import SPECTRA, show_get_data

    return show_get_data(SPECTRA, parent, initial_datetime, until, source)


def load_side(parent):
    """The class of that side, None if its loading is cancelled."""
    from ..ui.download_parts import load_downloader

    gui = load_downloader(parent, "Opening Get data…", _LIBRARIES, __name__ + ".radio_data_downloader_gui")
    return gui and gui.RadioSide
