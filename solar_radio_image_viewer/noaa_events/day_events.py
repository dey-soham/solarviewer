"""
What happened on a day, as rows in order of time: NOAA's events, e-CALLISTO's
bursts and the CMEs, a burst that several places saw once. Then the day in one
line, what was on at a time of it, and what a class or a type means, in words.

A row is a dict: its ``kind`` and ``day``, its ``begin``, ``end`` and ``peak`` in
hours from 00:00 UTC (``None`` for one not told), what the table shows of it, and
its ``title`` ("M1.2 flare") and ``meaning`` for whoever does not read the codes.
"""

import re
from typing import NamedTuple

from ..solar_context.active_regions import region_number
from ..solar_context.archives import NotCovered
from ..solar_context.realtime_data import g_scale
from ..utils.words import grouped, superscript
from . import noaa_events as ne

EVENT_KINDS = {"xray": "X-ray", "optical": "H-alpha", "radio": "Radio", "cme": "CME", "other": "Other"}
# What a row says it is, where its kind alone would not be understood
KIND_NAMES = {"X-ray": "X-ray flare", "H-alpha": "H-alpha flare", "Radio": "Radio burst", "CME": "CME"}
TIME_MARKS = {"B": "<", "A": ">", "C": "~", "U": "~", "E": "~"}
MARK_WORDS = {"B": "before ", "A": "after ", "C": "about ", "U": "about ", "E": "about "}
MARKS_NOTE = "< before, > after, ~ uncertain"
MINUTE = 1 / 60
NEAR = 3 * MINUTE  # how far the ends of one burst are from each other in two lists
CME_SEEN = 1.0  # the hours after its first sight that a CME is on its way through the pictures
S1_PFU = 10.0  # protons from where NOAA counts a radiation storm

# What NOAA calls the kinds without a lane of their own: (what it is, what happened)
OTHERS = {
    "BSL": ("Surge", "A bright surge on the limb"),
    "DSF": ("Filament", "A filament that disappeared, often an eruption"),
    "EPL": ("Prominence", "An eruptive prominence on the limb"),
    "FIL": ("Filament", "A filament"),
    "FOR": ("Cosmic rays", "A Forbush decrease: fewer cosmic rays at the ground, behind a CME"),
    "GLE": ("Cosmic rays", "A ground-level event: solar particles that reached the ground"),
    "LPS": ("Loops", "A system of loop prominences, as after a large flare"),
    "PCA": ("Protons", "A polar cap absorption: solar protons that dim radio signals over the poles"),
    "SPY": ("Spray", "A spray: matter thrown out faster than it can fall back"),
}
RADIO_TYPES = {
    "I": "short narrow bursts of a noise storm over an active region",
    "II": "a slow drift to lower frequencies: a shock on its way out through the corona",
    "III": "a fast drift to lower frequencies: electrons on their way out along open field lines",
    "IV": "a broad continuum after a flare: electrons held in magnetic loops",
    "V": "a short continuum right after type III bursts",
    "VI": "a series of type III bursts over ten minutes or more",
    "VII": "a series of type III and V bursts over ten minutes or more",
    "CTM": "a broad continuum at low frequencies that lasts long",
}
STRENGTHS = {"1": "minor", "2": "significant", "3": "major"}
AREAS = {
    "S": "S a subflare, below 2 square degrees", "0": "0 a subflare, below 2 square degrees",
    "1": "1 an area of 2 to 5 square degrees", "2": "2 an area of 5 to 12 square degrees",
    "3": "3 an area of 12 to 25 square degrees", "4": "4 an area above 25 square degrees",
}  # fmt: skip
BRIGHTNESS = {"F": "F faint", "N": "N normal", "B": "B brilliant"}
LISTS_SEE = {"EOVSA": "A flare seen in microwaves. ", "STIX": "A flare in hard X-rays, seen from Solar Orbiter. "}
SFU = "1 sfu, a solar flux unit, is 10⁻²² W/m²/Hz"


# ---------------------------------------------------------------- the rows


def flare_size(label):
    """A flare class as a number, 0 for any other label."""
    found = re.fullmatch(r"([ABCMX])(\d+(?:\.\d+)?)", label or "")
    return 10.0 ** "ABCMX".index(found.group(1)) * float(found.group(2)) if found else 0


def flare_class(flux):
    """The class of an X-ray ``flux`` in W/m²: "C2.1"."""
    for letter, floor in (("X", 1e-4), ("M", 1e-5), ("C", 1e-6), ("B", 1e-7)):
        if flux >= floor:
            break
    else:
        letter, floor = "A", 1e-8
    return f"{letter}{int(flux / floor * 10 + 1e-6) / 10:.1f}"  # (cut, not rounded, as NOAA does)


def _hours(text):
    """Hours from 00:00 of a time field (0642, B0937, 13:16), or ``None``."""
    digits = ne._clock(text or "").replace(":", "")
    if len(digits) != 4 or not digits.isdigit():
        return None
    return int(digits[:2]) + int(digits[2:]) / 60


def clock_hours(when):
    """Hours from 00:00 of a datetime, to the second."""
    return when.hour + when.minute / 60 + when.second / 3600


def clock(hours, exact=False):
    """``hours`` from 00:00 as "13:16"; ``exact``: with its seconds, "13:26:41", if it has some."""
    seconds = round(hours * 3600) if exact else 60 * round(hours * 60)
    text = f"{seconds // 3600:02d}:{seconds // 60 % 60:02d}"
    return f"{text}:{seconds % 60:02d}" if seconds % 60 else text


def _time_text(text, marks=TIME_MARKS, none="—"):
    """HH:MM with the field's mark as a sign, "—" if there is none."""
    if _hours(text) is None:
        return none
    digits = ne._clock(text).replace(":", "")
    return f"{marks.get(text[0], '')}{digits[:2]}:{digits[2:]}"


def _frequency_text(event):
    """The location of an optical flare, the band of an X-ray or radio one."""
    value = event.location_or_freq
    if not value or value.strip("/") == "":
        return "—"
    if event.event_type == "XRA":
        return value.replace("-", "–").replace("A", " Å")
    if event.type_info.get("category") == "radio":
        parts = [grouped(int(p)) if p.isdigit() else p or "0" for p in value.split("-")]
        return f"{'–'.join(parts)} MHz"
    return value


def _with_power(text):
    """"8.3 × 10⁻³" of a list's "8.3E-03", with its digits; any other ``text`` as it is."""
    found = re.fullmatch(r"(\d+(?:\.\d+)?)E([-+]?\d+)", text)
    if found is None:
        return text
    digits, power = found.group(1), int(found.group(2))
    return f"{digits} × 10{superscript(power)}" if power else digits


def _class_and_detail(event):
    """The class the event's record gives it, and the rest of what it says. A
    burst at one frequency has a peak flux and no class."""
    first, *rest = event.particulars.split() or [""]
    if event.event_type == "XRA":
        rest = [f"{_with_power(rest[0])} J/m²"] if rest else []
    elif event.event_type in ("RBR", "RNS"):
        return "—", " ".join([f"{grouped(int(first))} sfu" if first.isdigit() else first, *rest]) or "—"
    elif event.event_type == "RSP" and first.startswith("II/") and rest and rest[0].isdigit():
        rest[0] = f"{grouped(int(rest[0]))} km/s"  # its shock's speed
    elif event.event_type not in ("FLA", "RSP"):
        return "—" if event.event_type == "CME" else event.event_type, event.particulars or "—"
    return first or "—", " ".join(rest) or "—"


def place_of(text):
    """The latitude and longitude on the Sun, in degrees with north and west
    positive, of a place as the lists write it, "S18W84"; ``None`` for anything
    else."""
    found = re.fullmatch(r"([NS])(\d\d)([EW])(\d{2,3})", text or "")
    if found is None:
        return None
    north, latitude, side, longitude = found.groups()
    return (1 if north == "N" else -1) * int(latitude), (1 if side == "W" else -1) * int(longitude)


def class_order(kind, text):
    """What the Class column sorts by: one kind after the other, so that the
    largest X-ray flare comes first or last of all, ``None`` for no class."""
    if text == "—":
        return None
    if kind == "X-ray":
        return 3, flare_size(text), text
    if kind == "H-alpha":  # S and 1 to 4 for its area, F, N or B for how bright it was
        return 2, 3 * "S1234".find(text[0]) + "FNB".find(text[1:2]), text
    return int(kind == "Radio"), 0, text


def _minutes_text(begin, end):
    """The length of what lasted from ``begin`` to ``end`` (hours)."""
    if begin is None or end is None:
        return "—"
    return f"{round((end - begin) % 24 * 60)} min"


def radio_type(text):
    """The type in a burst's class: "III" of "III/2", "" if it tells none."""
    found = re.match(r"(CTM|VII|VI|IV|V|I{1,3})(?![A-Z])", text or "")
    return found.group(1) if found else ""


def burst_name(class_text):
    """What a radio burst of the class "III/2", or one of none, is called."""
    kind = radio_type(class_text)
    if kind == "CTM":
        return "Radio continuum"
    return f"Type {kind} burst{'' if kind in ('II', 'IV', 'V') else 's'}" if kind else "Radio burst"


def _radio_title(event_type, class_text, frequency):
    if radio_type(class_text) or event_type not in ("RBR", "RNS"):
        return burst_name(class_text)
    name = "Radio noise storm" if event_type == "RNS" else burst_name("")
    return f"{name} at {frequency}" if frequency != "—" else name


def day_rows(events, bursts, cmes, day):
    """All that happened on ``day``, as rows for the table and the band, in
    order of time. CMEs of other days stay in the CMEs tab."""
    rows = []
    for event in events or ():
        kind = EVENT_KINDS.get(event.type_info.get("category"), "Other")
        begin, end = _hours(event.begin_time), _hours(event.end_time)
        class_text, detail = _class_and_detail(event)
        frequency = _frequency_text(event)
        marked = any((t or " ")[0] in TIME_MARKS for t in (event.begin_time, event.max_time, event.end_time))
        name = KIND_NAMES.get(kind) or OTHERS.get(event.event_type, ("Other",))[0]
        if event.event_type == "RNS":
            name = "Noise storm"
        place = event.observatory_name or "—"
        row = {
            "kind": kind,
            "day": day,
            "begin": begin,
            "end": end,
            "peak": _hours(event.max_time),
            "words": [_time_text(t, MARK_WORDS, "") for t in (event.begin_time, event.max_time, event.end_time)],
            "type": radio_type(class_text) if event.event_type == "RSP" else "",
            "places": [place],
            "group": event.event_id,  # NOAA counts all that one flare did under one number
            "values": [
                f"{_time_text(event.begin_time)} – {_time_text(event.end_time)}",
                _time_text(event.max_time),
                _minutes_text(begin, end),
                name,
                class_text,
                frequency,
                region_number(event.active_region, day) or "—",
                detail,
                place,
            ],
            "tooltips": {0: MARKS_NOTE} if marked else {},
            "tones": {4: event.flare_class_tone} if event.flare_class_letter in ("M", "X") else {},
            "label": (detail if kind == "Radio" and class_text == "—" else class_text).strip("—"),
        }
        row["title"], row["meaning"] = _event_words(event, kind, class_text, frequency)
        rows.append(row)
    seen = [_burst_row(burst, day) for burst in bursts or ()]
    rows += [cme_row(cme) for cme in cmes or () if cme.start_time.date() == day]
    rows += _not_seen_elsewhere(rows, seen)
    for row in rows:
        if row["meaning"]:
            row["tooltips"].setdefault(4, row["meaning"])
    rows.sort(key=lambda row: 99.0 if row["begin"] is None else row["begin"])
    return rows


def _event_words(event, kind, class_text, frequency):
    """What an event of NOAA's is, and what its class means."""
    if kind == "X-ray":
        return f"{class_text} flare" if flare_size(class_text) else "X-ray flare", class_meaning(class_text)
    if kind == "H-alpha":
        return f"{class_text} flare in H-alpha" if class_text != "—" else "Flare in H-alpha", class_meaning(class_text)
    if kind == "Radio":
        meaning = class_meaning(class_text)
        if event.event_type == "RBR":
            meaning = f"A burst at one radio frequency, with its peak flux. {SFU}."
        elif event.event_type == "RNS":
            meaning = f"A noise storm: hours to days of short bursts over an active region. {SFU}."
        return _radio_title(event.event_type, class_text, frequency), meaning
    if kind == "CME":
        return "CME", "A coronal mass ejection: a cloud of the corona thrown out into space."
    what = OTHERS.get(event.event_type)
    return (what[0], f"{what[1]}.") if what else (event.event_type, "")


def class_meaning(text):
    """What the class ``text`` means, "" for one that means nothing here."""
    size = flare_size(text)
    if size:
        power = -8 + "ABCMX".index(text[0])
        return (
            f"{text}: at its peak the X-rays at 1–8 Å reached {float(text[1:]):g} × 10{superscript(power)} "
            "W/m². A, B, C, M, X: each ten times the one before."
        )
    kind = radio_type(text)
    if kind:
        strength = STRENGTHS.get(text.partition("/")[2])
        name = "CTM" if kind == "CTM" else f"Type {kind}"
        return f"{name}: {RADIO_TYPES[kind]}." + (f" /{text.partition('/')[2]}: {strength}, of 1 to 3." if strength else "")
    if len(text) == 2 and text[0] in AREAS and text[1] in BRIGHTNESS:
        return f"{text}: {AREAS[text[0]]}, {BRIGHTNESS[text[1]]}, as seen in H-alpha."
    return ""


def station_burst(burst):
    """``burst`` of e-CALLISTO's list as the window with one station's spectrum
    takes it: its begin and end, what it is called, its stations."""
    begin, end = burst.span
    kind = burst.burst_type.strip("- ")  # the list has --- for a type not told
    label = " · ".join(part for part in (kind, burst.stations_text) if part)
    return begin, max(end, begin), label, ", ".join(burst.stations_list)


def _burst_row(burst, day):
    """One burst of e-CALLISTO's list."""
    begin, end = burst.span or (None, None)
    burst_type = burst.burst_type.strip("- ")  # the list has --- for a type not told
    stations = ", ".join(burst.stations_list) or ne.MANY_STATIONS
    return {
        "kind": "Radio",
        "day": day,
        "begin": begin,
        "end": end,
        "peak": None,
        "words": [_time_text(burst.begin_time, MARK_WORDS, ""), "", _time_text(burst.end_time, MARK_WORDS, "")],
        "type": radio_type(burst_type),
        "places": ["e-CALLISTO"],
        "group": "",
        "stations": burst.stations_text,
        "seen_by": station_burst(burst) if burst.span and burst.stations_list else None,
        "values": [
            f"{_time_text(burst.begin_time)} – {_time_text(burst.end_time)}", "—", _minutes_text(begin, end),
            KIND_NAMES["Radio"], burst_type or "—", "—", "—", "—",
            f"e-CALLISTO, {burst.stations_text}",
        ],
        "tooltips": {8: stations, **({0: MARKS_NOTE} if burst.end_time[0] in TIME_MARKS else {})},
        "tones": {},
        "label": burst_type,
        "title": _radio_title("RSP", burst_type, "—"),
        "meaning": class_meaning(burst_type),
    }


def cme_row(cme):
    """A CME, on the day it was first seen."""
    begin = cme.start_time.hour + cme.start_time.minute / 60
    detail = [f"{grouped(cme.speed)} km/s" if cme.speed else "Speed not measured"]
    if cme.source == "CDAW":
        detail.append("first seen in C2")
    return {
        "kind": "CME",
        "day": cme.start_time.date(),
        "of": cme,
        "begin": begin,
        "end": begin,
        "peak": None,
        "words": [f"{cme.start_time:%H:%M}", "", ""],
        "type": "",
        "places": ["LASCO" if cme.source == "CDAW" else "DONKI"],
        "group": "",
        "values": [
            f"{cme.start_time:%H:%M}", "—", "—", KIND_NAMES["CME"], "—", cme.source_location,
            cme.active_region or "—", ", ".join(detail), "LASCO" if cme.source == "CDAW" else "DONKI",
        ],
        "tooltips": {7: ", ".join(detail)},
        "tones": {},
        "label": grouped(cme.speed) if cme.speed else "",
        "size": f"{grouped(cme.speed)} km/s" if cme.speed else "",
        "title": "CME",
        "meaning": "A coronal mass ejection, at the time a coronagraph first saw it."
        + (" NASA's model has it reach Earth." if cme.is_earth_directed else ""),
    }


def list_row(flare, day):
    """A flare of the lists of EOVSA, STIX and HEK (day_records), on ``day``."""
    kind = flare["class"].lstrip("~")
    begin = flare["peak"] if flare["begin"] is None else flare["begin"]
    flux = " at ".join(filter(None, (flare["flux"], flare["frequency"])))
    return {
        "kind": "List",
        "day": day,
        "begin": begin,
        "end": flare["end"],
        "peak": flare["peak"],
        "words": ["" if hours is None else clock(hours % 24) for hours in (begin, flare["peak"], flare["end"])],
        "facts": [Fact(f"in {flare['list']}'s list"), *(Fact(text) for text in (flux, flare["detail"]) if text)],
        "spectrum": flare.get("image"),
        "label": kind,
        "title": kind if kind and not flare_size(kind) else f"{flare['class']} flare" if kind else "Flare",
        "meaning": LISTS_SEE.get(flare["list"], "") + class_meaning(kind),
    }


def region_row(name, place, meaning, day, rows):
    """The active region ``name`` ("AR13664"), there all of the ``day``, at
    ``place`` ("S18W83", "—" for one not told), with what of the day's ``rows``
    was of it, its largest flare first."""
    own = [row for row in rows if f"AR{row['values'][6]}" == name]
    own.sort(key=lambda row: (-flare_size(row["label"]), 24.0 if row["begin"] is None else row["begin"]))
    facts = [Fact(f"{row['title']} {row['words'][1] or row['words'][0]}".strip(), row["meaning"], row) for row in own]
    return {
        "kind": "Region",
        "day": day,
        "begin": None,
        "end": None,
        "peak": None,
        "words": ["", "", ""],
        "rows": own,
        "facts": facts or [Fact("Nothing that is listed for this day was of it")],
        "label": name,
        "title": name if place == "—" else f"{name} at {place}",
        "meaning": meaning,
    }


# ------------------------------------------- one burst that several places saw


def lasts(row):
    """From when to when ``row`` was on, in hours, ``None`` with no begin. One
    that runs past midnight has an end before its begin."""
    begin, end = row["begin"], row["end"]
    if begin is None:
        return None
    if row["kind"] == "CME":
        return begin, begin + CME_SEEN
    return begin, begin if end is None else end if end >= begin else 24.0


def _in_common(one, other):
    """Of two rows' times together, the part they have in common, 0 to 1; 0
    also where it is too little for them to be the same burst."""
    if not one["type"] or one["type"] != other["type"] or None in (lasts(one), lasts(other)):
        return 0
    (a0, a1), (b0, b1) = lasts(one), lasts(other)
    common = min(a1, b1) - max(a0, b0) + MINUTE  # (a time stands for all of its minute)
    share = common / (max(a1, b1) - min(a0, b0) + MINUTE)
    close = abs(a0 - b0) < NEAR + 1e-6 and abs(a1 - b1) < NEAR + 1e-6
    return share if common > 0 and (share > 0.5 or close) else 0


def _not_seen_elsewhere(rows, seen):
    """The bursts of ``seen`` that ``rows`` do not have. One of the same type at
    the same time is the same burst: its row keeps its own times and class, and
    names both who saw it."""
    alone = []
    for burst in seen:
        same = max(
            (row for row in rows if "e-CALLISTO" not in row["places"]), key=lambda row: _in_common(row, burst), default=None,
        )
        if same is None or not _in_common(same, burst):
            alone.append(burst)
            continue
        same["tooltips"][8] = (
            f"{same['values'][8]}: {time_words(same)}\ne-CALLISTO: {time_words(burst)}, {burst['tooltips'][8]}"
        )
        same["values"][8] = f"{same['values'][8]} and e-CALLISTO, {burst['stations']}"
        same["places"].append("e-CALLISTO")
        same["seen_by"] = burst["seen_by"]
    return alone


# ----------------------------------------------------------- the day in words


def time_words(row):
    """When ``row`` was, "13:18 to 13:34", with the marks of its times in words."""
    begin, _peak, end = row["words"]
    if not begin or not end or end == begin:
        return begin or end
    return f"{'from ' if begin.startswith(('before', 'after')) else ''}{begin} to {end}"


def _at(when):
    """``at 13:18``; a mark says it in its own way, ``before 13:18``."""
    return f"at {when}" if when[:1].isdigit() else when


def said(row):
    """``row`` in one breath: "M1.2 flare 13:18 to 13:34, peak 13:26", "CME at
    17:00, 2,010 km/s"."""
    when = time_words(row)
    more = [f"peak {row['words'][1]}" if row["words"][1] else "", row.get("size", "")]
    return ", ".join(filter(None, (f"{row['title']} {when if ' to ' in when else _at(when)}".strip(), *more)))


def said_at(row, hours):
    """``row`` as one says it at ``hours``, while it is on: "M1.2 flare since
    13:18 (peak 13:26)", "type III bursts 13:24 to 13:26"."""
    begin, peak, end = row["words"]
    if row["kind"] in ("X-ray", "H-alpha"):
        return f"{row['title']} since {begin}" + (f" ({'peak' if row['peak'] is None or row['peak'] >= hours else 'peaked'} {peak})" if peak else "")
    if row["kind"] == "CME":
        return ", ".join(filter(None, (f"CME first seen {begin}", row["size"])))
    if end == begin or not end:
        return f"{row['title']} {_at(begin)}"
    return f"{row['title']} {time_words(row)}"


def on_at(rows, hours):
    """The rows that were on at ``hours``, what matters most first: the largest
    flare, the radio bursts, the CMEs, then the rest."""
    order = {"X-ray": 0, "Radio": 1, "CME": 2, "H-alpha": 3}
    on = [row for row in rows if lasts(row) and lasts(row)[0] - 1e-6 <= hours < lasts(row)[1] + MINUTE - 1e-6]
    return sorted(on, key=lambda row: (order.get(row["kind"], 4), -flare_size(row["label"]), row["begin"]))


def around(rows, hours):
    """The row that ended last before ``hours`` and the one that begins next
    after it, ``None`` where there is none."""
    timed = [row for row in rows if lasts(row)]
    before = [row for row in timed if lasts(row)[1] < hours]
    after = [row for row in timed if lasts(row)[0] > hours]
    return max(before, key=lambda row: lasts(row)[1], default=None), min(after, key=lambda row: row["begin"], default=None)


def value_at(values, hours, reach):
    """The value of a day's evenly spaced ``values`` at ``hours``, or, in a gap,
    the nearest no more than ``reach`` hours away; ``None`` with none so near."""
    if not values:
        return None
    per_hour = len(values) / 24
    here = min(int(hours * per_hour), len(values) - 1)
    for off in range(int(reach * per_hour) + 1):
        for index in (here - off, here + off):
            if 0 <= index < len(values) and values[index] is not None:
                return values[index]
    return None


def length(seconds):
    """A length of time in words: "48 s", "76 min", "3 h 10 min"."""
    seconds = round(seconds)
    if seconds < 120:
        return f"{seconds} s"
    hours, minutes = divmod(round(seconds / 60), 60)
    return f"{hours * 60 + minutes} min" if hours < 2 else f"{hours} h" + (f" {minutes} min" if minutes else "")


class Fact(NamedTuple):
    """Something that was so at a time: in words, what they mean, and where
    more of it is: a row, or the name of a page."""

    text: str
    tip: str = ""
    row: object = None
    page: str = ""


def facts_of(row):
    """Where the event ``row`` was, and who saw it."""
    if "facts" in row:
        return row["facts"]
    region, place, seen = row["values"][6], row["values"][5], row["values"][8]
    facts = []
    if region != "—":
        facts.append(Fact(f"AR{region}", "Its active region, among those of the day", page="Regions"))
    if place != "—" and row["kind"] != "X-ray":
        facts.append(Fact(place))
    arrival = getattr(row.get("of"), "arrival_str", "—")
    if arrival != "—":
        facts.append(Fact(f"at the Earth {arrival}", "When NASA's model run has it arrive"))
    return [*facts, Fact(seen, row["tooltips"].get(8, ""))]


def largest(rows):
    """The strongest flare of ``rows`` and the fastest CME: where one begins on
    a day one knows nothing of."""
    flares = [row for row in rows if row["kind"] == "X-ray" and flare_size(row["label"])]
    cmes = [row for row in rows if row["kind"] == "CME" and row["of"].speed]
    found = [max(flares, key=lambda row: flare_size(row["label"]), default=None),
             max(cmes, key=lambda row: row["of"].speed, default=None)]
    return [Fact(said(row), row["meaning"], row) for row in found if row is not None]


def facts_at(rows, records, flux, hours):
    """What was on at ``hours`` of the day of ``rows``: its events, and from the
    day's ``records`` (key -> record) and the X-ray ``flux`` of each of its
    minutes the wind, and storms of protons or in the Earth's field. Where no
    event was on, the one before and the one after."""
    on = on_at(rows, hours)
    facts = [Fact(said_at(row, hours), row["meaning"], row) for row in on]
    if not on and rows:
        facts = [Fact("No event was on")] + [
            Fact(f"{word}: {said(row)}", row["meaning"], row)
            for word, row in zip(("the last", "the next"), around(rows, hours)) if row is not None
        ]
    level = value_at(flux, hours, 2 * MINUTE)
    if level and level > 0 and not any(row["kind"] == "X-ray" for row in on):
        facts.append(Fact(f"X-rays at {flare_class(level)}", "The level of the GOES X-ray flux at 1–8 Å, as a flare's class"))
    records = {key: record for key, record in records.items() if record and "said" not in record}
    protons = value_at(records.get("protons", {}).get("values"), hours, 0.25)
    if protons is not None and protons >= S1_PFU:
        level = sum(protons >= S1_PFU * 10**n for n in range(5))
        facts.append(Fact(
            f"protons {protons:.0f} pfu, S{level}",
            "Solar protons above 10 MeV. pfu: protons/cm²/s/sr. NOAA counts a radiation storm from 10 pfu, S1, to S5",
        ))
    wind = value_at(records.get("wind", {}).get("speed"), hours, 0.5)
    if wind is not None:
        facts.append(Fact(f"wind {grouped(wind)} km/s", "The solar wind's speed near the Earth. It left the Sun days before", page="Indices"))
    kp = value_at(records.get("kp", {}).get("kp"), hours, 0)
    if kp is not None and g_scale(kp):
        facts.append(Fact(
            f"Kp {kp:.0f}, G{g_scale(kp)}", "Kp, how disturbed the Earth's field is, 0 to 9. A geomagnetic storm, G1 to G5, begins at 5",
            page="Indices",
        ))
    return facts


def _count(number, one, more=None):
    return f"{number or 'no'} {one if number == 1 else more or one + 's'}"


def headline(rows, events, regions, cmes, conditions, day):
    """The day's facts, the most telling first: "9 flares, strongest X8.7", "3
    radio bursts", "2 CMEs, 1 towards Earth", and what else is known of it. A
    list that is ``None``, or that does not reach to ``day``, says nothing."""
    parts = []
    flares = [row for row in rows if row["kind"] == "X-ray"]
    radio = [row for row in rows if row["kind"] == "Radio"]
    of_day = None if cmes is None or isinstance(cmes, NotCovered) else [c for c in cmes if c.start_time.date() == day]
    listed = events is not None and not isinstance(events, ne.EmptyList)
    if listed and not flares and not radio and of_day == []:
        parts.append("no flares, radio bursts or CMEs")
    else:
        if listed:
            strongest = max((row["values"][4] for row in flares), key=flare_size, default="")
            parts.append(_count(len(flares), "flare") + (f", strongest {strongest}" if flare_size(strongest) else ""))
        if listed or radio:
            parts.append(_count(len(radio), "radio burst"))
        if of_day is not None:
            earthwards = sum(1 for cme in of_day if cme.is_earth_directed)
            parts.append(_count(len(of_day), "CME") + (f", {earthwards} towards Earth" if earthwards else ""))
    in_h_alpha = sum(row["kind"] == "H-alpha" for row in rows)
    if in_h_alpha:
        parts.append(_count(in_h_alpha, "flare in H-alpha", "flares in H-alpha"))
    if regions is not None and not isinstance(regions, NotCovered):
        parts.append(_count(len(regions), "active region"))
    if conditions and conditions.f107_flux:
        parts.append(_count(conditions.f107_flux.sunspot_number, "sunspot"))
        parts.append(f"F10.7 {conditions.f107_flux.flux_value:.0f} sfu")
    if parts:
        parts[0] = parts[0][:1].upper() + parts[0][1:]
    return parts


def band_lanes(rows):
    """``rows`` by lane of the day band."""
    lanes = {}
    for row in rows:
        if row["begin"] is None or row["kind"] == "Other":
            continue
        # An event that runs past midnight has an end before its begin
        end = row["end"] if row["end"] is not None and row["end"] >= row["begin"] else 24.0
        if row["end"] is None:
            end = row["begin"]
        tip = f"{said(row)} · {row['values'][8]}"
        lanes.setdefault(row["kind"], []).append((row["begin"], end, row["peak"], row["label"], tip, row))
    return lanes
