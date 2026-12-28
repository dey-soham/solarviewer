#!/usr/bin/env python3
"""
The sources of radio spectra, one entry each: what the form of "Get data"
offers for it (its stations or receivers, what a whole day means, its
processing), what the archive is asked while the form is filled in, and
how a request is downloaded. The form (radio_data_downloader_gui) knows
no source by name: a new archive is a new entry in SOURCES.

Nothing here needs Qt.
"""

from datetime import datetime, timedelta
from typing import NamedTuple

from . import ovro_lwa as lwa
from . import radio_data_downloader as rdd
from . import space_radio as space

GROUND = "On the ground"
SPACE = "In space"

OPTIONS = ("flag_channels", "flag_calibration", "divide_median", "subtract_background", "keep_raw")
# What is done by those that are not a part of cleaning, in a word or two
DONE = {"divide_median": "divided by medians", "subtract_background": "medians subtracted", "keep_raw": "originals kept"}


class Switch(NamedTuple):
    """The processing a source offers, on or off."""

    setting: str  # where its state is kept
    default: bool
    title: str
    states: tuple  # what the spectra are with it off and on, in two or three words
    off: str  # and in a sentence each
    on: str = ""
    governs: tuple = ()  # the options that are part of it: they do nothing when it is off


def _hours_text(hours):
    first, last = hours
    return f"{first:02d}–{last:02d} UTC"


def _day_text(hours, span):
    """The hours of an observing day, which goes by one date also where it began
    the day before or ends the day after (see RSTN_SITES)."""
    first, last = hours[0], hours[1] or 24
    if span[0] < 0:
        return f"{first:02d} UTC the day before to {last:02d} UTC"
    return f"{first:02d} to {last:02d} UTC" if first < last else f"{first:02d} UTC to {last:02d} UTC the day after"


def _years_text(first, last=None):
    return f"{first}–{last}" if last else f"since {first}"


def _midnight(day):
    return datetime.combine(day, datetime.min.time())


class Source:
    key = ""  # in the settings and in a request; its folder under the day
    name = ""  # in the list of sources, with what comes next in small
    band = ""
    about = ""  # where it is and what for, in a few words
    group = GROUND
    tip = ""
    picks = "Station"  # what its second list chooses
    listed = False  # the choices are what the archive lists for the window
    unit = "files"  # what a download counts
    seconds_each = 1.0  # requests and processing per unit, for the time estimate
    bursts = "ecallisto"  # the burst list that goes with it: "noaa" (its station's reports) or "ecallisto"
    observing_day = False  # a whole day is the instrument's observing day, not 00 to 24 UTC
    switch = None
    options = ()
    timeline = False  # the files are shown across the window
    sooner = ""  # the key of a source that has the last days, where this archive gets them later

    @property
    def archive(self):
        """Its archive, in a sentence."""
        return f"the {self.name} archive"

    def choices(self):
        """[(text, value, a few words on it, tooltip)] of its second list."""
        return []

    def note(self, choice):
        """A line about what is chosen."""
        return ""

    def details(self, choice):
        """What else there is to know of it, for a tooltip."""
        return self.tip

    def title(self, choice):
        """What is downloaded, in a few words."""
        return self.name

    def processed(self, on, options):
        """What the spectra will be with the switch ``on`` and the ``options`` (a
        set) that count, in a few words."""
        said = [self.switch.states[on]] if self.switch is not None else []
        return ", ".join(said + [word for option, word in DONE.items() if option in options]) or "the spectra alone"

    def day_note(self, choice):
        return "00:00 to 24:00 UTC"

    def day_window(self, choice, day):
        """(start, end) of a whole day, UTC."""
        return _midnight(day), _midnight(day) + timedelta(days=1) - timedelta(seconds=1)

    def folder(self, choice):
        return self.key

    def request(self, choice, start, end, day):
        """What the archive is asked for the form (a tuple that begins with
        the source's key): the same request is not asked twice."""
        return (self.key, choice, start, end, day)

    def ask(self, request):
        """The archive's answer to ``request``. Runs in a thread; raises
        ArchiveUnreachable when it cannot be asked."""
        raise NotImplementedError

    def estimate(self, answer, choice, start, end, on):
        """What a download would be: files, spectra and size_mb (and what
        else the summary shows)."""
        raise NotImplementedError

    def no_data(self, answer, choice, start, end, day):
        """Why the archive has nothing for the form."""
        return "The archive has no file for this time range"

    def last_day(self, answer, start, day):
        """The last day that the archive has, where what is asked is later; else None."""
        latest = None if answer is None or self.listed else answer[1]
        return latest if latest is not None and (day or start.date()) > latest else None

    def night(self, choice, start, end):
        """Said when the window has nothing because it falls outside the
        instrument's hours."""
        return ""

    def at_work(self, start, end):
        """Those of its choices that see the Sun in the window, where that
        depends on it: first those that do at both its ends."""
        return []

    def receivers(self, estimate):
        """Which receivers the spectra of an ``estimate`` are of, where they are
        of more than one, in words."""
        return ""

    def download(self, p, **hooks):
        """Download and write the spectra of a request; the FITS paths."""
        raise NotImplementedError


# ---------------------------------------------------------------------- RSTN
class Rstn(Source):
    key = "rstn"
    name = "RSTN spectrographs"
    archive = "the RSTN archive"
    band = "25–180 MHz"
    about = "five stations round the Earth"
    tip = ("The US Air Force's Radio Solar Telescope Network spectrographs:\n"
           "Learmonth, San Vito, Palehua, Sagamore Hill and Holloman")
    setting = "rstn_station"
    seconds_each = 4.0
    bursts = "noaa"
    observing_day = True
    sooner = "ecallisto"
    switch = Switch(
        "clean", True, "Clean the spectrum", ("as recorded", "cleaned"),
        "The levels as recorded (0–255), nothing blanked",
        governs=("flag_channels", "flag_calibration", "divide_median"),
    )
    options = ("flag_channels", "flag_calibration", "divide_median", "keep_raw")

    @staticmethod
    def _years(site):
        return _years_text(site["first_year"], site["last_year"])

    @staticmethod
    def _covers(site, year):
        return site["first_year"] <= year <= (site["last_year"] or year)

    def choices(self):
        out = []
        for name, site in rdd.RSTN_SITES.items():
            years = f"{self._years(site)} · " if site["last_year"] else ""
            out.append((name, name, f"{site['place']} · {years}about {_hours_text(site['hours'])}", ""))
        return out

    def note(self, station):
        site = rdd.RSTN_SITES[station]
        return f"{self.band} every 3 s · {self._years(site)}, daily about {_hours_text(site['hours'])}"

    def title(self, station):
        return f"RSTN {station}"

    def processed(self, on, options):
        return super().processed(on and not options.isdisjoint(("flag_channels", "flag_calibration")), options)

    def day_note(self, station):
        site = rdd.RSTN_SITES[station]
        return _day_text(site["hours"], site["span"])

    def day_window(self, station, day):
        before, after = rdd.RSTN_SITES[station]["span"]
        return _midnight(day) + timedelta(hours=before), _midnight(day) + timedelta(hours=after)

    def folder(self, station):
        return station.lower().replace(" ", "-")

    def ask(self, request):
        _, station, start, end, day = request
        files = rdd.find_rstn(station, start, end, day)
        latest = None
        if not files:  # not published yet, or a gap?
            try:
                latest = rdd.rstn_latest(station)
            except rdd.ArchiveUnreachable:
                pass
        return files, latest

    def estimate(self, answer, station, start, end, on):
        files, _latest = answer
        return {"files": len(files), "spectra": 1 if files else 0, "size_mb": len(files) * rdd.RSTN_FILE_MB,
                "names": [f["name"] for f in files]}

    def no_data(self, answer, station, start, end, day):
        site = rdd.RSTN_SITES[station]
        latest = answer[1] if answer else None
        if not self._covers(site, (day or start.date()).year):
            covers = f"covers {self._years(site)}" if site["last_year"] else f"begins in {site['first_year']}"
            return f"{station}'s archive {covers}"
        if day is None and not rdd.rstn_observes(station, start, end):
            return f"{station} does not observe in this time range (about {_hours_text(site['hours'])})"
        if latest is not None and (day or end.date()) > latest:
            return f"Not published yet: {station}'s archive ends on {latest:%Y-%m-%d} (the spectra come weeks later)"
        return f"The archive has no {station} file for this day (the station may have been down)"

    def night(self, station, start, end):
        site = rdd.RSTN_SITES[station]
        if rdd.rstn_observes(station, start, end) or not self._covers(site, start.year):
            return ""
        return f"{station} observes about {_hours_text(site['hours'])}; this time range falls in its night"

    def at_work(self, start, end):
        seen = [name for name, site in rdd.RSTN_SITES.items()
                if self._covers(site, start.year) and rdd.rstn_observes(name, start, end)]
        return sorted(seen, key=lambda name: not all(rdd.rstn_observes(name, at, at) for at in (start, end)))

    def download(self, p, **hooks):
        path = rdd.rstn_spectrum(
            p["choice"], p["start"], p["end"], p["output_dir"], whole_day=p["whole_day"],
            do_flag=p["on"] and p["flag_channels"], flag_cal_time=p["on"] and p["flag_calibration"],
            bkg_sub=p["on"] and p["divide_median"], keep_raw=p["keep_raw"], **hooks,
        )
        return [path] if path else []


# ---------------------------------------------------------------- e-CALLISTO
class Ecallisto(Source):
    key = "ecallisto"
    name = "e-CALLISTO"
    band = "45–870 MHz"
    about = "small stations all over the world"
    tip = "The worldwide e-CALLISTO network of solar radio spectrometers"
    setting = "ecallisto_station"
    listed = True
    seconds_each = 0.6
    timeline = True
    switch = Switch(
        "join", True, "Join into one spectrum per receiver", ("one per file", "joined"),
        "One spectrum per 15 min file, as the archive keeps them",
        "The 15 min files of each receiver joined, and cut to the time range",
    )
    options = ("subtract_background", "keep_raw")
    every = "*"  # the choice that stands for every station

    def note(self, station):
        return f"{self.band}, each station a part of it, every 0.25 s · since {rdd.ECALLISTO_FIRST_YEAR}"

    def title(self, station):
        return "e-CALLISTO " + ("every station" if station in (self.every, "") else station)

    def folder(self, station):
        return "ecallisto_" + ("all" if station in (self.every, "", None) else station).lower()

    def request(self, station, start, end, day):
        return (self.key, start, end)  # every station's files: choosing another does not ask again

    def ask(self, request):
        _, start, end = request
        return rdd.ecallisto_files(start, end)

    def listing(self, files):
        """(the choices, the value to choose when nothing is wanted) of the
        stations with files in the window."""
        counts, receivers = {}, {}
        for item in files:
            counts[item["station"]] = counts.get(item["station"], 0) + 1
            receivers.setdefault(item["station"], set()).add(item["focus"])
        if not counts:
            return [("No station has files", "", "", "")], ""
        items = []
        for name in sorted(counts, key=str.upper):
            n, r = counts[name], len(receivers[name])
            text = f"{n} file{'s' if n > 1 else ''}" + (f" · {r} receivers" if r > 1 else "")
            items.append((name, name, text, f"Receivers {', '.join(sorted(receivers[name]))}: the focus codes in the files' names"))
        items.append(("Every station", self.every, f"{len(files):,} files", ""))
        return items, max(counts, key=lambda s: (counts[s], s))

    def _of(self, files, station):
        return [f for f in files if station == self.every or f["station"].upper() == station.upper()]

    def estimate(self, files, station, start, end, on):
        if not station:  # the stations are not listed yet, or there are none
            return {} if files else {"files": 0, "spectra": 0}
        files = self._of(files, station)
        receivers = sorted({(f["station"], f["focus"]) for f in files})
        window = (end - start).total_seconds()
        starts = sorted({f["start"] for f in files})
        return {
            "files": len(files), "spectra": len(receivers) if on else len(files),
            "size_mb": len(files) * rdd.ECALLISTO_FILE_MB, "receivers": receivers,
            "positions": [max(0.0, (s - start).total_seconds()) / window for s in starts] if window > 0 else [],
        }

    def no_data(self, answer, station, start, end, day):
        if end.year < rdd.ECALLISTO_FIRST_YEAR:
            return f"e-CALLISTO's archive starts in {rdd.ECALLISTO_FIRST_YEAR}"
        return "No e-CALLISTO station has files in this time range"

    def receivers(self, estimate):
        found = estimate.get("receivers") or []
        if len({station for station, _focus in found}) != 1 or len(found) < 2:
            return ""
        codes = [focus for _station, focus in found]
        return f"{', '.join(codes[:-1])} and {codes[-1]}, the focus codes in the files' names"

    def download(self, p, **hooks):
        station = None if p["choice"] == self.every else p["choice"]
        return rdd.ecallisto_spectra(
            p["start"], p["end"], station, p["output_dir"], join=p["on"], crop=p["on"],
            subtract_background=p["subtract_background"], keep_raw=p["keep_raw"], **hooks,
        )


# ------------------------------------------------------------------ OVRO-LWA
class OvroLwa(Source):
    key = "lwa"
    name = "OVRO-LWA"
    band = "15–85 MHz"
    about = "a large array in California, in fine detail"
    tip = (f"The Long Wavelength Array at Owens Valley, California:\n{lwa.LWA_CHANNELS} channels, "
           "read out of its daily file for the time asked")
    setting = "lwa_product"
    picks = "Product"
    unit = "channels"
    seconds_each = 0.03
    observing_day = True
    sooner = "ecallisto"

    def choices(self):
        return [("Total intensity", "I", "", "")]

    def note(self, choice):
        return f"{self.band} every 0.26 s · since {lwa.LWA_FIRST.year}, daily about {_hours_text(lwa.LWA_HOURS)}"

    def day_note(self, choice):
        return _day_text(lwa.LWA_HOURS, lwa.LWA_SPAN)

    def day_window(self, choice, day):
        before, after = lwa.LWA_SPAN
        return _midnight(day) + timedelta(hours=before), _midnight(day) + timedelta(hours=after)

    def folder(self, choice):
        return "ovro-lwa"

    def request(self, choice, start, end, day):
        return (self.key, start, end, day)

    def ask(self, request):
        _, start, end, day = request
        files = lwa.day_files(start, end, day)
        latest = None
        today = datetime.utcnow().date()
        if not files and (day or end.date()) >= today - timedelta(days=14):  # not published yet?
            try:
                latest = lwa.latest_day(today)
            except rdd.ArchiveUnreachable:
                pass
        return files, latest

    def estimate(self, answer, choice, start, end, on):
        files, _latest = answer
        whole = len(files) == 1 and start <= files[0].start and end >= files[0].end
        megabytes = sum((f.samples if whole else lwa.samples_in(f, start, end)) * f.channels * f.width for f in files) / 1e6
        return {"files": len(files), "spectra": 1 if files else 0, "size_mb": megabytes,
                "units": sum(f.channels for f in files), "names": [f.name for f in files]}

    def no_data(self, answer, choice, start, end, day):
        latest = answer[1] if answer else None
        if (day or end.date()) < lwa.LWA_FIRST:
            return f"OVRO-LWA's daily spectra start on {lwa.LWA_FIRST:%Y-%m-%d}"
        if day is None and not lwa.lwa_observes(start, end):
            return f"OVRO-LWA does not observe in this time range (about {_hours_text(lwa.LWA_HOURS)})"
        if latest is not None and (day or start.date()) > latest:
            return f"Not published yet: OVRO-LWA's archive ends on {latest:%Y-%m-%d}"
        return "The archive has no OVRO-LWA samples for this time range (the array may have been down)"

    def night(self, choice, start, end):
        if lwa.lwa_observes(start, end) or end.date() < lwa.LWA_FIRST:
            return ""
        return f"OVRO-LWA observes about {_hours_text(lwa.LWA_HOURS)}; this time range falls in its night"

    def download(self, p, **hooks):
        return lwa.lwa_spectrum(p["start"], p["end"], p["output_dir"], whole_day=p["whole_day"], **hooks)


# ---------------------------------------------------------------- spacecraft
class Spacecraft(Source):
    group = SPACE
    seconds_each = 3.0
    options = ("keep_raw",)

    def __init__(self, mission, picks="Receiver"):
        self.config = space.MISSIONS[mission]
        self.key = mission
        self.name = self.config["name"]
        self.band = self.config["choices"][0][1].partition(" · ")[2]
        self.tip = self.config["about"]
        self.about = self.tip[0].lower() + self.tip[1:]
        self.setting = f"{mission}_receiver"
        self.picks = picks

    def choices(self):
        texts = [(key, *text.partition(" · ")) for key, text, _receivers in self.config["choices"]]
        return [(name, key, band, "") for key, name, _dot, band in texts]

    def _receivers(self, choice):
        return space.receivers_of(self.key, choice)

    def note(self, choice):
        receivers = [self.config["receivers"][r] for r in self._receivers(choice)]
        band = next(band for _name, key, band, _tip in self.choices() if key == choice)
        what = receivers[0]["note"] if len(receivers) == 1 else ", ".join(filter(None, (band, "from two receivers")))
        last = receivers[0].get("last") if len(receivers) == 1 else None
        return f"{what[0].upper()}{what[1:]} · {_years_text(self.config['first_year'], last and last.year)}"

    def details(self, choice):
        receivers = [self.config["receivers"][r] for r in self._receivers(choice)]
        each = (f"{r['label']}: {r['note']}" + (f", until {r['last']}" if "last" in r else "") for r in receivers)
        return "\n".join([self.tip, *each, "Daily files from NASA's SPDF"])

    def folder(self, choice):
        return self.config["slug"]

    def request(self, choice, start, end, day):
        return (self.key, self._receivers(choice), start, end)

    def ask(self, request):
        _, receivers, start, end = request
        files = space.spacecraft_files(self.key, receivers, start, end)
        latest = None
        if not files:  # not published yet, or a gap?
            try:
                latest = space.latest_day(self.key, receivers[-1])
            except rdd.ArchiveUnreachable:
                pass
        return files, latest

    def estimate(self, answer, choice, start, end, on):
        files, _latest = answer
        sizes = {f["url"]: f["mb"] for f in files}  # (two receivers can share a file)
        there = {f["receiver"] for f in files}
        chosen = [r for r in self.config["receivers"] if r in self._receivers(choice)]  # (in the order the choice names them)
        with_files, without = ([self.config["receivers"][r]["label"] for r in chosen if (r in there) == has] for has in (True, False))
        return {"files": len(sizes), "spectra": len(with_files), "size_mb": sum(sizes.values()),
                "names": sorted(f["name"] for f in files), "labels": with_files, "without": without}

    def no_data(self, answer, choice, start, end, day):
        latest = answer[1] if answer else None
        name = self.name
        ended = [self.config["receivers"][r].get("last") for r in self._receivers(choice)]
        if all(ended) and start.date() > max(ended):
            label = " and ".join(self.config["receivers"][r]["label"] for r in self._receivers(choice))
            return f"{label} has no data after {max(ended):%Y-%m-%d}"
        if end.year < self.config["first_year"]:
            return f"{name}'s archive starts in {self.config['first_year']}"
        if latest is not None and start.date() > latest:
            return f"Not published yet: {name}'s archive ends on {latest:%Y-%m-%d} (the team publishes weeks to months later)"
        return f"The archive has no {name} file for this time range"

    def receivers(self, estimate):
        labels, without = estimate.get("labels", []), estimate.get("without", [])
        if len(labels) + len(without) < 2:  # (it is the one that was chosen)
            return ""
        return " and ".join(labels) + (f" · no file of {' and '.join(without)} for this time" if without else "")

    def download(self, p, **hooks):
        return space.spacecraft_spectra(
            self.key, self._receivers(p["choice"]), p["start"], p["end"], p["output_dir"],
            whole_day=p["whole_day"], keep_raw=p["keep_raw"], **hooks,
        )


SOURCES = {
    source.key: source
    for source in (
        Rstn(), Ecallisto(), OvroLwa(),
        Spacecraft("wind"), Spacecraft("stereo", picks="Spacecraft"), Spacecraft("psp"), Spacecraft("solo"),
    )
}
DEFAULT = "rstn"
