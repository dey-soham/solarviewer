#!/usr/bin/env python3
"""
The archives behind the window Solar activity: what the Sun and the space around the Earth
did on a day.

- ``active_regions``: NOAA's active regions
- ``realtime_data``: the Kp index and the F10.7 flux
- ``cme_alerts``: coronal mass ejections, of NASA's DONKI
- ``day_records``: the day's other records: protons, Dst, the solar wind, lists
  of flares, features, the forecast
- ``context_images``, ``radio_images``: images of the Sun of a date
- ``archives``: what the archives have in common
"""

from .active_regions import (
    ActiveRegion,
    fetch_and_parse_active_regions,
    get_ar_statistics,
)

from .realtime_data import (
    KpIndexData,
    F107FluxData,
    SolarConditions,
    fetch_conditions_for_date,
)

from .cme_alerts import (
    CMEEvent,
    fetch_and_parse_cme_events,
)

__all__ = [
    "ActiveRegion",
    "fetch_and_parse_active_regions",
    "get_ar_statistics",
    "KpIndexData",
    "F107FluxData",
    "SolarConditions",
    "fetch_conditions_for_date",
    "CMEEvent",
    "fetch_and_parse_cme_events",
]
