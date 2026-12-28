"""
Spectra that came as data, written as the files that the window "Dynamic
spectrum" reads: a day of Learmonth's, from the levels of its station, and a
burst as one station of e-CALLISTO saw it.
"""

import logging
import os
from datetime import datetime, time, timedelta

import numpy as np
from PyQt5.QtCore import pyqtSignal

from ..utils.reasons import why_failed
from .workers import StoppableThread

logger = logging.getLogger(__name__)

LEARMONTH_STEPS = (  # what clean_rstn does, in the words of the downloader's own files
    "Processing: known bad channels filled from those beside them, channels from 174.5 MHz up blank, "
    "calibration periods blank"
)


def learmonth_file(paths, day, folder):
    """The records of ``day`` from the station's files ``paths``, of which each
    holds one of its days, cleaned as the downloader does: the path of the FITS
    file in ``folder``."""
    from ..radio_data_downloader.radio_data_downloader import clean_rstn, read_srs, rstn_output_name, write_spectrum

    begin = datetime.combine(day, time())
    end = begin + timedelta(days=1, seconds=-1)
    times, levels = [], []
    for path in paths:
        when, freqs, seen = clean_rstn(*read_srs(path))
        inside = (when >= np.datetime64(begin, "s")) & (when <= np.datetime64(end, "s"))
        times.append(when[inside])
        levels.append(seen[inside])
    times, places = np.unique(np.concatenate(times), return_index=True)
    names = ", ".join(os.path.basename(path) for path in paths)
    return write_spectrum(
        os.path.join(folder, rstn_output_name("Learmonth", begin, end)), np.concatenate(levels)[places], times, freqs,
        "Learmonth", "Learmonth Spectrograph",
        [f"Source: RSTN Learmonth Solar Radio Spectrograph ({names})", LEARMONTH_STEPS],
    )


def callisto_file(station, focus, times, freqs, data, names, folder):
    """A burst as ``station`` saw it, in the digits of its files ``names``: the
    path of the FITS file in ``folder``, which is as the downloader writes one."""
    from ..radio_data_downloader.radio_data_downloader import _ecallisto_write

    return _ecallisto_write(folder, station, focus, times, freqs, data, False, names)


class SpectrumFile(StoppableThread):
    """``write()`` makes the file, which takes seconds, and returns its path."""

    ready = pyqtSignal(str)
    failed = pyqtSignal(str)

    def __init__(self, write):
        super().__init__()
        self._write = write

    def run(self):
        try:
            self.ready.emit(self._write())
        except Exception as e:  # out of a thread it would take the application along
            logger.exception("Could not write a spectrum file")
            self.failed.emit(why_failed(e, writing=True))
