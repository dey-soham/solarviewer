#!/usr/bin/env python3
"""
Solar Conditions Data Fetcher - Fetches solar conditions for a specific date.

Data sources:
- Historical Kp Index: services.swpc.noaa.gov/text/daily-geomagnetic-indices.txt (30-day history)
- Historical F10.7 Flux: services.swpc.noaa.gov/text/daily-solar-indices.txt (30-day history)

The solar wind of a date comes from day_records.py.

Note: For dates older than 30 days, data may not be available from SWPC.
"""

import logging
from dataclasses import dataclass, field
from datetime import datetime, date, timedelta
from typing import Optional, Dict, List, Tuple

from .archives import fetch_list, utc_today

logger = logging.getLogger(__name__)

DAILY_FILE_DAYS = 30  # what SWPC's daily files hold, today with them


@dataclass
class SolarWindData:
    """Current solar wind conditions."""

    timestamp: datetime
    speed: float  # km/s
    density: float  # protons/cm³
    temperature: float  # Kelvin

    @property
    def speed_category(self) -> str:
        """Categorize solar wind speed."""
        if self.speed < 350:
            return "Slow"
        elif self.speed < 500:
            return "Normal"
        elif self.speed < 700:
            return "Elevated"
        else:
            return "High"


G_NAMES = {1: "Minor", 2: "Moderate", 3: "Strong", 4: "Severe", 5: "Extreme"}


@dataclass
class KpIndexData:
    """Kp geomagnetic index data for a date."""

    event_date: date
    ap_value: int  # Daily Ap index
    kp_values: List[float]  # 8 Kp values for the day (one per 3-hour interval)

    @property
    def kp_max(self) -> float:
        """Get maximum Kp for the day."""
        return max(self.kp_values) if self.kp_values else 0

    @property
    def kp_avg(self) -> float:
        """Get average Kp for the day."""
        return sum(self.kp_values) / len(self.kp_values) if self.kp_values else 0

    @property
    def storm_level(self) -> str:
        """Get NOAA geomagnetic storm scale level based on max Kp."""
        return storm_words(self.kp_max)


@dataclass
class F107FluxData:
    """F10.7 cm radio flux data for a date."""

    event_date: date
    flux_value: float  # Solar Flux Units (sfu)
    sunspot_number: int  # SESC sunspot number
    sunspot_area: int  # 10E-6 Hemisphere
    xray_background: str  # Daily background X-ray flux (e.g., B1.5, *)

    @property
    def activity_level(self) -> str:
        """Categorize solar activity based on F10.7."""
        if self.flux_value < 70:
            return "Very low"
        elif self.flux_value < 90:
            return "Low"
        elif self.flux_value < 120:
            return "Moderate"
        elif self.flux_value < 150:
            return "Elevated"
        elif self.flux_value < 200:
            return "High"
        else:
            return "Very high"


@dataclass
class SolarConditions:
    """Combined solar conditions for a specific date."""

    event_date: date
    kp_index: Optional[KpIndexData]
    f107_flux: Optional[F107FluxData]
    is_historical: bool  # True if data is from archive, False if current
    data_source: str  # Description of data source
    solar_wind: Optional[SolarWindData] = None  # Only for current date
    failed: List[str] = field(default_factory=list)  # the fields above whose file could not be had

    def fill_from(self, saved: "SolarConditions") -> bool:
        """Take what could not be had this time from the conditions ``saved``
        earlier. Whether they had any of it."""
        found = [name for name in self.failed if getattr(saved, name) is not None]
        for name in found:
            setattr(self, name, getattr(saved, name))
        self.failed = [name for name in self.failed if name not in found]
        return bool(found)

    @property
    def summary(self) -> str:
        """Get a one-line summary of conditions."""
        parts = []

        if self.kp_index:
            parts.append(
                f"Kp max: {self.kp_index.kp_max:.0f} ({self.kp_index.storm_level})"
            )

        if self.solar_wind:
            parts.append(f"Wind: {self.solar_wind.speed:.0f} km/s")

        if self.f107_flux:
            parts.append(
                f"F10.7: {self.f107_flux.flux_value:.0f} sfu ({self.f107_flux.activity_level})"
            )

        return " | ".join(parts) if parts else "No data available"


def g_scale(kp: float) -> int:
    """The NOAA G scale's number for a Kp, 0 below G1. SWPC goes by the Kp
    rounded to a whole number: its forecasts print 4.67 (G1) and 7.67 (G4)."""
    return max(min(round(kp), 9) - 4, 0)


def storm_words(kp: float) -> str:
    """The storm level of a Kp; below G1, SWPC's word for how far below."""
    level = g_scale(kp)
    if level:
        return f"G{level} ({G_NAMES[level]})"
    return {4: "Active, below G1", 3: "Unsettled, below G1"}.get(round(kp), "Quiet")


def parse_daily_geomagnetic_indices(text: str) -> Dict[date, KpIndexData]:
    """
    Parse SWPC daily-geomagnetic-indices.txt file.

    Returns dict mapping dates to KpIndexData.
    """
    results = {}

    for line in text.split("\n"):
        line = line.strip()
        if not line or line.startswith("#") or line.startswith(":"):
            continue

        # Format: YYYY MM DD  A  K K K K K K K K  A  K K K K K K K K  A  Kp Kp Kp Kp Kp Kp Kp Kp
        # We want the planetary (Estimated) Kp values at the end
        try:
            # The local K fields run together when missing ("2-1-1-1"), so
            # the planetary values are counted from the end of the line
            parts = line.split()
            if len(parts) < 12:
                continue

            year = int(parts[0])
            month = int(parts[1])
            day = int(parts[2])
            event_date = date(year, month, day)

            # Get planetary A value (index 21 approximately, may vary)
            # Actually the format shows 3 sets of A + 8 K values
            # Fredericksburg (10), College (10), Planetary (10)
            # So planetary Kp starts at index 22

            # Parse planetary Kp values (last 8 values)
            kp_values = []
            for i in range(-8, 0):
                try:
                    kp = float(parts[i])
                    if kp >= 0:  # -1.00: not measured yet
                        kp_values.append(kp)
                except ValueError:
                    pass
            if not kp_values:
                continue

            # Get planetary A index (before the 8 Kp values)
            try:
                ap_value = int(parts[-9])
            except (ValueError, IndexError):
                ap_value = 0

            results[event_date] = KpIndexData(
                event_date=event_date,
                ap_value=ap_value,
                kp_values=kp_values,
            )
        except (ValueError, IndexError):
            continue

    return results


def parse_daily_solar_indices(text: str) -> Dict[date, F107FluxData]:
    """
    Parse SWPC daily-solar-indices.txt file.

    Returns dict mapping dates to F107FluxData.
    """
    results = {}

    for line in text.split("\n"):
        line = line.strip()
        if not line or line.startswith("#") or line.startswith(":"):
            continue

        # Format: YYYY MM DD  F10.7  SSN  Area  NewReg  Field  Bkgd  C M X  S 1 2 3
        try:
            parts = line.split()
            if len(parts) < 5:
                continue

            year = int(parts[0])
            month = int(parts[1])
            day = int(parts[2])
            event_date = date(year, month, day)

            flux = float(parts[3])
            sunspot_number = int(parts[4])
            sunspot_area = int(parts[5])
            xray_background = parts[8]

            results[event_date] = F107FluxData(
                event_date=event_date,
                flux_value=flux,
                sunspot_number=sunspot_number,
                sunspot_area=sunspot_area,
                xray_background=xray_background,
            )
        except (ValueError, IndexError):
            continue

    return results


def fetch_conditions_for_date(event_date: date) -> Optional[SolarConditions]:
    """
    Fetch comprehensive solar conditions for a specific date, or None if no
    file of theirs could be had.

    Strategy:
    1. Geomagnetic & Solar Indices:
       - the last 30 days: Daily text files
       - before, or not in those: FTP Archive
    """
    days_ago = (utc_today() - event_date).days

    # Fetch Kp/F10.7 Indices
    if 0 <= days_ago <= DAILY_FILE_DAYS:
        # Geomagnetic indices (Kp), then solar ones (F10.7)
        geo_text = fetch_list("https://services.swpc.noaa.gov/text/daily-geomagnetic-indices.txt", event_date)
        solar_text = fetch_list("https://services.swpc.noaa.gov/text/daily-solar-indices.txt", event_date)
        conditions = SolarConditions(
            event_date=event_date,
            kp_index=parse_daily_geomagnetic_indices(geo_text or "").get(event_date),
            f107_flux=parse_daily_solar_indices(solar_text or "").get(event_date),
            is_historical=days_ago > 0,
            data_source="NOAA SWPC daily indices (30-day archive)",
            failed=[name for name, text in (("kp_index", geo_text), ("f107_flux", solar_text)) if not text],
        )
        # (one that has just left the daily files is in the archive's)
        if conditions.kp_index or conditions.f107_flux or days_ago < DAILY_FILE_DAYS - 1:
            return conditions if geo_text or solar_text else None

    # For older data, try FTP archives
    if days_ago >= DAILY_FILE_DAYS - 1:
        try:
            kp_data, f107_data, failed = fetch_historical_from_ftp(event_date)
            if kp_data or f107_data:
                return SolarConditions(
                    event_date=event_date,
                    kp_index=kp_data,
                    f107_flux=f107_data,
                    is_historical=True,
                    data_source="NOAA SWPC FTP Archive",
                    failed=failed,
                )
        except Exception as e:
            logger.warning("The daily indices of %s could not be fetched: %s", event_date, e)
            return None

    # Fallback / No data found
    return SolarConditions(
        event_date=event_date,
        kp_index=None,
        f107_flux=None,
        is_historical=True,
        data_source="Data not available",
    )


# Cache for FTP data to avoid repeated connections
_ftp_cache = {}


def fetch_historical_from_ftp(
    event_date: date,
) -> Tuple[Optional[KpIndexData], Optional[F107FluxData], List[str]]:
    """
    Fetch historical data from SWPC FTP archives.

    Files are typically:
    - YYYYQx_DGD.txt (Geomagnetic)
    - YYYYQx_DSD.txt (Solar/F10.7)

    Legacy might be YYYY_DGD.txt. An archive that cannot be asked raises, and
    one without the date gives (None, None, []): the last names what could not
    be had, when the other could.
    """
    from ftplib import FTP, error_perm
    import io

    year = event_date.year
    quarter = (event_date.month - 1) // 3 + 1

    # Try quarterly format first, then yearly
    prefixes = [f"{year}Q{quarter}", f"{year}"]

    kp_data = None
    f107_data = None

    # Check cache first
    cache_key_kp = f"{year}_Q{quarter}_Kp"
    cache_key_solar = f"{year}_Q{quarter}_Solar"

    if cache_key_kp in _ftp_cache:
        kp_dict = _ftp_cache[cache_key_kp]
        kp_data = kp_dict.get(event_date)

    if cache_key_solar in _ftp_cache:
        f107_dict = _ftp_cache[cache_key_solar]
        f107_data = f107_dict.get(event_date)

    # If we have both files from cache, return, whether they have the date or not
    if cache_key_kp in _ftp_cache and cache_key_solar in _ftp_cache:
        return kp_data, f107_data, []

    # If missing, fetch from FTP
    failed = []
    try:
        ftp = FTP("ftp.swpc.noaa.gov", timeout=30)
        ftp.login()
        ftp.cwd("pub/indices/old_indices")

        # Fetch Geomagnetic Data (DGD) if needed
        if cache_key_kp not in _ftp_cache:
            dgd_content = None
            for prefix in prefixes:
                filename = f"{prefix}_DGD.txt"
                try:
                    # Download file
                    bio = io.BytesIO()
                    ftp.retrbinary(f"RETR {filename}", bio.write)
                    dgd_content = bio.getvalue().decode("utf-8", errors="ignore")
                    break  # Success
                except error_perm:  # no such file
                    continue

            if dgd_content:
                kp_dict = parse_daily_geomagnetic_indices(dgd_content)
                _ftp_cache[cache_key_kp] = kp_dict
                kp_data = kp_dict.get(event_date)

        # Fetch Solar Data (DSD) if needed
        if cache_key_solar not in _ftp_cache:
            dsd_content = None
            for prefix in prefixes:
                filename = f"{prefix}_DSD.txt"
                try:
                    # Download file
                    bio = io.BytesIO()
                    ftp.retrbinary(f"RETR {filename}", bio.write)
                    dsd_content = bio.getvalue().decode("utf-8", errors="ignore")
                    break  # Success
                except error_perm:  # no such file
                    continue

            if dsd_content:
                f107_dict = parse_daily_solar_indices(dsd_content)
                _ftp_cache[cache_key_solar] = f107_dict
                f107_data = f107_dict.get(event_date)

        ftp.quit()

    except Exception as e:
        if kp_data is None and f107_data is None:
            raise  # nothing was learnt of the date
        logger.warning("Part of the daily indices of %s could not be fetched: %s", event_date, e)
        failed = [
            name for name, key in (("kp_index", cache_key_kp), ("f107_flux", cache_key_solar)) if key not in _ftp_cache
        ]

    return kp_data, f107_data, failed


if __name__ == "__main__":
    # Test with a recent date
    test_date = utc_today() - timedelta(days=3)
    print(f"Fetching solar conditions for {test_date}...")

    conditions = fetch_conditions_for_date(test_date)
    if conditions is None:
        raise SystemExit("The indices could not be fetched")

    print(f"\nDate: {conditions.event_date}")
    print(f"Data Source: {conditions.data_source}")
    print(f"Summary: {conditions.summary}")

    if conditions.kp_index:
        kp = conditions.kp_index
        print("\nKp Index:")
        print(f"  Ap: {kp.ap_value}")
        print(f"  Kp max: {kp.kp_max:.1f}")
        print(f"  Kp values: {kp.kp_values}")
        print(f"  Storm Level: {kp.storm_level}")

    if conditions.f107_flux:
        f107 = conditions.f107_flux
        print("\nF10.7 Radio Flux:")
        print(f"  Value: {f107.flux_value:.1f} sfu")
        print(f"  Sunspot #: {f107.sunspot_number}")
        print(f"  Activity: {f107.activity_level}")
