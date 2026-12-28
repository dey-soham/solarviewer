#!/usr/bin/env python3
"""
CME Alerts Parser - Fetches Coronal Mass Ejection data from NASA DONKI API.

Data source:
- NASA DONKI (Space Weather Database of Notifications, Knowledge, Information)
- Endpoint: ccmc.gsfc.nasa.gov/DONKI/WS/get/CME
- CDAW LASCO CME catalogue, when DONKI cannot be reached, and for the years before it
"""

import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime, date, timedelta
from typing import List, Optional, Dict

from .archives import NotCovered, fetch_list

logger = logging.getLogger(__name__)

DONKI = "https://ccmc.gsfc.nasa.gov/DONKI/"
DONKI_BEFORE = "https://kauai.ccmc.gsfc.nasa.gov/DONKI/"  # until the autumn of 2026: it no longer answers
DONKI_FIRST = date(2010, 4, 3)  # its first CME: it knows of none before
CDAW_FIRST = date(1996, 1, 1)
CDAW_URL = (
    "https://cdaw.gsfc.nasa.gov/CME_list/UNIVERSAL_ver2/"
    "{year}_{month:02d}/univ{year}_{month:02d}.html"
)
CDAW_MARK = "CME"  # in the title and the notes of each page of the catalogue


@dataclass
class CMEEvent:
    """Represents a Coronal Mass Ejection event."""

    activity_id: str
    start_time: datetime
    source_location: str  # e.g., "S17W72"
    active_region: Optional[str]
    speed: float  # km/s, 0 if not measured
    half_angle: float  # degrees (half the angular width), 0 if not measured
    latitude: Optional[float]
    longitude: Optional[float]
    is_earth_directed: Optional[bool]  # None: not known
    earth_arrival_time: Optional[datetime]
    note: str
    analysis_link: str
    source: str = "DONKI"  # or "CDAW", which gives no position

    @property
    def speed_category(self) -> str:
        """Categorize CME speed, "—" where it was not measured."""
        if not self.speed:
            return "—"
        if self.speed < 500:
            return "Slow"
        elif self.speed < 1000:
            return "Moderate"
        elif self.speed < 2000:
            return "Fast"
        else:
            return "Extreme"

    @property
    def page(self) -> str:
        """The address of its page, "" for none: DONKI's of today, also where the
        list was saved before that changed."""
        link = (self.analysis_link or "").replace(DONKI_BEFORE, DONKI)
        return link if link.startswith(("https://", "http://")) else ""

    @property
    def start_time_str(self) -> str:
        """Format start time."""
        return self.start_time.strftime("%Y-%m-%d %H:%M")

    @property
    def arrival_str(self) -> str:
        """Format Earth arrival time."""
        if self.earth_arrival_time:
            return self.earth_arrival_time.strftime("%Y-%m-%d %H:%M")
        return "—"


class CMEList(list):
    """The CMEs around a date. ``missing``: the month next to the date's whose
    page could not be had, as "2003-05", so that its days are not in here."""

    missing = ""


def fetch_cme_data(event_date: date, days_range: int = 3) -> Optional[List[Dict]]:
    """
    Fetch CME data from NASA DONKI API.

    Args:
        event_date: Center date to search around
        days_range: Number of days before and after to search

    Returns:
        Raw JSON data or None if fetch failed
    """
    start_date = (event_date - timedelta(days=days_range)).strftime("%Y-%m-%d")
    end_date = (event_date + timedelta(days=days_range)).strftime("%Y-%m-%d")

    url = f"{DONKI}WS/get/CME?startDate={start_date}&endDate={end_date}"

    text = fetch_list(url, event_date, _is_json_list)
    # (a week without CMEs is an empty list: no such file means that DONKI has moved)
    return json.loads(text) if text else None


def _is_json_list(text: str) -> bool:
    try:
        return isinstance(json.loads(text), list)
    except ValueError:
        return False


def _cme_start(cme: Dict) -> Optional[datetime]:
    """When a CME of DONKI's was first seen: its name says so, and a field."""
    for text in (cme.get("activityID"), cme.get("startTime")):
        try:
            return datetime.fromisoformat((text or "").split("-CME-")[0].replace("Z", ""))
        except ValueError:
            continue
    return None


def parse_cme_events(raw_data: List[Dict]) -> List[CMEEvent]:
    """
    Parse CME JSON data into CMEEvent objects.

    Args:
        raw_data: Raw JSON from DONKI API

    Returns:
        List of CMEEvent objects
    """
    events = []

    for cme in raw_data:
        try:
            activity_id = cme.get("activityID", "Unknown")
            start_time = _cme_start(cme)
            if start_time is None:
                logger.warning("No time for the CME %s of DONKI's", activity_id)
                continue

            # Get the most accurate analysis; one just seen has none yet
            analyses = cme.get("cmeAnalyses") or [{}]
            best_analysis = next((a for a in analyses if a.get("isMostAccurate")), analyses[0])

            speed = best_analysis.get("speed", 0) or 0
            half_angle = best_analysis.get("halfAngle", 0) or 0
            latitude = best_analysis.get("latitude")
            longitude = best_analysis.get("longitude")
            note = best_analysis.get("note") or cme.get("note") or ""
            analysis_link = best_analysis.get("link") or cme.get("link") or ""

            # Check for Earth impact: a model run or a position can say no,
            # and with neither it is not known
            enlil_list = best_analysis.get("enlilList") or []
            is_earth_directed = False if enlil_list or longitude is not None else None
            earth_arrival_time = None

            for enlil in enlil_list:
                # A run's own arrival is the one at Earth; the list is for other places too
                impacts = [i for i in enlil.get("impactList") or [] if "Earth" in (i.get("location") or "")]
                arrivals = [enlil.get("estimatedShockArrivalTime"), *(i.get("arrivalTime") for i in impacts)]
                if impacts or any(arrivals) or enlil.get("isEarthGB") or enlil.get("isEarthMinorImpact"):
                    is_earth_directed = True
                for text in filter(None, arrivals):
                    try:
                        earth_arrival_time = datetime.fromisoformat(text.replace("Z", ""))
                    except ValueError:
                        pass

            # Determine if likely Earth-directed based on longitude
            # (the analysis may give no position)
            if longitude is not None and abs(longitude) < 45:  # CME centered within ±45° of Sun-Earth line
                is_earth_directed = True

            # Format source location
            if latitude is None or longitude is None:
                source_location = cme.get("sourceLocation") or "—"
            else:
                lat_hem = "N" if latitude >= 0 else "S"
                lon_hem = "E" if longitude <= 0 else "W"
                source_location = (
                    f"{lat_hem}{abs(int(latitude))}{lon_hem}{abs(int(longitude))}"
                )

            active_region = cme.get("activeRegionNum")
            if active_region:
                active_region = str(active_region)

            events.append(
                CMEEvent(
                    activity_id=activity_id,
                    start_time=start_time,
                    source_location=source_location,
                    active_region=active_region,
                    speed=speed,
                    half_angle=half_angle,
                    latitude=latitude,
                    longitude=longitude,
                    is_earth_directed=is_earth_directed,
                    earth_arrival_time=earth_arrival_time,
                    note=note,
                    analysis_link=analysis_link,
                )
            )
        except Exception as e:
            logger.warning("A CME of DONKI's could not be read: %s", e)
            continue

    # Sort by start time
    events.sort(key=lambda e: e.start_time, reverse=True)
    return events


def parse_cdaw_page(html: str, page_url: str = "") -> List[CMEEvent]:
    """The CMEs of one month's page of the CDAW LASCO catalogue. It measures
    them in the plane of the sky, so it gives no source position and cannot
    say whether one is Earth-directed."""
    events = []
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.S | re.I):
        cells = [
            re.sub(r"<[^>]+>", "", cell).strip()
            for cell in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S | re.I)
        ]
        if len(cells) < 5:
            continue
        try:
            start_time = datetime.strptime(f"{cells[0]} {cells[1]}", "%Y/%m/%d %H:%M:%S")
        except ValueError:
            continue  # not a row of the table
        # A width can read ">206" (a lower limit), and "----" means not measured
        width = re.search(r"\d+", cells[3])
        speed = re.search(r"\d+", cells[4])
        halo = "halo" in cells[2].lower()
        events.append(
            CMEEvent(
                activity_id=f"{start_time.isoformat()}-CME-CDAW",
                start_time=start_time,
                source_location="—",
                active_region=None,
                speed=float(speed.group()) if speed else 0,
                half_angle=float(width.group()) / 2 if width else 0,
                latitude=None,
                longitude=None,
                is_earth_directed=None,
                earth_arrival_time=None,
                note="Halo CME" if halo else "",
                analysis_link=page_url,
                source="CDAW",
            )
        )
    return events


def fetch_cdaw_cmes(event_date: date, days_range: int = 3) -> Optional[List[CMEEvent]]:
    """The CMEs around ``event_date`` from the CDAW catalogue, newest first.
    None if the page of its month could not be had, a ``NotCovered`` if there
    is none: that of the month next to it says nothing of the date. A page
    appears some months after the fact."""
    first = event_date - timedelta(days=days_range)
    last = event_date + timedelta(days=days_range)
    months = {(day.year, day.month) for day in (first, last)}
    events, missing = [], ""
    for year, month in sorted(months):
        url = CDAW_URL.format(year=year, month=month)
        page = fetch_list(url, event_date, lambda text: CDAW_MARK in text)
        if page:
            events += parse_cdaw_page(page, url)
        elif (year, month) == (event_date.year, event_date.month):
            return None if page is None else NotCovered(f"The CDAW catalogue has no page for {event_date:%Y-%m}")
        elif page is None:
            missing = f"{year}-{month:02d}"
    events = CMEList(e for e in events if first <= e.start_time.date() <= last)
    if missing and not events:
        return None  # not a week without CMEs
    events.sort(key=lambda e: e.start_time, reverse=True)
    events.missing = missing
    return events


def cmes_not_covered(event_date: date, days_range: int = 3) -> Optional[NotCovered]:
    """A ``NotCovered`` for a date before both catalogues, else None."""
    if event_date + timedelta(days=days_range) >= CDAW_FIRST:
        return None
    return NotCovered(f"The CME catalogues begin in {CDAW_FIRST.year}")


def fetch_and_parse_cme_events(
    event_date: date, days_range: int = 3
) -> Optional[List[CMEEvent]]:
    """
    Fetch and parse CME events for a date range: from DONKI, or the CDAW
    catalogue when DONKI cannot be reached or had not begun.

    Args:
        event_date: Center date to search around
        days_range: Number of days before and after to search

    Returns:
        List of CMEEvent objects or None if fetch failed
    """
    if event_date < DONKI_FIRST:
        return fetch_cdaw_cmes(event_date, days_range)
    raw_data = fetch_cme_data(event_date, days_range)
    if raw_data is None:
        # (an empty page of CDAW's is one not filled in yet, not a quiet week)
        return fetch_cdaw_cmes(event_date, days_range) or None
    return parse_cme_events(raw_data)


if __name__ == "__main__":
    # Test with sample date
    from datetime import date

    test_date = date(2024, 6, 9)
    print(f"Fetching CME events around {test_date}...")

    events = fetch_and_parse_cme_events(test_date)
    if events:
        print(f"Found {len(events)} CME events:")
        for e in events[:5]:
            earth_str = "Earth-directed" if e.is_earth_directed else ""
            print(
                f"  {e.start_time_str} | {e.speed:.0f} km/s ({e.speed_category}) | {e.source_location} {earth_str}"
            )
    else:
        print("No CME events found or fetch failed")
