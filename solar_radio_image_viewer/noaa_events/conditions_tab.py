"""
The pages Regions and Indices of the Solar activity window: the active regions,
the geomagnetic, solar wind and solar indices, and the X-ray curve.
"""

import logging
from datetime import datetime, time, timedelta

from PyQt5.QtCore import QEvent, QObject, Qt
from PyQt5.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QStackedLayout, QVBoxLayout, QWidget
from ..solar_context.active_regions import RISK_LEVELS, region_number
from ..solar_context.archives import NotCovered
from ..ui.busy import busy
from ..ui.download_parts import abandon
from ..ui.errors import show_error
from ..ui.messages import toast
from ..ui.plot_theme import figure_toolbar, follow_theme
from ..ui.styles import CONTROL_HEIGHT, SPACE_L, SPACE_M, SPACE_S, SPACE_XS, themed
from ..ui.value_rows import ValueRows
from ..ui.widgets import ScrollPage, empty_note, kicker, quiet_button

from .day_events import flare_class, region_row
from .indices_view import IndicesPanel, kp_text, storm_tone
from .large_view import OwnWindow
from .widgets import EventTable, set_source_note, source_note
from .workers import GOESPlotWorker

logger = logging.getLogger(__name__)

NOT_IN_LIST = "Not listed"
NOT_IN_LIST_TIP = "Not in the day's list of regions, only in its list of events"
LEAST_ROWS = 6  # of the regions table, header included
CARD_WIDTH = 240  # the least for a card of the page Indices, in pixels
RISK_TONES = {"Very high": "error", "High": "warning"}
REGION_COLUMNS = [
    "Region", "Location", "Area (MSH)", "McIntosh", "Magnetic class", "Flares", "C flare", "M flare", "X flare", "Forecast",
]
CHANCE_TIP = "The chance of a flare of this class from the region, in SolarMonitor's forecast for the day"
REGION_TIPS = {
    "Location": "Where it was at 00:00: degrees north or south, and east or west of the middle of the disk",
    "Area (MSH)": "The area of its spots, in millionths of the solar hemisphere",
    "McIntosh": "The class of its group of spots. Hold the pointer over one for what the letters say",
    "Magnetic class": "How the two polarities lie in its group of spots. Beta-Gamma-Delta is the most tangled",
    "Flares": "How many X-ray flares of the day the event list gives to the region",
    "C flare": CHANCE_TIP,
    "M flare": CHANCE_TIP,
    "X flare": CHANCE_TIP,
    "Forecast": "The three chances in a word: Very high from X 10%, High from M 50%, Moderate from M 20%, "
                "Low from C 50%, Quiet below",
}
# The rows of the cards on the page Indices, and what each says
GEOMAGNETIC = {
    "Ap index": "How disturbed the Earth's magnetic field was over the day, 0 to 400: up to 7 is quiet, "
                "from 30 a storm, from 100 a severe one",
    "Kp average": "The mean of the day's eight values of Kp",
    "Storm level": "By the largest Kp: 5 is G1, a minor storm, and 9 is G5, an extreme one",
    "3-hour Kp values": "Kp for every three hours from 00:00 on, 0 to 9: 3- is a third below 3, 3+ a third above it",
}
WIND = {
    "Speed": "How fast the solar wind came: 300 to 400 km/s is usual, and more after a CME or from a coronal hole",
    "Density": "Protons in a cubic centimetre of the solar wind: about 5 are usual",
    "Bz (GSM)": "The part of the wind's magnetic field that points north. The further below 0, the more of "
                "the wind's energy gets into the Earth's field",
    "Temperature": "Of the protons in the solar wind",
    "Status": "By the largest speed: Slow below 350 km/s, Normal, Elevated from 500, High from 700",
}
SOLAR = {
    "10.7 cm flux": "The Sun's radio flux at 2.8 GHz, F10.7: 70 sfu on a quiet Sun, over 200 on an active one",
    "Sunspot number": "Ten for each group of spots and one for each spot",
    "Sunspot area": "Of all spots together, in millionths of the Sun's visible half (MSH)",
    "Activity level": "By the 10.7 cm flux: Very low below 70 sfu, Low, Moderate from 90, Elevated from 120, "
                      "High from 150, Very high from 200",
}
FORECAST = {
    "Issued": "When NOAA's Space Weather Prediction Center (SWPC) wrote it",
    "For": "The days it is for. The values below are in their order",
    "Largest Kp": "How disturbed the Earth's magnetic field will be: 5 and more is a storm",
    "S1 or greater": "The chance of a storm of solar protons, 10 pfu or more above 10 MeV",
    "R1–R2": "The chance of a radio blackout by a flare of class M",
    "R3 or greater": "The chance of a strong one, by a flare of class X",
}
REGIONS_NOT_FETCHED = "The regions of this day are not fetched"
NO_FORECAST = "The flare forecast could not be fetched. Fetch again (F5) asks for it"
INDEX_CREDITS = (
    'Data sources: <a href="https://kp.gfz-potsdam.de/">GFZ Potsdam</a> (Kp, Hp30, Ap, CC BY 4.0), '
    '<a href="https://wdc.kugi.kyoto-u.ac.jp/dstdir/">WDC Kyoto</a> (Dst), '
    '<a href="https://omniweb.gsfc.nasa.gov/">NASA OMNI</a> via CDAWeb, '
    '<a href="https://www.spaceweather.gov/">NOAA SWPC</a> via '
    '<a href="https://iswa.gsfc.nasa.gov/">CCMC iSWA</a> (protons, real-time wind), '
    '<a href="https://www.ncei.noaa.gov/products/goes-space-environment-monitor">NOAA NCEI</a>'
)


def region_key(number):
    """The event lists give a region's last four digits, the region lists may
    give five."""
    return str(number).strip()[-4:]


def region_flares(events):
    """The events of a day by region: {key: (X-ray classes, H-alpha classes,
    a location)}."""
    regions = {}
    for event in events or ():
        if not event.active_region:
            continue
        xray, optical, location = regions.setdefault(region_key(event.active_region), ([], [], [None]))
        if event.event_type == "XRA":
            xray.append(event.flare_class or "?")
        elif event.event_type == "FLA":
            optical.append(event.optical_class or "?")
            location[0] = location[0] or event.location_or_freq
    return regions


def _values_card(title, names, cards):
    """A card headed ``title``, the next of the ``cards``, with a row for each of
    ``names``, {name: its tooltip}; the card and its rows."""
    card = QFrame()
    card.setObjectName("Card")
    cards.add(card)
    layout = QVBoxLayout(card)
    layout.setContentsMargins(SPACE_M, SPACE_S, SPACE_M, SPACE_XS)
    layout.setSpacing(SPACE_XS)
    layout.addWidget(kicker(title))
    rows = ValueRows({name: name for name in names}, names)
    layout.addWidget(rows)
    layout.addStretch()
    return card, rows


class _Cards(QWidget):
    """Cards beside each other, in rows of two where they would be too narrow."""

    def __init__(self):
        super().__init__()
        self._cards, self._laid = [], None
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setSpacing(SPACE_M)

    def add(self, card):
        card.setParent(self)
        self._cards.append(card)

    def event(self, event):
        """A card came or went, or there is another width for them."""
        if event.type() in (QEvent.LayoutRequest, QEvent.Resize, QEvent.Show):
            shown = [card for card in self._cards if not card.isHidden()]
            columns = len(shown) if self.width() >= len(shown) * CARD_WIDTH else 2
            if (shown, columns) != self._laid:
                self._laid = shown, columns
                for card in self._cards:
                    self._grid.removeWidget(card)
                for number, card in enumerate(shown):
                    self._grid.addWidget(card, *divmod(number, columns))
                for column in range(len(self._cards)):
                    self._grid.setColumnStretch(column, column < columns)
        return super().event(event)


class _StripsOverCards(QObject):
    """The ``strips`` of the indices over the cards ``below`` them, on ``page``.
    In a low window the strips give way first; then the cards scroll."""

    def __init__(self, page, strips, below):
        super().__init__(page)
        self._page, self._strips, self._below = page, strips, below
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE_S)
        over = QHBoxLayout()
        over.setContentsMargins(0, 0, SPACE_L, 0)
        over.addWidget(strips)
        layout.addLayout(over)
        self._cards = ScrollPage(below)
        self._cards.verticalScrollBar().rangeChanged.connect(self._take_keys)
        layout.addWidget(self._cards, 1)  # (the strips keep the time column whole)
        page.installEventFilter(self)
        below.installEventFilter(self)

    def _take_keys(self, *_range):
        """Nothing on the cards takes the keys: Tab comes to them to scroll them."""
        self._cards.setFocusPolicy(Qt.TabFocus if self._cards.scrolls() else Qt.NoFocus)

    def _fit(self):
        inside = self._below.layout()
        bar = SPACE_L - inside.contentsMargins().right()  # (what the scroll bar has of the margin)
        self._strips.fit(self._page.height() - SPACE_S - inside.heightForWidth(self._page.width() - bar))
        self._page.layout().activate()  # (at once, or a scroll bar shows for a moment)

    def eventFilter(self, watched, event):
        """The page got another size; or a card came, or a longer text."""
        if event.type() == (QEvent.Resize if watched is self._page else QEvent.LayoutRequest):
            self._fit()
        return super().eventFilter(watched, event)


class ConditionsTabMixin:
    """Builds and fills the pages Regions and Indices.

    Mixed into :class:`NOAAEventsViewer`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_cleanup_viewer``, ``_day_text``, ``_mark_regions``, ``_offer_menu``,
    ``begin_job``, ``choose``, ``chosen``, ``day_axis``, ``end_job``, ``events``,
    ``events_rows``, ``goes_worker``, ``image_viewers``, ``pages``,
    ``plot_goes_btn``, ``regions``, ``selected_date``, ``shown_date``,
    ``update_job``
    """

    def _create_regions_view(self, page):
        """The day's regions, on a ``page`` that scrolls in a low window."""
        layout = QVBoxLayout(page.widget())
        layout.setContentsMargins(0, 0, SPACE_L, 0)
        layout.setSpacing(SPACE_S)
        self.ar_table = EventTable(REGION_COLUMNS, page.widget(), tips=REGION_TIPS)
        self.ar_table.setMinimumHeight(LEAST_ROWS * CONTROL_HEIGHT)
        self.ar_table.event_chosen.connect(self.choose)
        self._offer_menu(self.ar_table)
        self.pages.give("Regions", quiet_button("Show all on your image", self._mark_regions))
        self.pages.offer("Regions", False)
        layout.addWidget(self.ar_table, 1)

        self.ar_info_label = QLabel()
        self.ar_info_label.setObjectName("Hint")
        self.ar_info_label.hide()
        layout.addWidget(self.ar_info_label)

        layout.addWidget(source_note(
            'Data sources: <a href="https://solarmonitor.org/">SolarMonitor.org</a> '
            "(NOAA/SWPC Solar Region Summary and ARM Flare Forecasts)"
        ))

    def _create_indices_view(self, page):
        """The day's indices on the time column, over the cards that sum them up;
        of a day with nothing here, what they are."""
        values, nothing = QWidget(), QWidget()
        self.indices_pages = QStackedLayout(page)
        self.indices_pages.addWidget(values)
        self.indices_pages.addWidget(nothing)
        nothing_layout = QVBoxLayout(nothing)
        nothing_layout.setContentsMargins(0, 0, SPACE_L, 0)
        self.indices_empty = empty_note("")
        nothing_layout.addWidget(self.indices_empty, 1)
        nothing_layout.addWidget(source_note(INDEX_CREDITS))

        self.indices = IndicesPanel(self.day_axis)
        below = QWidget()
        below_layout = QVBoxLayout(below)
        below_layout.setContentsMargins(0, 0, SPACE_L, 0)
        below_layout.setSpacing(SPACE_S)
        _StripsOverCards(values, self.indices, below)
        cards = _Cards()
        below_layout.addWidget(cards)
        below_layout.addStretch(1)

        _card, self.geomagnetic = _values_card("Geomagnetic activity (daily)", GEOMAGNETIC, cards)
        self.wind_card, self.wind = _values_card("Solar wind (daily)", WIND, cards)
        self.wind_card.hide()  # Only show when available
        _card, self.solar = _values_card("Solar indices (daily)", SOLAR, cards)
        self.forecast_card, self.forecast = _values_card("SWPC forecast, today only", FORECAST, cards)
        self.forecast_card.hide()

        self.records_status = QLabel()  # which of an archive's versions the strips are drawn from
        self.records_status.setObjectName("Hint")
        self.records_status.setWordWrap(True)
        below_layout.addWidget(self.records_status)
        self.index_credits_label = source_note(INDEX_CREDITS)
        self.index_credits_label.setWordWrap(True)
        below_layout.addWidget(self.index_credits_label)

    def display_active_regions(self, regions, fetched=True):
        """Display active regions in the AR table, with the day's flares of
        each and a row for a region only the events name. ``fetched`` False:
        a list of ``None`` was not asked for."""
        was, self.regions = self.chosen, []
        self.ar_table.clear_rows()

        if not regions:
            if regions is None:
                text = "Could not fetch the active regions" if fetched else REGIONS_NOT_FETCHED
            elif isinstance(regions, NotCovered):
                text = f"{regions.said}."
            else:
                text = "No regions with sunspots on this day"
            self.ar_table.set_empty_text(text)
            self.ar_info_label.setText(text)
            self.ar_info_label.hide()
            self._choose_again(was)
            return

        failed = getattr(regions, "forecast_failed", False)
        self.ar_info_label.setText(NO_FORECAST if failed else "")
        self.ar_info_label.setVisible(failed)

        flares = region_flares(self.events)
        rows = []
        for region in regions:
            # Format probabilities
            c_prob = f"{region.prob_c}%" if region.prob_c is not None else "—"
            m_prob = f"{region.prob_m}%" if region.prob_m is not None else "—"
            x_prob = f"{region.prob_x}%" if region.prob_x is not None else "—"

            risk = region.flare_risk_level
            tones = {9: RISK_TONES.get(risk)}

            # Also M% and X% if they're significant
            if region.prob_m and region.prob_m >= 20:
                tones[7] = "warning"
            if region.prob_x and region.prob_x >= 5:
                tones[8] = "error"

            count, tip = self._flares_cell(flares.pop(region_key(region.noaa_number), None))
            spots = region.mcintosh_description
            name = f"AR{region_number(region.noaa_number, self.shown_date)}"
            meaning = f"{region.mag_type}, {region.area} millionths of the hemisphere"
            if spots != "Unknown":
                meaning += f". {region.mcintosh_class}: {spots[:1].lower()}{spots[1:]}"
            self.regions.append(region_row(name, region.location, meaning, self.shown_date, self.events_rows))
            rows.append((
                (-int(count), -region.area),
                [
                    name,
                    region.location,
                    str(region.area),
                    region.mcintosh_class,
                    region.mag_type,
                    count,
                    c_prob,
                    m_prob,
                    x_prob,
                    risk,
                ],
                tones,
                {3: "" if spots == "Unknown" else spots, 5: tip},
                {9: RISK_LEVELS.index(risk) or None},
                self.regions[-1],
            ))

        for key, flare in sorted(flares.items()):
            count, tip = self._flares_cell(flare)
            name, place = f"AR{region_number(key, self.shown_date)}", flare[2][0] or "—"
            self.regions.append(region_row(name, place, NOT_IN_LIST_TIP, self.shown_date, self.events_rows))
            rows.append((
                (-int(count), 0),
                [name, place, "—", "—", "—", count, "—", "—", "—", NOT_IN_LIST],
                {9: "text_3"},
                {5: tip, 9: NOT_IN_LIST_TIP},
                {9: -1},
                self.regions[-1],
            ))

        # What flared first: it is what the day's events are asking about
        with self.ar_table.filling():
            for _order, *cells in sorted(rows, key=lambda row: row[0]):
                self.ar_table.add_event_row(*cells)

        self.ar_table.scrollToTop()
        self._choose_again(was)

    def _choose_again(self, was):
        """The region that ``was`` chosen before the list came in anew, if it has it."""
        if was is not None and was["kind"] == "Region":
            self.choose(next((region for region in self.regions if region["label"] == was["label"]), None))

    @staticmethod
    def _flares_cell(flare):
        """The count of a region's X-ray flares, and all its classes."""
        if flare is None:
            return "0", ""
        xray, optical, _location = flare
        parts = []
        if xray:
            parts.append("X-ray: " + ", ".join(xray))
        if optical:
            parts.append("H-alpha: " + ", ".join(optical))
        return str(len(xray)), " · ".join(parts)

    def display_solar_conditions(self, conditions, fetched=True):
        """Display solar conditions for the selected date. ``fetched`` False:
        conditions of ``None`` were not asked for."""
        self.shown_conditions = conditions
        self.indices_pages.setCurrentIndex(1 if self._day_text else 0)
        kp = conditions.kp_index if conditions else None
        f107 = conditions.f107_flux if conditions else None

        def missing(name):
            if conditions is None:
                return "Could not be fetched" if fetched else "Not fetched"
            return "Could not be fetched" if name in conditions.failed else "None for this date"

        # What the card of solar indices stands on
        source = f". Daily solar indices: {conditions.data_source}" if f107 else ""
        set_source_note(self.index_credits_label, f"{INDEX_CREDITS}{source}")

        rows = self.geomagnetic
        rows.say("Ap index", f"{kp.ap_value}" if kp else "")
        rows.say("Kp average", f"{kp.kp_avg:.1f}" if kp else "")
        rows.say("3-hour Kp values", " ".join(kp_text(value) for value in kp.kp_values) if kp else "")
        if kp:
            rows.say("Storm level", kp.storm_level, tone=storm_tone(kp.kp_max))
        else:
            rows.say("Storm level", missing("kp_index"))

        rows = self.solar  # (of the day, as archived)
        rows.say("10.7 cm flux", f"{f107.flux_value:.1f}" if f107 else "", "sfu")
        rows.say("Sunspot number", f"{f107.sunspot_number}" if f107 else "")
        rows.say("Sunspot area", f"{f107.sunspot_area}" if f107 else "", "MSH")
        rows.say("Activity level", f107.activity_level if f107 else missing("f107_flux"))

    def clear_regions_and_indices(self):
        """Nothing to show yet for this date."""
        self.regions = []
        self.ar_table.clear_rows()
        self.ar_info_label.hide()
        self.display_solar_conditions(None, fetched=False)

    def plot_goes_xray(self):
        """Fetch and plot GOES X-ray flux for the selected date."""
        if self.goes_worker and self.goes_worker.isRunning():
            return

        selected_date = self.selected_date()
        if selected_date is None:
            return

        self.plot_goes_btn.setEnabled(False)
        self.begin_job("goes", f"Fetching GOES data for {selected_date}…", self._cancel_goes)

        self.goes_worker = GOESPlotWorker(selected_date)
        self.goes_worker.done.connect(self.on_goes_plot_ready)
        self.goes_worker.error.connect(self.on_goes_plot_error)
        self.goes_worker.progress.connect(self.on_goes_progress)
        self.goes_worker.start()

    def on_goes_progress(self, message):
        self.update_job("goes", message)

    def _goes_ended(self):
        self.end_job("goes")
        self.plot_goes_btn.setEnabled(True)

    def _cancel_goes(self):
        abandon(self.goes_worker)
        self.goes_worker = None
        self._goes_ended()

    def on_goes_plot_ready(self, table, note):
        """Plot the flux in ``table``; ``note`` goes with the title."""
        if self.goes_worker is None:
            return  # cancelled
        event_date = self.goes_worker.event_date
        try:
            # Check validity
            if not self.isVisible() and not self.parent():
                return

            label = f"Plotting GOES data for {event_date}…"
            self.update_job("goes", label)
            with busy(label, self):
                self._plot_goes(table, event_date, note)
        finally:
            self._goes_ended()

    def _plot_goes(self, table, event_date, note=""):
        """Plot the GOES flux in ``table`` in a figure of its own."""
        try:
            import numpy as np
            from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg
            from matplotlib.dates import AutoDateLocator, ConciseDateFormatter, num2date
            from matplotlib.figure import Figure
            from pandas.plotting import register_matplotlib_converters

            register_matplotlib_converters()

            fig = Figure(figsize=(12, 6), tight_layout=True)
            ax = fig.add_subplot()
            levels = []  # what is drawn in the theme's colours
            channels = (("xrsa", "#1f77b4", "0.5–4 Å"), ("xrsb", "#d62728", "1–8 Å"))
            for column, color, label in channels:  # (not the quality flags beside them)
                if column in table.columns:
                    flux = table[column].to_numpy(dtype=float)
                    flux = np.where(flux > 0, flux, np.nan)  # nothing measured: a gap in the line
                    ax.plot(table.index, flux, color=color, label=label, linewidth=1.0)

            ax.set_yscale("log")
            ax.set_ylim(1e-9, 1e-2)  # X100
            for letter, level in {"A": 1e-8, "B": 1e-7, "C": 1e-6, "M": 1e-5, "X": 1e-4}.items():
                levels.append(ax.axhline(y=level, linestyle="--", alpha=0.5, linewidth=0.8))
                levels.append(ax.text(
                    1.0, level, f" {letter}", transform=ax.get_yaxis_transform(),  # at the edge, wherever a zoom goes
                    va="center", ha="left", fontsize=9,
                ))
            ax.legend(loc="upper right")
            ax.grid(True, alpha=0.3, which="both")

            # The whole day in hours, as in the band: the title has the date
            start = datetime.combine(event_date, time())
            ax.set_xlim(start, start + timedelta(days=1))
            clock = ["%Y", "%b", "%d", "%H:%M", "%H:%M", "%H:%M:%S"]
            locator = AutoDateLocator()
            ax.xaxis.set_major_locator(locator)
            ax.xaxis.set_major_formatter(
                ConciseDateFormatter(locator, formats=clock, zero_formats=clock, show_offset=False)
            )
            ax.set_xlabel("Time (UTC)")
            ax.set_ylabel("Flux (W/m²)")
            title = f"GOES X-ray flux, {event_date:%Y-%m-%d}"
            ax.set_title(" · ".join(part for part in (title, note) if part))

            window = OwnWindow(None, "activity_xrays", f"X-ray curve, {event_date:%Y-%m-%d}", size=(1200, 640))
            window.set_subject(f"X-ray curve · {event_date:%Y-%m-%d}")
            canvas = FigureCanvasQTAgg(fig)
            at_pointer = QLabel()  # (in the toolbar it would move the tools)
            at_pointer.setObjectName("Label")
            canvas.mpl_connect("motion_notify_event", lambda event: at_pointer.setText(
                f"{num2date(event.xdata):%H:%M} UTC · {event.ydata:.1e} W/m² · {flare_class(event.ydata)}"
                if event.inaxes is ax else ""
            ))
            window.add_step(at_pointer)
            window.add_step(figure_toolbar(canvas, window, coordinates=False))
            window.set_view(canvas)

            def recolour(palette):
                for artist in levels:
                    artist.set_color(palette["text_3"])
                ax.tick_params(which="both", grid_color=palette["line"])

            themed(window, recolour)
            follow_theme(window, fig, canvas)
            self._show_window(window)

        except RuntimeError:
            pass
        except Exception as e:
            show_error(self, "Could not plot the GOES data", "The GOES data could not be plotted.", e)

    def on_goes_plot_error(self, message, detail):
        """Handle GOES fetch error."""
        if self.goes_worker is None:
            return  # cancelled
        self._goes_ended()
        logger.warning("The GOES data of %s could not be fetched: %s", self.goes_worker.event_date, detail or message)
        again = ("Try again", self.plot_goes_xray) if detail else None  # (without, the archive has none)
        toast(self, "Could not fetch the X-ray curve", message, link=again, tone="error")
