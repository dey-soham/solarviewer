"""
The images on screen, as the main window tells its tools (tool_link): when
each was taken and in what band, so that the dynamic spectrum viewer can show
where in the spectrum they are.
"""

import logging
from datetime import datetime

from ..processing.fits_io import is_fits
from ..processing.image_meta import (
    casa_info,
    channel_width,
    exposure_time,
    fits_header,
    observation_time,
    plane_frequency,
    record_time,
)

logger = logging.getLogger(__name__)


def images_on_screen(page):
    """The images of the tab ``page``, the active pane's first: for each a
    dict of its "time" (UTC, ISO; None when it does not say) and, as far as
    they are known, its "freq_mhz", "bandwidth_mhz" and "exposure_s", with
    the "letter" of its pane when there are several."""
    panes = [pane for pane in page.panes if pane.source_path()]
    panes.sort(key=lambda pane: pane is not page.active_pane)
    images = [_taken(pane) for pane in panes]
    if len(panes) > 1:
        for pane, image in zip(panes, images):
            image["letter"] = page.letter(pane)
    return images


def _taken(pane):
    header = record = None
    if pane.passing is not None:  # (what its file says came with its picture)
        path, picture = pane.passing.path, pane.passing.picture
        header, record, plane = picture.header or None, picture.csys_record, picture.planes[picture.plane]
        when = plane.time or record_time(record) or observation_time(header, path, plain_date=True)
    else:
        path, plane, when = pane.source_path(), pane.plane_shown(), pane._observation_datetime()
        try:
            if is_fits(path):
                header = fits_header(path)
            else:
                record = casa_info(path).csys_record
        except Exception as e:  # (it shows, but its file has gone since)
            logger.debug("No header of the image on screen: %s", e)
    frequency = plane.frequency or plane_frequency(header, record)
    width = channel_width(header, record) if frequency is not None else None
    image = {"time": when.isoformat() if isinstance(when, datetime) else None}  # (a date alone is no time)
    for name, value in (
        ("freq_mhz", frequency and frequency / 1e6),
        ("bandwidth_mhz", width and width / 1e6),
        ("exposure_s", exposure_time(header)),
    ):
        if value:
            image[name] = value
    return image
