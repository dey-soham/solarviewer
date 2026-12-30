"""
The inspector's page Info: where the image is, what its file says of it, and the
Sun at its time.
"""

import logging
import math
import os
from datetime import datetime
from typing import NamedTuple

from PyQt5 import sip
from PyQt5.QtCore import QEvent, Qt, QTimer, pyqtSignal
from PyQt5.QtWidgets import QApplication, QHBoxLayout, QLabel, QPushButton

from ..dialogs.form import readable_number
from ..processing.image_meta import channel_width, exposure_time, header_of_record, header_time, utc_time
from ..processing.maps import beam_shape
from ..processing.sky_view import in_sixtieths
from ..processing.sun_of_image import ask_for_the_sun, sun_of
from ..shape_annotations import pixel_scales_deg
from ..ui.controls import Section
from ..ui.icons import add_icon
from ..ui.open_image import path_from_text
from ..ui.saving import show_in_folder, told_path
from ..ui.styles import SPACE_S
from ..ui.value_rows import NONE, ValueRows, names_width
from ..ui.widgets import PathEdit, link_button
from ..utils.reasons import why_failed
from .header import clock_text, day_text
from .panels import without_image

logger = logging.getLogger(__name__)

LIGHT_M_S = 299792458.0
# What is said of an image, where its file says it: {name: about it}
OF_THE_IMAGE = {
    "Telescope": "Who took the image, and with what",
    "Date": "The day the image was taken, in UTC",
    "Time": "When the image was taken, as its title and the strip under it have it",
    "Mid-exposure": "The middle of the exposure",
    "End": "The end of the exposure",
    "Exposure": "How long the light of the image was gathered",
    "Frequency": "The radio frequency the image is made at",
    "Bandwidth": "How wide in frequency is what the image is made of",
    "Wavelength": "Of the light the image is made in",
    "Stokes": "The polarization shown, and those the file has",
    "Unit": "What the values of the image are in",
    "Pixels": "Its width and its height",
    "Field": "What the image shows of the sky, its width and its height",
    "Pixel size": "What a pixel shows of the sky",
    "Beam": "The sharpness of the image: the width at half height that a point has in it, along and across, "
            "and the angle of the long side, from the north of the image through east. Smaller details cannot be told apart",
}
OF_THE_SUN = {
    "Centre": "Where the middle of the Sun is",
    "Distance": "How far the telescope was from the Sun. The Earth is 1 au away on average",
    "Radius": "The apparent radius of the Sun: the size of the solar disk on the image",
    "P": "How far the Sun's north pole is turned from celestial north, through east",
    "B0": "The heliographic latitude of the middle of the disk: how far the Sun's north pole is tilted towards us",
    "L0": "The heliographic (Carrington) longitude of the middle of the disk",
}
SUN_NAMES = {"P": "North pole angle P", "B0": "Centre latitude B0", "L0": "Centre longitude L0"}
NAMES = [*OF_THE_IMAGE, *(SUN_NAMES.get(name, name) for name in OF_THE_SUN)]
VIEWS = {"solar": "Solar XY", "radec": "RA/Dec", "k": "K", "jy": "Jy/beam"}
MADE_OF = {"solar": "radec", "radec": "solar", "k": "jy", "jy": "k"}  # what an image is converted to them from
REST_MS = 150  # the Sun is asked for once an image has been there for so long
LATE_MS = 400  # then what is said of the one before is greyed until it is there, and the heading says why


class Fact(NamedTuple):
    """One thing said of an image: a text with its unit, what a click on it
    copies (the text, if not given), and its tooltip."""

    text: str
    unit: str = ""
    taken: str = ""
    about: str = ""


def clock_of(when):
    """The time of the day of ``when`` as fine as it is, "13:26:41.7"."""
    return f"{when:%H:%M:%S.%f}"[:-3].rstrip("0").rstrip(".")


def moment(when):
    """The Fact of a time of the day."""
    return Fact(clock_of(when), "UTC", f"{when:%Y-%m-%d}T{clock_of(when)}")


def scaled(value, *steps):
    """The Fact of ``value`` in the first unit of ``steps``, (its size, its name),
    that it is at least one of, or the last."""
    size, unit = next((step for step in steps if abs(value) >= step[0]), steps[-1])
    return Fact(readable_number(value / size, 4), unit, f"{value / size:.9g}")


def sky_place(ra, dec, system="J2000"):
    """Where that is, in degrees, as the page Measure has a place, and in plain
    characters with the ``system``; ("", "") for None."""
    if ra is None:
        return "", ""
    text = f"{in_sixtieths(ra % 360 / 15, 1, 'hms')} {'−' if dec < 0 else ''}{in_sixtieths(abs(dec), 0, '°′″')}"
    return text, f"{system} {text.replace('−', '-').translate(str.maketrans('°′″', 'dms'))}"


def across(*angles):
    """The Fact of two ``angles`` in arcsec, "4.889° × 4.889°"."""
    found = [scaled(angle, (3600, "°"), (60, "′"), (1, "″")) for angle in angles]
    return Fact(" × ".join(f"{fact.text}{fact.unit}" for fact in found),
                taken=" x ".join(f"{angle:.9g}" for angle in angles) + " arcsec")


class _LaterOn(Section):
    """A section that is made and filled when it is seen, in few of the panes:
    ``refresh()`` calls ``_fill()`` now, or once the page is shown. ``_make()``
    is called before the first time."""

    table = None  # (until it is made)
    _late = False

    def refresh(self):
        self._late = not self.isVisible()
        if self._late:
            return
        if self.table is None:
            self._make()
        self._fill()
        QApplication.sendPostedEvents(None, QEvent.LayoutRequest)  # (it is where it belongs before it is painted)

    def showEvent(self, event):
        super().showEvent(event)
        if self._late:
            self.refresh()


class ImageFacts(_LaterOn):
    """What the file of the image of ``pane`` says of it."""

    def __init__(self, pane, values_at):
        super().__init__("Image")
        self._pane, self._values_at = pane, values_at

    def _make(self):
        pane = self._pane
        self.what_label = QLabel()  # of a cube, a difference, an image that was converted
        self.what_label.setObjectName("Hint")
        self.what_label.setWordWrap(True)
        self.table = ValueRows({name: name for name in OF_THE_IMAGE}, OF_THE_IMAGE, values_at=self._values_at)
        self.table.setAccessibleName("What the file says of the image")
        header = link_button("All header entries…", lambda: pane.window().show_metadata(), flush=True)
        header.setToolTip("The whole header of the file, to be searched and copied, and what it says in plain words (Ctrl+M)")
        self.body.addWidget(self.what_label)
        self.body.addWidget(self.table)
        self.body.addWidget(header, 0, Qt.AlignLeft)
        for part in (self.table, header):
            part.show()  # (now: what comes to a page that is seen already is shown a little later)

    def _fill(self):
        pane = self._pane
        said = [pane.plane_shown().label, pane.difference_title(), pane.conversion_in_words()]
        self.what_label.setText("\n".join(filter(None, said)))
        self.what_label.setVisible(any(said))
        found = pane.image_facts()
        for name, fact in found.items():
            self.table.say(name, *fact)
        self.table.show_only(found)


class SunFacts(_LaterOn):
    """The Sun at the time of the image of ``pane``, and what else there is of
    that time."""

    _found = pyqtSignal(object, object)  # what was asked for, the future that has it

    def __init__(self, pane, values_at):
        super().__init__("The Sun at this time")
        self._pane, self._values_at = pane, values_at
        self._asked = None  # (path, time, whether that is a day) of the numbers shown or on their way
        self._rest = QTimer(self)
        self._rest.setSingleShot(True)
        self._rest.setInterval(REST_MS)
        self._rest.timeout.connect(self._ask)
        self._is_late = QTimer(self)
        self._is_late.setSingleShot(True)
        self._is_late.setInterval(LATE_MS)
        self._is_late.timeout.connect(self._say_late)
        self._found.connect(self._take)

    def _make(self):
        """(Over the links to what else there is of that time.)"""
        self.why_not = QLabel()
        self.why_not.setObjectName("Hint")
        self.why_not.setWordWrap(True)
        names = {name: SUN_NAMES.get(name, name) for name in OF_THE_SUN}
        self.table = ValueRows(names, OF_THE_SUN, values_at=self._values_at)
        self.table.setAccessibleName("The Sun at the time of the image")
        self.table.expect()
        for place, part in enumerate((self.why_not, self.table)):
            self.body.insertWidget(place, part)

    def _fill(self):
        when = self._pane.current_image_data is not None and self._pane._observation_datetime()
        self.why_not.setVisible(not when)
        self.table.setVisible(bool(when))
        if not when:
            self._asked = None
            self._end_wait()
            unread = self._pane.current_image_data is not None and header_time(self._pane._cached_fits_header or {}) is not None
            self.why_not.setText("The date in the file cannot be read" if unread else "The file does not say when the image was taken")
            return
        if self._asked is None:  # (this one is waited for)
            self._ask()
        else:
            self._rest.start()

    def _say_late(self):
        """(sunpy is still being loaded, or CASA is asked where the telescope was.)"""
        self.table.setEnabled(False)
        self.set_aside("Being worked out")

    def _end_wait(self):
        self._is_late.stop()
        self.set_aside("")
        self.table.setEnabled(True)

    def _ask(self):
        """Have it worked out. (The same may have been asked before: it is then there at
        once, unless the file is another by now.)"""
        when = self._pane._observation_datetime()
        if when is None or not self.isVisible():
            self._late = True
            return
        day_alone = not isinstance(when, datetime)
        asked = self._pane.source_path(), datetime(when.year, when.month, when.day) if day_alone else when, day_alone
        self._asked = asked
        self._is_late.start()
        try:
            job = ask_for_the_sun(sun_of, *asked)
        except Exception as e:  # (the window is being closed)
            logger.info("The Sun was not asked for: %s", e)
            return
        job.add_done_callback(lambda done: None if sip.isdeleted(self) else self._found.emit(asked, done))

    def _take(self, asked, done):
        if asked != self._asked:
            return  # (another image is there by now)
        self._end_wait()
        try:
            sun = done.result()
        except Exception as e:
            logger.warning("Where the Sun was could not be worked out: %s", e)
            self._asked = None
            self.table.hide()
            self.why_not.setText("Where the Sun was then could not be worked out")
            self.why_not.show()
            return
        self.why_not.hide()
        self.table.show()
        # (its place is that of the picture, as under the pointer and in the fields of a region: in Solar XY
        # that of its file, but of one whose RA/Dec are of another year, which are lost there, that of J2000)
        ra, dec, system = sun.own_ra, sun.own_dec, sun.own_system
        if self._pane._is_already_hpc() and system not in ("", "J2000", "ICRS"):
            ra, dec, system = sun.ra, sun.dec, "J2000"
        place = sky_place(ra, dec, system)
        seen = f"As {sun.seen_from} saw it" if sun.seen_from else "As seen from the middle of the Earth"
        if ra is not None and max(abs(ra - sun.ra), abs(dec - sun.dec)) > 1e-7:
            seen = f"Where this image has it. {seen}, it was at {sky_place(sun.ra, sun.dec)[0]} (J2000)"
        degrees = ".0f" if asked[2] else ".2f"  # (in a day P goes by a third of a degree)
        year = f" ({system})" * (system not in ("", "J2000", "ICRS"))
        self.table.say("Centre", f"{place[0]}{year if place[0] else ''}", taken=place[1], about=seen)
        self.table.say("Distance", f"{sun.distance:.4f}", "au", f"{sun.distance:.9g}")
        self.table.say("Radius", f"{sun.radius:.1f}", "″", f"{sun.radius:.7g}")
        for name, angle in (("P", sun.p), ("B0", sun.b0), ("L0", sun.l0)):
            self.table.say(name, "" if angle is None else f"{angle:{degrees}}", "°", "" if angle is None else f"{angle:.7g}")
        self.table.show_only([name for name in OF_THE_SUN if self.table.text(name) != NONE])


class InfoPageMixin:
    """Builds the page Info of a pane, and says what is known of its image.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_available_stokes``, ``_blank_page``, ``_cached_csys_record``, ``_cached_fits_flag``, ``_cached_fits_header``,
    ``converted_to``, ``current_image_data``, ``current_wcs``, ``difference_title``, ``_full_image_shape``,
    ``image_frequency``, ``image_kind``, ``imagename``, ``native_view``, ``_observation_datetime``,
    ``open_helioviewer_with_time``, ``open_path``, ``open_server_place``, ``plane_shown``, ``psf``,
    ``_refresh_metadata_cache``, ``reload_image``, ``select_file_or_directory``, ``_server_image``, ``show_noaa_events_for_current_image``,
    ``show_status_message``, ``source_header``, ``source_path``, ``stokes_combo``, ``value_unit``, ``window``
    """

    def _info_page(self):
        page, layout = self._blank_page("Info")
        self.info_of_label = QLabel()  # (beside a composite: core/composite_layers.py)
        self.info_of_label.setObjectName("Hint")
        self.info_of_label.setWordWrap(True)
        self.info_of_label.hide()
        values_at = names_width(NAMES)
        self.image_facts_block, self.sun_facts_block = ImageFacts(self, values_at), SunFacts(self, values_at)
        self._add_links_of_the_time(self.sun_facts_block.body)
        for part in (self.info_of_label, self._file_block(), self.image_facts_block, self.sun_facts_block):
            layout.addWidget(part)
        layout.addStretch()
        return page

    def _file_block(self):
        """The file: typed or pasted and entered, or chosen with the icon."""
        block = Section("File")
        self.dir_entry = PathEdit()
        self.dir_entry.setPlaceholderText("FITS file or CASA image")
        self.dir_entry.setAccessibleName("Image shown")
        self.dir_entry.setToolTip(
            "The image shown. Type or paste a path and press Enter, or click "
            "the icon to choose one (Ctrl+O)"
        )
        self.dir_entry.setClearButtonEnabled(False)
        # (once the key is done with: it goes on to the window, which has the image
        # drawn anew if that has the keyboard by then)
        self.dir_entry.returnPressed.connect(self._open_entered_path, Qt.QueuedConnection)
        self.browse_action = add_icon(self.dir_entry, "folder-open", "Open an image")
        self.browse_action.setToolTip("Open a FITS file or CASA image (Ctrl+O)")
        self.browse_action.triggered.connect(self.select_file_or_directory)
        block.body.addWidget(self.dir_entry)
        self.folder_button = QPushButton("Show in folder")
        self.folder_button.clicked.connect(lambda: show_in_folder(self.source_path()))
        # Changes of how it is shown apply as they are made; this reads the image
        # again, which is rarely needed
        self.plot_button = QPushButton("Read again")
        self.plot_button.setToolTip(
            "Read the image again from disk. One on a server is fetched again if it has changed there"
        )
        self.plot_button.clicked.connect(self.reload_image)
        row = QHBoxLayout()
        row.setSpacing(SPACE_S)
        for button in (self.folder_button, self.plot_button):
            button.setAutoDefault(False)
            row.addWidget(button)
        row.addStretch()
        block.body.addLayout(row)
        return block

    def _add_links_of_the_time(self, layout):
        """What there is elsewhere of the time of the image, in windows of its own."""
        self.noaa_events_btn = link_button("Solar activity", self.show_noaa_events_for_current_image, flush=True)
        self.helioviewer_btn = link_button("Images of the Sun (Helioviewer)", self.open_helioviewer_with_time, flush=True)
        self.get_data_btn = link_button(
            "Download images of this time…", lambda: self.window().launch_data_downloader_gui(), flush=True
        )
        for button in (self.noaa_events_btn, self.helioviewer_btn, self.get_data_btn):
            button.setEnabled(False)  # until an image is loaded
            layout.addWidget(button, 0, Qt.AlignLeft)

    def show_info_context(self, time):
        """What the page says of the image shown, at ``time``."""
        loaded = self.current_image_data is not None
        if not loaded:
            for button in (self.noaa_events_btn, self.helioviewer_btn):
                button.setEnabled(False)  # (loading an image enables them)
        self.get_data_btn.setEnabled(loaded)
        clock = clock_text(time)[:5]
        when = f" around {clock} UTC" if clock else "" if loaded else " around the time of an image, once one is open"
        self.noaa_events_btn.setToolTip(f"Flares, coronal mass ejections, active regions and X-rays{when}")
        self.helioviewer_btn.setToolTip(
            f"Images of SDO, SOHO, STEREO and others from Helioviewer{when}" + ", with a box where this one is" * loaded
        )
        self.get_data_btn.setToolTip(f"Images of SDO, SOHO, STEREO and others{when}, as files to be opened with this one")
        folder = "Open the folder that the image is in, with the file manager"
        here = self._server_image is None
        if not here:
            folder = "The image is on a server: the path over this says where"
        self.folder_button.setEnabled(loaded and here)
        self.folder_button.setToolTip(folder if loaded else without_image(folder))
        for block in (self.image_facts_block, self.sun_facts_block):
            block.setVisible(loaded)
            block.refresh()

    # ----------------------------------------------- what is known of the image
    def conversion_in_words(self):
        """"Converted to Solar XY and K: the file is in RA/Dec and Jy/beam", or ""."""
        views = [(VIEWS[to], VIEWS[MADE_OF[to]]) for to in self.converted_to() if to]
        to, own = (" and ".join(words) for words in zip(*views)) if views else ("", "")
        return f"Converted to {to}: the file is in {own}" if views else ""

    def image_facts(self):
        """{name of OF_THE_IMAGE: its Fact}, of those that the file says."""
        self._refresh_metadata_cache()
        record = self._cached_csys_record
        header = (self._cached_fits_header or {}) if self._cached_fits_flag else header_of_record(record)
        found = {}
        names = [str(header.get(key) or "").strip() for key in ("TELESCOP", "INSTRUME", "DETECTOR")]
        names = [name for name in dict.fromkeys(names) if name and name.upper() not in ("UNKNOWN", "NONE", "N/A")]
        if names:
            found["Telescope"] = Fact(", ".join(names))
        when = self._observation_datetime()
        if when is not None:
            found["Date"] = Fact(day_text(f"{when:%Y-%m-%d}"), taken=f"{when:%Y-%m-%d}")
        if isinstance(when, datetime):
            found["Time"] = moment(when)
            for name, keys in (("Mid-exposure", ("T_OBS", "DATE-AVG", "DATE-MID")), ("End", ("DATE-END", "DATE_END"))):
                other = _time_at(header, keys)
                if other is not None and other > when:
                    found[name] = moment(other)
        exposure = exposure_time(header)
        if exposure:
            found["Exposure"] = Fact(readable_number(exposure, 4), "s", f"{exposure:.9g}")
        found.update(self._spectral_facts(header, record))
        found.update(self._stokes_fact())
        unit = self.value_unit()
        if unit:
            found["Unit"] = Fact(unit)
        shape = self._full_image_shape[:2]
        found["Pixels"] = Fact(" × ".join(f"{size:,}" for size in shape), taken=" x ".join(map(str, shape)))
        if self.current_wcs is not None:
            found.update(self._sky_facts(shape))
        beam = beam_shape(self.psf) if self.psf else None
        if beam is not None:
            major, minor, angle = beam
            size = across(major, minor)
            found["Beam"] = Fact(f"{size.text}, {angle:.1f}°", taken=f"{major:.7g} x {minor:.7g} arcsec, {angle:.5g} deg")
        return found

    def _spectral_facts(self, header, record):
        frequency = self.image_frequency()
        if frequency is not None:
            width, wavelength = channel_width(header, record) or self._own_width(), LIGHT_M_S / (frequency * 1e6)
            yield "Frequency", Fact(f"{frequency:,.2f}", "MHz", f"{frequency:.9g}")
            if width:
                yield "Bandwidth", scaled(width, (1e9, "GHz"), (1e6, "MHz"), (1e3, "kHz"), (1, "Hz"))
            yield "Wavelength", scaled(wavelength, (1, "m"), (1e-2, "cm"), (1e-3, "mm"))
            return
        length = light_of(header)
        if length is not None:
            yield "Wavelength", Fact(f"{length:,.6g}", "Å", f"{length:.9g}")

    def _own_width(self):
        """The width of the channel as the file has it, for an image converted
        to other coordinates: it is not told there."""
        header, _record = self.source_header()
        return channel_width(header) if header is not None and self.source_path() != self.imagename else None

    def _stokes_fact(self):
        """(An image of light has none to speak of.)"""
        shown, there = self.stokes_combo.currentText(), self._available_stokes or []
        if shown and (len(there) > 1 or self.image_kind() == "radio"):
            yield "Stokes", Fact(f"{shown} (of {', '.join(there)})" if len(there) > 1 else shown, taken=shown)

    def _sky_facts(self, shape):
        try:
            steps = [abs(step) * 3600 for step in pixel_scales_deg(self.current_wcs)]
        except Exception as e:
            logger.info("The size of the pixels is not known: %s", e)
            return
        if not all(math.isfinite(step) and step > 0 for step in steps):
            return
        yield "Field", across(*(step * size for step, size in zip(steps, shape)))
        texts = [f"{readable_number(step, 4)}″" for step in steps]
        taken = " x ".join(f"{step:.7g}" for step in steps) + " arcsec"
        yield "Pixel size", Fact(" × ".join(dict.fromkeys(texts)), taken=taken)

    def _open_entered_path(self):
        """Open the path typed or pasted into the file field."""
        path = path_from_text(self.dir_entry.text())
        if not path:
            return
        opened = False
        try:
            os.stat(path)
        except (OSError, ValueError) as e:
            if self.open_server_place(path):
                return
            closed = isinstance(e, PermissionError)  # (the folder it is in)
            self.show_status_message(f"{told_path(path)} could not be opened: {why_failed(e)}" if closed else f"There is no {told_path(path)}")
        else:
            opened = self.open_path(os.path.abspath(path), chosen=True)
        if sip.isdeleted(self) or path_from_text(self.dir_entry.text()) != path:
            return  # (a session took its place, or the image shown is named again)
        if opened is False:
            self.dir_entry.refuse()
        elif self.current_image_data is not None:
            self.dir_entry.restore()  # (a spectrum has a window of its own, or it was cancelled)


def _time_at(header, keys):
    """The time in the first of ``keys`` that ``header`` has one in, a datetime
    in UTC, or None."""
    for key in keys:
        when = utc_time(header_time({"DATE-OBS": header.get(key), "TIMESYS": header.get("TIMESYS")}))
        if when is not None:
            return when
    return None


def light_of(header):
    """The wavelength of light that ``header`` gives, in Å, or None: in that
    unit unless it says another."""
    from astropy import units as u

    try:
        length = float(header.get("WAVELNTH") or 0)
        if not (math.isfinite(length) and length > 0):
            return None
        return length * u.Unit(str(header.get("WAVEUNIT") or "angstrom").strip()).to(u.angstrom)
    except (TypeError, ValueError):
        return None
