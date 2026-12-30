"""
What the Solar activity window does with the day's records: asks for them
behind everything else, and shows each where it belongs: the protons on the day
band, the indices on the page Indices and the flare lists on theirs.
"""

import re
from datetime import datetime, timezone

from PyQt5.QtWidgets import QButtonGroup, QLabel, QPushButton, QVBoxLayout

from ..solar_context.realtime_data import SolarWindData, storm_words
from ..ui.download_parts import abandon
from ..ui.styles import SPACE_L, SPACE_S
from ..ui.value_rows import true_minus
from ..ui.widgets import segmented
from ..utils.words import counted, grouped
from . import pages
from .day_events import flare_size, list_row
from .indices_view import kp_text, storm_tone
from .large_view import FullImageViewer
from .radio_spectra_tab import NOT_FETCHED, hhmm
from .widgets import EventTable, source_note
from .workers import DayRecords

LIST_COLUMNS = ["Peak (UTC)", "Time (UTC)", "List", "Class", "Peak flux", "Peak frequency", "Spectrum", "Detail"]
SPECTRUM_COLUMN = LIST_COLUMNS.index("Spectrum")
LISTS = {
    "All": "What all three lists have for this day",
    "EOVSA": "Flares in microwaves, from the Expanded Owens Valley Solar Array",
    "STIX": "Flares in hard X-rays, from Solar Orbiter, which can look at another side of the Sun",
    "HEK": "Coronal waves and eruptions of filaments, from the Heliophysics Event Knowledgebase",
}
ALL_LISTS, *LIST_NAMES = LISTS
LIST_KEYS = ("eovsa", "stix", "hek")
LIST_CREDITS = (
    'Data sources: <a href="https://ovsa.njit.edu/eovsadata/">EOVSA</a> (NJIT), '
    '<a href="https://datacenter.stix.i4ds.net/">STIX Data Center</a> (Solar Orbiter), '
    '<a href="https://www.lmsal.com/hek/">Heliophysics Event Knowledgebase</a>'
)
STIX_NOTE = (
    "STIX looks from Solar Orbiter, so it can see flares GOES cannot, and its times can differ from "
    "Earth's by the light travel time. ~\u00a0marks STIX's own estimate of a class. GOES at peak is GOES's level "
    "at that minute, whatever made it."
)
SPECTRUM_TIP = "Open this flare's dynamic spectrum, from the EOVSA archive"
FLARE_NOTE = "The dynamic spectrum of the flare: Expanded Owens Valley Solar Array (EOVSA), NJIT"
FETCHING = "Fetching…"
FLARE_TONES = {"M": "warning", "X": "error"}


def _span_text(row):
    begin, end = row.get("begin"), row.get("end")
    if begin is None:
        return "—"
    begin = hhmm(begin % 24)
    return begin if end is None else f"{begin} – {hhmm(end % 24)}"


def wind_summary(wind):
    """The day's wind in a card's words: {key: text}, {key: tone}."""

    def known(name):
        return [value for value in wind[name] if value is not None]

    speed, density, bz, temperature = known("speed"), known("density"), known("bz"), known("temperature")
    texts = {
        "speed": f"mean {sum(speed) / len(speed):.0f}, max {grouped(max(speed))} km/s" if speed else "—",
        "density": f"mean {sum(density) / len(density):.1f}, max {max(density):.1f} cm⁻³" if density else "—",
        "bz": f"lowest {true_minus(f'{min(bz):.1f}')} nT" if bz else "—",
        "temperature": f"mean {sum(temperature) / len(temperature):,.0f} K" if temperature else "—",
        "status": "—",
    }
    tone = None
    if speed:
        category = SolarWindData(None, max(speed), 0, 0).speed_category
        texts["status"] = f"{category} speed"
        tone = {"High": "error", "Elevated": "warning"}.get(category)
    return texts, tone


class DayRecordsMixin:
    """Mixed into :class:`NOAAEventsViewer`.

    Host attributes/methods used: ``begin_job``, ``choose``, ``chosen``,
    ``day_band``, ``end_job``, ``image_viewers``, ``shown_date``,
    ``_cancel_goes_day``, ``_cleanup_viewer``, ``_go_to_event``, ``_offer_menu``,
    ``_say_moment`` and the Indices page's strips and cards.
    """

    # The page Flare lists

    def _create_lists_view(self, page):
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, SPACE_L, 0)
        layout.setSpacing(SPACE_S)
        self.list_group = QButtonGroup(self)
        buttons = []
        for text, tip in LISTS.items():
            button = QPushButton(text)
            button.setAutoDefault(False)
            button.setToolTip(tip)
            button.setCheckable(True)
            button.setChecked(text == ALL_LISTS)
            self.list_group.addButton(button)
            buttons.append(button)
        self.list_group.buttonClicked.connect(lambda button: self._filter_lists())
        self.list_filter = segmented(buttons)
        self.pages.give(pages.LISTS, self.list_filter)

        self.lists_table = EventTable(LIST_COLUMNS, page, open_column=SPECTRUM_COLUMN)
        self.lists_table.give_way = (LIST_COLUMNS.index("Detail"),)
        self.lists_table.event_chosen.connect(self.choose)
        self.lists_table.opened.connect(self._open_flare)
        self._offer_menu(self.lists_table)
        layout.addWidget(self.lists_table, 1)

        self.lists_note = QLabel()
        self.lists_note.setObjectName("Hint")
        self.lists_note.setWordWrap(True)
        self.lists_note.hide()
        layout.addWidget(self.lists_note)
        layout.addWidget(source_note(LIST_CREDITS))

    def _filter_lists(self):
        chosen = self.list_group.checkedButton().text()
        table = self.lists_table
        for row in range(table.rowCount()):
            table.setRowHidden(row, chosen != ALL_LISTS and table.item(row, 2).text() != chosen)
        if table.rowCount():
            table.set_empty_text(f"Nothing from {chosen} on this day")
        table._show_empty_note()

    def _open_flare(self, row):
        """Its spectrum, or, of a flare without one, its time."""
        flare = self.lists_table.event_of(row)
        if flare["spectrum"]:
            self.show_flare_spectrum(flare)
        else:
            self._go_to_event(flare)

    def show_flare_spectrum(self, flare):
        peak = hhmm(flare["peak"])
        self._show_window(FullImageViewer(
            None, "Flare in microwaves", flare["spectrum"], when=f"{flare['day']} {peak} UTC", note=FLARE_NOTE,
            file_name=f"EOVSA_flare_{flare['day']:%Y%m%d}_{re.sub('[^0-9]', '', peak)}.png",
        ))

    def _show_lists(self):
        table = self.lists_table
        rows, said = [], []
        for key, name in zip(LIST_KEYS, LIST_NAMES):
            record = self.day_records.get(key)
            if record is None:
                continue
            if "said" in record:
                said.append(f"{record['said'] or f'{name} has nothing for this date'}.")
                continue
            rows += record["rows"]
            count = len(record["rows"])
            if key != "hek":
                said.append(
                    f"{name} lists {counted(count, 'flare')}."
                    if count else f"{name} lists no flares on this date."
                )
            if key == "stix" and record["rows"]:
                said.append(STIX_NOTE)
            if key == "hek":
                said.append(self._hek_sentence(record))
        rows.sort(key=lambda row: row["peak"])
        was = self.chosen if self.chosen is not None and self.chosen["kind"] == "List" else None
        table.clear_rows()
        with table.filling():
            for row in rows:
                tone = FLARE_TONES.get(row["class"].lstrip("~")[:1])
                image = row.get("image")
                table.add_event_row(
                    [
                        hhmm(row["peak"]), _span_text(row), row["list"], row["class"] or "—", row["flux"] or "—",
                        row["frequency"] or "—", "Open" if image else "—", row["detail"] or "—",
                    ],
                    {3: tone, SPECTRUM_COLUMN: "accent_text" if image else None},
                    {SPECTRUM_COLUMN: f"{SPECTRUM_TIP} (Enter)", 7: row["detail"]} if image else {7: row["detail"]},
                    {0: row["peak"], 3: flare_size(row["class"].lstrip("~")) or None},
                    list_row(row, self.shown_date),
                )
        table.hide_empty_columns()
        self._say_lists_empty()
        self._filter_lists()
        if was is not None:  # (each list that comes in fills the table anew)
            self.choose(next((e for e in map(table.event_of, range(table.rowCount())) if e == was), None))
        features = (self.day_records.get("hek") or {}).get("features") or ()
        self._say_of_lists(
            " ".join(part for part in said if part),
            "\n".join(f"{feature['name'].capitalize()}: {', '.join(feature['where'])}" for feature in features),
        )

    def _say_of_lists(self, text, tip=""):
        """What is under the table, which has that line as well while there is nothing to say."""
        self.lists_note.setText(text)
        self.lists_note.setToolTip(tip)
        self.lists_note.setVisible(bool(text))

    def _say_lists_empty(self, ended=False):
        """What the table says with no row in it. ``ended``: no other list is
        on its way."""
        lists = [self.day_records[key] for key in LIST_KEYS if key in self.day_records]
        failed = sum(bool(record.get("trouble")) for record in lists)
        if not lists or (len(lists) < len(LIST_KEYS) and not ended):
            text = NOT_FETCHED if ended else FETCHING
        elif failed == len(lists):
            text = "The flare lists could not be reached"
        elif failed:
            text = "Nothing in the lists that could be reached"
        else:
            text = "Nothing in the flare lists for this day"
        self.lists_table.set_empty_text(text)
        self.pages.offer(pages.LISTS, bool(self.lists_table.rowCount()) or text == FETCHING)

    @staticmethod
    def _hek_sentence(record):
        parts = [
            f"{feature['count']} {feature['name'].rstrip('s') if feature['count'] == 1 else feature['name']}"
            f" ({feature['method']})"
            for feature in record["features"]
        ]
        waves = len(record["rows"])
        if not parts:
            return "" if waves else "HEK has no features for this date."
        return f"HEK at 12:00 UTC: {', '.join(parts)}."

    # Asking

    def _ask_day_records(self, day, only_cached):
        self._leave_day_records()
        self.day_records = {}
        self._clear_record_views(FETCHING if not only_cached else "")
        self.records_worker = DayRecords(day, only_cached)
        self.records_worker.found.connect(self._on_day_record)
        self.records_worker.finished.connect(lambda worker=self.records_worker: self._on_records_ended(worker))
        if not only_cached:
            self.begin_job("records", "Fetching indices and lists…", self._cancel_day_records)
        self.records_worker.start()

    def _leave_day_records(self):
        worker, self.records_worker = self.records_worker, None
        if worker is not None:
            abandon(worker)
            self.end_job("records")

    def _records_stopped(self):
        self._leave_day_records()
        self._say_not_fetched()

    def _cancel_day_records(self):
        self._records_stopped()
        self._cancel_goes_day()

    def _on_records_ended(self, worker):
        if self.records_worker is worker:
            self._records_stopped()

    def _say_not_fetched(self):
        """A date shown from the cache asks no archive, and a cancel stops
        asking: what is not here says so, not that it is on its way."""
        missing = {
            "protons": lambda: self.day_band.set_protons_text(NOT_FETCHED),
            "kp": lambda: self.indices.kp.clear(NOT_FETCHED),
            "dst": lambda: self.indices.dst.clear(NOT_FETCHED),
            "wind": lambda: [strip.clear(NOT_FETCHED) for strip in self.indices.strips[2:]],
        }
        for key, say in missing.items():
            if key not in self.day_records:
                say()
        if not self.lists_table.rowCount():
            self._say_lists_empty(ended=True)

    def _clear_record_views(self, text=""):
        self.day_records = {}
        self.day_band.set_protons_text(text)
        self.indices.clear(text)
        self.lists_table.clear_rows()
        self._say_of_lists("")
        self.lists_table.set_empty_text(text)
        self.wind_card.hide()
        self.forecast_card.hide()
        self.records_status.setText("")

    def _on_day_record(self, day, key, record):
        if day != self.shown_date:
            return  # the date has changed since
        self.day_records[key] = record
        if key in LIST_KEYS:
            self._show_lists()
        else:
            getattr(self, f"_show_{key}_record")(record)
            self._say_record_status()
            self._say_moment()  # (with the wind, and storms, at the time marked)

    # Each record in its place

    def _show_protons_record(self, record):
        if "said" in record:
            self.day_band.set_protons_text(record["said"])
        else:
            self.day_band.set_protons(record)

    def _show_kp_record(self, record):
        strip = self.indices.kp
        if "said" in record:
            kp = getattr(getattr(self, "shown_conditions", None), "kp_index", None)
            if kp is not None and kp.kp_values:  # SWPC's estimate, the card has it already
                strip.set_values((list(kp.kp_values) + [None] * 8)[:8], None)
                return
            strip.clear(record["said"], record.get("trouble", False))
            return
        strip.set_values(record["kp"], record["hp30"])
        known = [value for value in record["kp"] if value is not None]
        peak = max(known)
        self.geomagnetic.say("Kp average", f"{sum(known) / len(known):.1f}")
        self.geomagnetic.say("3-hour Kp values", " ".join(kp_text(value) for value in known))
        self.geomagnetic.say("Storm level", storm_words(peak), tone=storm_tone(peak))
        if record["ap"] is not None:
            self.geomagnetic.say("Ap index", f"{record['ap']:.0f}")

    def _show_dst_record(self, record):
        strip = self.indices.dst
        if "said" in record:
            strip.clear(record["said"], record.get("trouble", False))
        else:
            strip.set_values(record["values"], 60)

    def _show_wind_record(self, record):
        strips = self.indices.speed, self.indices.density, self.indices.bz
        if "said" in record:
            for strip in strips:
                strip.clear(record["said"], record.get("trouble", False))
            self.wind_card.hide()
            return
        for strip, name in zip(strips, ("speed", "density", "bz")):
            if any(value is not None for value in record[name]):
                strip.set_values(record[name], 1)
            else:
                strip.clear("No values in this record for this date")
        texts, tone = wind_summary(record)
        self.wind.say("Speed", texts["speed"])
        self.wind.say("Density", texts["density"])
        self.wind.say("Bz (GSM)", texts["bz"])
        self.wind.say("Temperature", texts["temperature"])
        self.wind.say("Status", texts["status"], tone=tone)
        self.wind_card.show()

    def _show_forecast_record(self, record):
        today = datetime.now(timezone.utc).date()
        if "said" in record or not record.get("days") or self.shown_date != today:
            self.forecast_card.hide()  # (a forecast saved on another day stays there)
            return
        self.forecast.say("Issued", f"{record['issued']} UTC")
        self.forecast.say("For", ", ".join(record["days"]))
        self.forecast.say("Largest Kp", ", ".join(f"{value:.2f}" for value in record["kp"]))
        for name, key in (("S1 or greater", "s1"), ("R1–R2", "r1"), ("R3 or greater", "r3")):
            self.forecast.say(name, ", ".join(record[key]))
        self.forecast_card.show()

    def _say_record_status(self):
        """Whose each number is and how final it is, in one line."""
        parts = []
        protons = self.day_records.get("protons") or {}
        if "values" in protons:
            lower = " (reads lower)" if protons.get("note") else ""
            parts.append(f"Protons: {protons['satellite']}{lower}, {protons['source']}")
        kp = self.day_records.get("kp") or {}
        if "kp" in kp:
            parts.append(f"Kp: GFZ Potsdam, {kp['status']}")
        elif getattr(getattr(self, "shown_conditions", None), "kp_index", None) is not None:
            parts.append("Kp: NOAA SWPC estimate")
        dst = self.day_records.get("dst") or {}
        if "values" in dst:
            parts.append(f"Dst: WDC Kyoto, {dst['tier']}")
        wind = self.day_records.get("wind") or {}
        if "speed" in wind:
            craft = f", {wind['spacecraft']}" if wind["spacecraft"] else ""
            parts.append(f"Wind: {wind['source']}{craft}, {wind['place']}")
        self.records_status.setText(" · ".join(parts))
