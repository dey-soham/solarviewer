"""
From the image on screen to what else there is of its time: Solar activity and
Images of the Sun (Helioviewer).
"""

import logging
from datetime import datetime, time

from ..processing.fits_io import is_fits
from ..processing.image_meta import casa_info, fits_header, observation_time, record_time
from ..ui.busy import busy
from ..ui.errors import say_image_needed
from ..ui.messages import not_opened, toast
from ..utils.reasons import why_failed

logger = logging.getLogger(__name__)

HELIOVIEWER_SPAN_S = 30 * 60  # Images of the Sun opens on this much each side of the image's time


class SolarEventsMixin:
    """Solar activity and Images of the Sun, opened on the current image's time.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``current_image_data``, ``imagename``, ``parent``, ``plane_shown``, ``shown_name``,
    ``show_status_message``, ``source_path``
    """

    _own_header = None  # (source_header, with the file that it is of)

    def source_header(self):
        """(FITS header, CASA's record of the coordinates) of the file that the user opened, one
        of them None: as it was when the image was read. By now it may hold another, or be gone."""
        path = self.source_path()
        if self._own_header is None or self._own_header[0] != path:
            header = record = None
            try:
                if is_fits(path):
                    header = fits_header(path)
                else:
                    record = casa_info(path).csys_record
            except Exception as e:
                logger.error(f"The header of {path} could not be read: {why_failed(e)}")
            self._own_header = path, header, record
        return self._own_header[1:]

    def _observation_datetime(self):
        """When the current image was taken, as a datetime, or None: the time
        shown of a cube of times; else from its
        header (as the plot title reads it, so a LASCO date with slashes and a
        separate TIME-OBS count), its CASA coordinate system, or a date in
        its file name; a plain date if the source gives no time."""
        imagename = self.source_path()
        if not imagename:
            return None
        if (time := self.plane_shown().time) is not None:
            return time
        header, record = self.source_header()
        return record_time(record) or observation_time(header, imagename, plain_date=True)

    def show_noaa_events_for_current_image(self):
        """Open Solar activity at the current image's time, and fetch its lists."""
        try:
            if not hasattr(self, "imagename") or not self.imagename:
                say_image_needed(self)
                return

            with busy("Reading the observation date…", self):
                when = self._observation_datetime()

            if when is None:
                choose = "Choose a date…", lambda: self.window().show_noaa_events_viewer()
                toast(self, "The image has no date", "Neither its header nor its name says one.", link=choose, tone="warning")
                return

            # Get main window to store reference
            main_window = self.window()

            # At the image's date and time; fetches the lists if they are not here
            with busy("Opening Solar activity…", self):
                from ..noaa_events.noaa_events_gui import show_noaa_events_viewer

                viewer = show_noaa_events_viewer(self, when)
                if main_window:
                    main_window._noaa_events_viewer = viewer

        except Exception:
            not_opened(self, "Solar activity")

    def radio_field(self):
        """The image's field ``(x1, y1, x2, y2)`` in arcsec, the lowest and
        the highest Solar X and Y of its corners, for a solar
        (helioprojective) image; None for any other, or without a sky frame."""
        from ..core import compare_sync

        data = getattr(self, "current_image_data", None)
        if data is None or compare_sync.frame_kind(self) != "solar":
            return None
        width, height = data.shape[:2]  # (indexed [x, y])
        corners = [
            compare_sync.to_world(self, x, y) for x in (-0.5, width - 0.5) for y in (-0.5, height - 0.5)
        ]
        if None in corners:
            return None
        # (a helioprojective longitude comes in 0 to 360°)
        xs = [((lon + 180) % 360 - 180) * 3600 for lon, _lat in corners]
        ys = [lat * 3600 for _lon, lat in corners]
        return min(xs), min(ys), max(xs), max(ys)

    def open_helioviewer_with_time(self):
        """Open Images of the Sun (Helioviewer) on the image's time: the one
        nearest to it (a movie would be of half an hour each side), the image's
        field boxed and its time marked. It opens without a network too: it says
        itself what did not answer, and still plays the OVRO-LWA movies saved
        before."""

        try:
            with busy("Opening Images of the Sun…", self):
                from ..helioviewer_browser import open_helioviewer

                when = self._observation_datetime()
                if when is not None and not isinstance(when, datetime):
                    when = datetime.combine(when, time())
                if when is None:
                    self.show_status_message("The image has no observation time: Images of the Sun asks for one")
                open_helioviewer(
                    self,
                    at=when,
                    span=HELIOVIEWER_SPAN_S if when is not None else None,
                    fov=self.radio_field(),
                    mark=("Radio image", when) if when is not None else None,
                    mark_tip=self.shown_name(),
                )
        except Exception:
            not_opened(self, "Images of the Sun")
