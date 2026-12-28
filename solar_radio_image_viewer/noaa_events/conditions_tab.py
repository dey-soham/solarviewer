"""
The pages Regions and Indices of the Solar activity window: the active regions,
the geomagnetic, solar wind and solar indices, and the X-ray curve.
"""

import logging
from datetime import datetime, time, timedelta

from PyQt5.QtCore import QEvent, QObject, Qt
from PyQt5.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QWidget,
    QVBoxLayout,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
)
from ..solar_context.active_regions import RISK_LEVELS, region_number
from ..solar_context.archives import NotCovered
from ..ui.busy import busy
from ..ui.download_parts import abandon
from ..ui.errors import show_error
from ..ui.messages import toast
from ..ui.plot_theme import figure_toolbar, follow_theme
from ..ui.styles import CONTROL_HEIGHT, CONTROL_SMALL, SPACE_M, SPACE_S, SPACE_XS, themed
from ..ui.widgets import ScrollPage, quiet_button, section

from .day_events import flare_class, region_row
from .indices_view import IndicesPanel, kp_text, storm_tone
from .large_view import OwnWindow
from .widgets import EventTable, follow_cell_tones, set_cell_tone, set_source_note, source_note
from .workers import GOESPlotWorker

logger = logging.getLogger(__name__)

CELL_INSET = SPACE_XS + 3  # how far in the text of a card's rows sits, its title with it
NOT_IN_LIST = "not in the day's region list"
LEAST_ROWS = 6  # of the regions table, header included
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


def _values_card(title, keys, cards):
    """A card of ``keys`` with their values in the KeyValue role, the next in the
    row ``cards``; the card and the cells of the values."""
    card = QFrame()
    card.setObjectName("Card")
    cards.addWidget(card, 1)
    layout = QVBoxLayout(card)
    layout.setContentsMargins(SPACE_S, SPACE_S, SPACE_S, SPACE_XS)
    block, rows = section(title, card)
    layout.addWidget(block)
    layout.addStretch()
    block.findChild(QLabel).setIndent(CELL_INSET)
    table = QTableWidget(len(keys), 2, block)
    table.setObjectName("KeyValue")
    table.horizontalHeader().hide()
    table.verticalHeader().hide()
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    table.setSelectionMode(QTableWidget.NoSelection)
    table.setFocusPolicy(Qt.NoFocus)
    table.setShowGrid(False)
    table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
    table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
    table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    table.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    row_height = max(CONTROL_SMALL, table.fontMetrics().height() + SPACE_XS)
    cells = []
    for row, key in enumerate(keys):
        table.setItem(row, 0, QTableWidgetItem(key))
        value = QTableWidgetItem("—")
        value.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
        table.setItem(row, 1, value)
        table.setRowHeight(row, row_height)
        cells.append(value)
    table.setFixedHeight(row_height * len(keys) + 2)
    follow_cell_tones(table)
    rows.addWidget(table)
    return card, cells


class _StripsOverCards(QObject):
    """The ``strips`` of the indices over the cards ``below`` them, on ``page``.
    In a low window the strips get lower first; then the cards scroll."""

    def __init__(self, page, strips, below):
        super().__init__(page)
        self._page, self._strips, self._below = page, strips, below
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE_S)
        layout.addWidget(strips)
        layout.addWidget(ScrollPage(below), 1)  # (the strips keep the time column whole)
        page.installEventFilter(self)
        below.installEventFilter(self)

    def _fit(self):
        inside = self._below.layout()
        cards = max(inside.sizeHint().height(), inside.heightForWidth(self._page.width()))
        self._strips.set_compact(self._strips.full_height() + SPACE_S + cards > self._page.height())

    def eventFilter(self, watched, event):
        """The page got another size; or a card came, or a longer text."""
        if event.type() == (QEvent.Resize if watched is self._page else QEvent.LayoutRequest):
            self._fit()
        return super().eventFilter(watched, event)


class ConditionsTabMixin:
    """Builds and fills the pages Regions and Indices.

    Mixed into :class:`NOAAEventsViewer`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_cleanup_viewer``, ``_mark_regions``, ``_offer_menu``, ``begin_job``,
    ``choose``, ``chosen``, ``day_axis``, ``end_job``, ``events``,
    ``events_rows``, ``goes_worker``, ``image_viewers``, ``pages``,
    ``plot_goes_btn``, ``regions``, ``selected_date``, ``shown_date``,
    ``update_job``
    """

    def _create_regions_view(self, page):
        """The day's regions, on a ``page`` that scrolls in a low window."""
        layout = QVBoxLayout(page.widget())
        layout.setContentsMargins(0, 0, 0, 0)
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
        """The day's indices on the time column, over the cards that sum them up."""
        self.indices = IndicesPanel(self.day_axis)
        below = QWidget()
        below_layout = QVBoxLayout(below)
        below_layout.setContentsMargins(0, 0, 0, 0)
        below_layout.setSpacing(SPACE_S)
        _StripsOverCards(page, self.indices, below)
        cards = QHBoxLayout()
        cards.setSpacing(SPACE_M)
        below_layout.addLayout(cards)
        below_layout.addStretch()

        _geo_card, (
            self.geo_ap_label,
            self.geo_kp_avg_label,
            self.geo_storm_label,
            self.geo_kp_vals_label,
        ) = _values_card(
            "Geomagnetic activity (daily)",
            ("Ap index", "Kp average", "Storm level", "3-hour Kp values"),
            cards,
        )

        self.wind_card, (
            self.sw_speed_label,
            self.sw_density_label,
            self.sw_bz_label,
            self.sw_temp_label,
            self.sw_status_label,
        ) = _values_card("Solar wind (daily)", ("Speed", "Density", "Bz (GSM)", "Temperature", "Status"), cards)
        self.wind_card.hide()  # Only show when available

        _f107_card, (
            self.f107_value_label,
            self.sunspot_number_label,
            self.sunspot_area_label,
            self.f107_activity_label,
        ) = _values_card(
            "Solar indices (daily)",
            ("10.7 cm flux", "Sunspot number", "Sunspot area", "Activity level"),
            cards,
        )

        self.forecast_card, (
            self.fc_issued_label,
            self.fc_days_label,
            self.fc_kp_label,
            self.fc_s1_label,
            self.fc_r1_label,
            self.fc_r3_label,
        ) = _values_card(
            "SWPC forecast, today only",
            ("Issued", "For", "Largest Kp", "S1 or greater", "R1–R2", "R3 or greater"),
            cards,
        )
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
            self.regions.append(region_row(name, place, f"It is {NOT_IN_LIST}", self.shown_date, self.events_rows))
            rows.append((
                (-int(count), 0),
                [name, place, "—", "—", "—", count, "—", "—", "—", NOT_IN_LIST],
                {9: "text_3"},
                {5: tip},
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
        kp = conditions.kp_index if conditions else None
        f107 = conditions.f107_flux if conditions else None

        def missing(name):
            if conditions is None:
                return "Could not be fetched" if fetched else "Not fetched"
            return "Could not be fetched" if name in conditions.failed else "None for this date"

        # What the card of solar indices stands on
        source = f". Daily solar indices: {conditions.data_source}" if f107 else ""
        set_source_note(self.index_credits_label, f"{INDEX_CREDITS}{source}")

        # 1. Geomagnetic Data (Kp)
        if kp:
            self.geo_ap_label.setText(f"{kp.ap_value}")
            self.geo_kp_avg_label.setText(f"{kp.kp_avg:.1f}")
            self.geo_kp_vals_label.setText(" ".join(kp_text(v) for v in kp.kp_values))

            self.geo_storm_label.setText(f"{kp.storm_level}")
            set_cell_tone(self.geo_storm_label, storm_tone(kp.kp_max))
        else:
            for cell in (self.geo_ap_label, self.geo_kp_avg_label, self.geo_kp_vals_label):
                cell.setText("—")
            self.geo_storm_label.setText(missing("kp_index"))
            set_cell_tone(self.geo_storm_label, None)

        # F10.7 Flux (historical daily data)
        if f107:
            self.f107_value_label.setText(f"{f107.flux_value:.1f} sfu")
            self.sunspot_number_label.setText(f"{f107.sunspot_number}")
            self.sunspot_area_label.setText(f"{f107.sunspot_area} × 10⁻⁶ hemisphere")
            self.f107_activity_label.setText(f"{f107.activity_level}")
        else:
            for cell in (self.f107_value_label, self.sunspot_number_label, self.sunspot_area_label):
                cell.setText("—")
            self.f107_activity_label.setText(missing("f107_flux"))

    def clear_regions_and_indices(self, text):
        """Nothing to show yet for this date: ``text`` says how to change that."""
        self.regions = []
        self.ar_table.clear_rows()
        self.ar_table.set_empty_text(text)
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
