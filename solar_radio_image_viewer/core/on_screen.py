"""
The images on screen, as the main window tells its tools (tool_link): when
each was taken and in what band, so that the dynamic spectrum viewer can show
where in the spectrum they are.
"""

import logging
import os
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
    the "letter" of its pane when there are several. The others of a composite
    follow the image of their pane, each a "layer" of a "colour"."""
    panes = [pane for pane in page.panes if pane.source_path()]
    panes.sort(key=lambda pane: pane is not page.active_pane)
    images = []
    for pane in panes:
        own = _taken(pane)
        if len(panes) > 1:
            own["letter"] = page.letter(pane)
        images += [own, *_layers_beside(pane, own)]
    return images


def _layers_beside(pane, own):
    """The other images of the composite in ``pane``, those that say when and
    at which frequency they were taken; ``own``, of the image that has the
    pane, gets its colour in it."""
    facts, passing = pane.facts_on_screen(), pane.passing
    if facts is None or facts.composite.kind == "polarization":
        return []  # (the last: of one image)
    path, plane = (pane.source_path(), pane.plane) if passing is None else (passing.path, passing.picture.plane)
    layers, shown = [], (os.path.abspath(path), plane)
    for number in facts.shown:
        layer, drawn = facts.composite.layers[number], facts.layers[number]
        if (os.path.abspath(layer.path), layer.plane) == shown:
            own["colour"] = layer.colour
        elif drawn.time is not None and drawn.frequency:
            layers.append({
                "time": drawn.time.isoformat(), "freq_mhz": drawn.frequency / 1e6, "colour": layer.colour, "layer": True,
            })
    return layers


def time_on_screen(pane):
    """When the image on screen in ``pane`` was taken, its own or the one that
    passes: a datetime, a date where the image says no more, or None."""
    if pane.passing is None:
        return pane._observation_datetime()
    picture = pane.passing.picture
    when = picture.planes[picture.plane].time or record_time(picture.csys_record)
    return when or observation_time(picture.header or None, pane.passing.path, plain_date=True)


def _taken(pane):
    header, record, when = None, None, time_on_screen(pane)
    if pane.passing is not None:  # (what its file says came with its picture)
        picture = pane.passing.picture
        header, record, plane = picture.header or None, picture.csys_record, picture.planes[picture.plane]
    else:
        path, plane = pane.source_path(), pane.plane_shown()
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
