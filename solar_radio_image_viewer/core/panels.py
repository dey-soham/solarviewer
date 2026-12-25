"""
The image tab's controls around the canvas: the top bar (file, Stokes,
threshold, colormap, stretch), the inspector at the right (a header with
the image's unit and frame and the observation-context launchers, the
Display and Statistics tabs, the cursor readout pinned at its foot) and
the empty canvas shown before an image.
"""

import math
import logging
import os
from pathlib import Path

import matplotlib.pyplot as plt
from PyQt5 import sip
from PyQt5.QtWidgets import (
    QAbstractButton,
    QWidget,
    QHBoxLayout,
    QVBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QComboBox,
    QSlider,
    QTableWidget,
    QTableWidgetItem,
    QFrame,
    QCheckBox,
    QGridLayout,
    QHeaderView,
    QSizePolicy,
    QButtonGroup,
    QMenu,
)
from PyQt5.QtCore import Qt, QSize, QTimer
from PyQt5.QtGui import QIcon
from ..dialogs import whats_new
from ..dialogs.form import readable_number
from ..processing.regions import STATISTICS
from ..processing.stokes import SUN_RADIUS_ARCMIN, uses_rms
from ..tools.image_stats import IMAGE_STATISTICS, IMAGE_STATISTICS_TIPS
from ..tools.roi_stats import NO_REGION_HINT
from ..ui.conversion_control import ConversionControl
from ..ui.cursor_readout import CursorReadout
from ..ui.empty_canvas import EmptyCanvas, Start
from ..ui.geometry import fit_width_to_text
from ..ui.histogram import LevelsHistogram
from ..ui.open_image import path_from_text
from ..ui.searchable_combobox import ColormapSelector
from ..ui.icons import launcher_icon, themed_icon
from ..ui.looks import RADIO_COLORMAPS
from ..ui.recent_files import is_recent_spectrum
from ..ui.stokes_picker import StokesPicker
from ..ui.stretch_combo import StretchCombo
from ..ui.styles import set_tone
from ..tools.sun_overlays import SCALE_BAR_TIP, SUN_GRID_TIP
from ..ui.widgets import (
    PathEdit,
    ScrollPage,
    inline_unit,
    kicker,
    kicker_row,
    link_button,
    segmented,
    take_comma,
    toggle_row,
    vrule,
)
from .loading import BEAM_TIP
from .presets import AUTO_RANGES
from .session import SUFFIX

logger = logging.getLogger(__name__)

STATS_TO_COME = "Loads with the image"  # the image's statistics, before one
NO_IMAGE = "Open an image first"  # why a control is greyed

# The display ranges with a button: modes of presets.AUTO_RANGES
RANGE_PRESETS = ("minmax", "p1_99", "p01_999")
# The largest number a range can have: near that of single precision, which
# pixels are in, their colours overflow
LARGEST = 1e37


def _fit_rows(table):
    """Make ``table`` exactly as tall as its rows: no blank rows below them
    in a tall window, no scrolling in a short one."""
    row_height = table.fontMetrics().height() + 8
    for row in range(table.rowCount()):
        table.setRowHeight(row, row_height)
    table.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    table.horizontalHeader().setVisible(False)
    table.setFixedHeight(row_height * table.rowCount() + 2 * table.frameWidth())
    table.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)


def _key_value_table(rows, tips=None):
    """A table of label / value rows in the KeyValue role: no frame, no
    header, the values right-aligned, as tall as its rows."""
    table = QTableWidget(len(rows), 2)
    table.setObjectName("KeyValue")
    table.verticalHeader().setVisible(False)
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    table.setSelectionMode(QTableWidget.NoSelection)
    table.setFocusPolicy(Qt.NoFocus)
    table.setShowGrid(False)
    table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
    table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
    table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    for row, label in enumerate(rows):
        item = QTableWidgetItem(label)
        if tips and label in tips:
            item.setToolTip(tips[label])
        table.setItem(row, 0, item)
        table.setItem(row, 1, QTableWidgetItem("—"))
        table.item(row, 1).setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
    _fit_rows(table)
    return table


def _clock(time):
    """``time`` ("2023-03-10T13:24:07.3") as a clock reading ("13:24")."""
    text = str(time)
    if "T" in text:
        text = text.split("T", 1)[1]
    elif " " in text:
        text = text.split(" ", 1)[1]
    return text[:5] if len(text) >= 5 and text[2] == ":" else str(time)


def _block(title, aside=None, actions=()):
    """A block of the inspector: a kicker over a layout to fill, with
    ``actions`` (link buttons) at the right end of the kicker's line.
    Returns (widget, layout, aside label or None)."""
    widget = QWidget()
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(10)
    if actions:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        row.addWidget(kicker(title))
        row.addStretch()
        for action in actions:
            row.addWidget(action)
        layout.addLayout(row)
        label = None
    elif aside is None:
        layout.addWidget(kicker(title))
        label = None
    else:
        row, label = kicker_row(title, aside)
        layout.addWidget(row)
    return widget, layout, label


def _without_image(tip):
    """The tooltip ``tip`` of a control greyed for want of an image."""
    if tip.endswith("</qt>"):  # (rich text, in which a line break is none)
        return tip.replace("</qt>", f"<br>{NO_IMAGE}</qt>")
    return f"{tip}\n{NO_IMAGE}"


def _icon_of(path):
    """The icon of the recent file ``path``, where there is no picture of it."""
    if path.endswith(SUFFIX):
        return "start_session.svg"
    return "start_spectrum.svg" if is_recent_spectrum(path) else "start_image.svg"


def _settings_button(tip, slot):
    button = QPushButton()
    button.setObjectName("IconOnlyNBGButton")
    button.setIcon(launcher_icon("gear_off.svg"))
    button.setIconSize(QSize(15, 15))
    button.setToolTip(tip)
    button.clicked.connect(slot)
    return button


class PanelsMixin:
    """Builds the tab's controls around the canvas.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_apply_gamma_change``, ``_on_threshold_edited``,
    ``_show_roi_histogram``, ``_toggle_tb_mode``, ``apply_auto_range``,
    ``_on_colormap_chosen``, ``contour_note``, ``current_image_data``, ``imagename``,
    ``invalidate_contours``, ``launch_helioprojective_viewer``,
    ``offer_tools``, ``on_checkbox_changed``, ``on_contours_switched``,
    ``prepare_contours``, ``_contours_cancelled``, ``on_stokes_changed``,
    ``on_stretch_changed``, ``on_visualization_changed``,
    ``open_helioviewer_with_time``, ``open_path``, ``open_server_place``,
    ``_pixels_read``, ``reload_image``, ``_rescale_for_fast_load``,
    ``reset_view``, ``select_file_or_directory``, ``set_solar_disk_center``,
    ``show_beam_settings``, ``show_contour_settings``, ``show_grid_settings``,
    ``show_noaa_events_for_current_image``,
    ``show_plot_customization_dialog``, ``show_rms_box_dialog``,
    ``_show_same_part``, ``show_scale_bar_settings``,
    ``show_status_message``, ``show_sun_grid_settings``, ``_view_shown``,
    ``update_display``, ``update_gamma_slider``,
    ``update_gamma_slider_state``, ``update_gamma_value``
    """

    # ------------------------------------------------------------ top bar
    def _follow_threshold_use(self, stokes):
        """The threshold and the limit round the Sun, enabled only for a
        product they act on (Lfrac, Vfrac, Q/I, U/I, U/V, PANG)."""
        loaded = self.current_image_data is not None
        used = loaded and uses_rms(stokes)
        note = f"Not used for {stokes}: it is shown as it is." if loaded else NO_IMAGE
        for widget, tip in getattr(self, "_threshold_controls", {}).items():
            widget.setEnabled(used)
            widget.setToolTip(tip if used else f"{note}\n\n{tip}")

    def create_top_bar(self):
        """The bar above the image: the file, Stokes, the threshold, the
        colormap and the stretch. Returns the widget."""
        bar = QFrame()
        bar.setObjectName("TopBar")
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(14, 7, 14, 7)
        layout.setSpacing(14)

        # The file: typed or pasted and entered, or chosen with the icon
        self.dir_entry = PathEdit()
        self.dir_entry.setPlaceholderText("FITS file or CASA image")
        self.dir_entry.setToolTip(
            "The image shown. Type or paste a path and press Enter, or click "
            "the icon to choose one (Ctrl+O)"
        )
        self.dir_entry.setClearButtonEnabled(False)
        # (as wide as the bar's other controls leave at the window's least width)
        self.dir_entry.setMinimumWidth(self.dir_entry.fontMetrics().averageCharWidth() * 22)
        # (once the key is done with: it goes on to the window, which has the image
        # drawn anew if that has the keyboard by then)
        self.dir_entry.returnPressed.connect(self._open_entered_path, Qt.QueuedConnection)
        self.browse_action = self.dir_entry.addAction(
            QIcon(themed_icon("browse.png")), QLineEdit.LeadingPosition
        )
        self.browse_action.setToolTip("Open a FITS file or CASA image (Ctrl+O)")
        self.browse_action.triggered.connect(self.select_file_or_directory)
        layout.addWidget(self.dir_entry, 1)
        layout.addWidget(vrule())

        # Stokes
        self.stokes_label = QLabel("Stokes")
        self.stokes_label.setObjectName("Hint")
        self.stokes_picker = StokesPicker()
        self.stokes_combo = self.stokes_picker.combo
        self.stokes_combo.currentTextChanged.connect(self.on_stokes_changed)
        layout.addWidget(self.stokes_label)
        layout.addWidget(self.stokes_picker)

        # Threshold (sigma)
        thresh_label = QLabel("Threshold")
        thresh_label.setObjectName("Hint")
        threshold_tip = (
            "Threshold, in units of the RMS (σ) measured in the RMS box.\n"
            "Lfrac, Vfrac, Q/I, U/I and U/V: pixels whose numerator is below "
            "threshold × RMS are left blank.\n"
            "PANG: pixels whose polarized intensity is below it are left blank.\n"
            "All six are also blank further from the Sun than the limit "
            "beside this (Within).\n"
            "Blank pixels count for nothing in statistics, the display range "
            "and contours.\n"
            "I, Q, U, V and L are shown as they are."
        )
        thresh_label.setToolTip(threshold_tip)
        self.threshold_entry = QLineEdit("10")
        fit_width_to_text(self.threshold_entry, "000.0σ")
        self.threshold_entry.setToolTip(threshold_tip)
        self.threshold_entry.editingFinished.connect(self._on_threshold_edited)
        inline_unit(self.threshold_entry, "σ")
        layout.addWidget(thresh_label)
        layout.addWidget(self.threshold_entry)

        # How far from the Sun a ratio or the angle is shown
        limit_label = QLabel("Within")
        limit_label.setObjectName("Hint")
        limit_tip = (
            "How far from the Sun's centre Lfrac, Vfrac, Q/I, U/I, U/V and PANG "
            "are shown, in arcminutes. Further out they are left blank.\n"
            "0 shows them over the whole image: for emission far from the disk "
            "(a CME, a moving source), or an image whose Sun is not where the "
            "ephemeris puts it (no refraction correction).\n"
            "The centre is the Sun's position at the time of the image, or the "
            "middle of the image when the Sun is not in it.\n"
            "I, Q, U, V and L are shown everywhere."
        )
        limit_label.setToolTip(limit_tip)
        self.sun_limit_entry = QLineEdit(f"{SUN_RADIUS_ARCMIN:g}")
        fit_width_to_text(self.sun_limit_entry, "000.0′")
        self.sun_limit_entry.setToolTip(limit_tip)
        self.sun_limit_entry.editingFinished.connect(self._on_sun_limit_edited)
        inline_unit(self.sun_limit_entry, "′")
        layout.addWidget(limit_label)
        layout.addWidget(self.sun_limit_entry)
        take_comma(self.threshold_entry, self.sun_limit_entry)
        layout.addWidget(vrule())
        # Both apply to the ratios and the angle only: greyed for the rest. (Hidden,
        # they would move the Stokes buttons under the pointer as one picks.)
        self._threshold_controls = {
            thresh_label: threshold_tip, self.threshold_entry: threshold_tip,
            limit_label: limit_tip, self.sun_limit_entry: limit_tip,
        }
        self.stokes_picker.productShown.connect(self._follow_threshold_use)
        self._follow_threshold_use(self.stokes_combo.currentText())

        # Colormap and stretch (as take_usual_look sets them)
        self.cmap_combo = ColormapSelector(
            preferred_items=RADIO_COLORMAPS, all_items=sorted(plt.colormaps())
        )
        self.cmap_combo.setToolTip("Colormap: the colours from the lowest value to the highest")
        self.cmap_combo.colormapSelected.connect(self._on_colormap_chosen)
        self.cmap_combo.colormapSelected.connect(self.update_display)
        layout.addWidget(self.cmap_combo)

        self.stretch_combo = StretchCombo()
        self.stretch_combo.currentIndexChanged.connect(self.on_stretch_changed)
        layout.addWidget(self.stretch_combo)
        return bar

    def _open_entered_path(self):
        """Open the path typed or pasted into the file field."""
        import os

        path = path_from_text(self.dir_entry.text())
        if not path:
            return
        opened = False
        try:
            os.stat(path)
        except (OSError, ValueError) as e:
            if self.open_server_place(path):
                return
            closed = isinstance(e, PermissionError)  # (the folder it is in)
            self.show_status_message(f"{e.strerror if closed else 'No such file or image'}: {path}")
        else:
            opened = self.open_path(os.path.abspath(path))
        if sip.isdeleted(self) or path_from_text(self.dir_entry.text()) != path:
            return  # (a session took its place, or the image shown is named again)
        if opened is False:
            self.dir_entry.refuse()
        elif self.current_image_data is not None:
            self.dir_entry.restore()  # (a spectrum has a window of its own, or it was cancelled)

    # ---------------------------------------------------------- inspector
    def create_inspector(self):
        """This pane's parts of the inspector, for its page to stack (see
        core.compare.ImagePage): the header, the Display and Statistics
        pages, the cursor readout pinned at the foot."""
        self.inspector_header = self._inspector_header()
        self.display_page = ScrollPage(self._display_page())
        self.statistics_page = ScrollPage(self._statistics_page())
        self.cursor_readout = CursorReadout()
        self.inspector_tabs = None  # the page's Display/Statistics tabs
        # What does nothing without an image, and its tooltip
        self._image_button_tips = {
            control: control.toolTip()
            for control in (
                self.stokes_combo, self.reset_display_btn, self.rms_settings_btn, self.plot_button,
                self.plot_style_btn, self.keep_range_switch,
                self.stretch_combo, self.cmap_combo, self.cmap_combo.search_button,
                *(control for row in self._overlay_rows for control in row.findChildren(QAbstractButton)),
            )
            if control is not self.show_beam_checkbox  # (the loaders': not every image has a beam)
        }
        self.show_image_context(None)

    def _inspector_header(self):
        """One row at the top of the inspector: what the image is in (its
        unit, its coordinate frame; the other segment converts it), and
        the two windows about its observation time. Its controls are
        disabled while there is no image, which greys them enough: a
        graphics effect to fade the row as well drew it out of place after
        the window was resized, and left it too faint to read in the dark
        theme."""
        header = QFrame()
        header.setObjectName("InspectorHeader")
        layout = QHBoxLayout(header)
        layout.setContentsMargins(14, 0, 10, 0)
        layout.setSpacing(8)

        # The loaders set the action these offer ("TB" / "FLUX", "HPC" /
        # "RA/DEC"), which is the other state than the one on
        self.tb_btn = ConversionControl(
            ("Jy/beam", "K"),
            {"TB": 0, "FLUX": 1},
            "Convert the image between flux density (Jy/beam) and brightness "
            "temperature (K). Needs beam information.",
            "Brightness temperature needs the image in Jy/beam or K, with "
            "beam information.",
        )
        self.tb_btn.setEnabled(False)  # enabled when the units are Jy/beam or K
        self.tb_btn.clicked.connect(self._toggle_tb_mode)
        layout.addWidget(self.tb_btn)

        self.hpc_btn = ConversionControl(
            ("RA/Dec", "Solar XY"),
            {"HPC": 0, "RA/DEC": 1},
            "Reproject the image between equatorial (RA/Dec) and helioprojective "
            "(Solar X/Y) coordinates.",
            "Reprojection needs an image with world coordinates.",
        )
        self.hpc_btn.setEnabled(False)  # enabled with an image (loading)
        self.hpc_btn.clicked.connect(self.launch_helioprojective_viewer)
        layout.addWidget(self.hpc_btn)
        layout.addStretch()

        # The observation's context, in windows of their own
        launchers = QHBoxLayout()
        launchers.setSpacing(4)
        self.noaa_events_btn = QPushButton()
        self.noaa_events_btn.setObjectName("LauncherButton")
        self.noaa_events_btn.setIcon(launcher_icon("activity.svg"))
        self.noaa_events_btn.setIconSize(QSize(15, 15))
        self.noaa_events_btn.setAccessibleName("Solar activity")
        self.noaa_events_btn.setEnabled(False)  # until an image is loaded
        self.noaa_events_btn.clicked.connect(self.show_noaa_events_for_current_image)
        self.helioviewer_btn = QPushButton()
        self.helioviewer_btn.setObjectName("LauncherButton")
        self.helioviewer_btn.setIcon(launcher_icon("sun.svg"))
        self.helioviewer_btn.setIconSize(QSize(15, 15))
        self.helioviewer_btn.setAccessibleName("Helioviewer")
        self.helioviewer_btn.setEnabled(False)
        self.helioviewer_btn.clicked.connect(self.open_helioviewer_with_time)
        launchers.addWidget(self.noaa_events_btn)
        launchers.addWidget(self.helioviewer_btn)
        layout.addLayout(launchers)
        return header

    def show_image_context(self, time):
        """What the inspector says about the image shown: the header lit
        (faded with none), the launchers' tooltips naming the observation
        time, the range's unit, the readout's frame name, Reload offered."""
        if not hasattr(self, "cursor_readout"):
            return  # (the inspector is still being built)
        loaded = self.current_image_data is not None
        if not loaded:
            self.tb_btn.clear()
            self.hpc_btn.clear()
            for button in (self.tb_btn, self.hpc_btn, self.noaa_events_btn, self.helioviewer_btn):
                button.setEnabled(False)  # (loading an image enables them)
        when = f" around {_clock(time)} UT" if time else "" if loaded else " of an image, once one is open"
        self.noaa_events_btn.setToolTip(
            f"Solar activity{when} — NOAA events, active regions, CMEs"
        )
        self.helioviewer_btn.setToolTip(f"Helioviewer images{when} — SDO, SOHO, STEREO and more, with this image's field boxed")
        self.range_unit_label.setText(self.display_unit() if loaded else "")
        self.image_unit_label.setText(self.value_unit() if loaded else "")
        self.show_radial_row()
        self.cursor_readout.set_frame_name(self.hpc_btn.current_label() if loaded else "")
        for button, tip in self._image_button_tips.items():
            button.setEnabled(loaded)
            button.setToolTip(tip if loaded else _without_image(tip))
        self.stokes_label.setEnabled(loaded)
        if not loaded:
            # (and the loaders offer what an image has of these)
            self.stokes_picker.offer_none(NO_IMAGE)
            self.show_beam_checkbox.setEnabled(False)
            self.show_beam_checkbox.setToolTip(_without_image(BEAM_TIP))
        self._follow_threshold_use(self.stokes_combo.currentText())
        for label in self.display_page.findChildren(QLabel):
            label.setEnabled(loaded)
        self.cursor_readout.setEnabled(loaded)
        self.update_gamma_slider_state()
        self.offer_tools(loaded)
        if not loaded:
            self.show_image_summary()
        self.show_layers()
        self.observation_time = time if loaded else None
        if getattr(self, "page", None) is not None:
            self.page.pane_changed(self)

    def show_observation_time(self, time):
        self.show_image_context(time)

    def _display_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        # (all of it fits a 900 px high window that shows four panes)
        layout.setContentsMargins(14, 16, 14, 6)
        layout.setSpacing(20)
        layout.addWidget(self._overlays_block())
        layout.addWidget(self.setup_layers_block())  # (where there is a composite)
        self.intensity_block = self._intensity_block()
        layout.addWidget(self.intensity_block)
        layout.addWidget(self._image_block())
        layout.addStretch()
        return page

    def _image_block(self):
        """The image: its size and RMS box, three of its statistics (the
        Statistics tab has them all), and how it is read."""
        block = QWidget()
        layout = QVBoxLayout(block)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        row, self.image_summary_meta = kicker_row("Image", "")
        layout.addWidget(row)
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(2)
        self.image_summary_values = {}
        for column, name in enumerate(("Max", "Box RMS", "Pos. DR")):
            label = QLabel(name)
            label.setObjectName("Meta")
            label.setToolTip(IMAGE_STATISTICS_TIPS.get(name, ""))
            value = QLabel("—")
            value.setObjectName("Mono")
            grid.addWidget(label, 0, column)
            grid.addWidget(value, 1, column)
            self.image_summary_values[name] = value
        layout.addLayout(grid)
        layout.addLayout(self._reading_row())
        return block

    def show_image_summary(self, size="", found=None):
        """``size`` (what says how large the image is) and, of its
        statistics by name ``found``, those the summary has; nothing
        without an image."""
        self._image_size = size
        self.name_image_summary()
        if not size:
            self.image_summary_meta.setToolTip("")
        for name, value in self.image_summary_values.items():
            value.setText(readable_number(found[name]) if found else "—")
        if not found:
            self.image_info_label.setText(STATS_TO_COME)
            self.image_stats_table.hide()

    def _overlays_block(self):
        self.plot_style_btn = link_button("Plot style…", self.show_plot_customization_dialog)
        self.plot_style_btn.setToolTip("The figure's title, the labels of its axes and colorbar, fonts, colours, ticks and margins")
        block, layout, _ = _block("Overlays", actions=[self.plot_style_btn])
        layout.setSpacing(6)
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(20)
        grid.setVerticalSpacing(0)

        self.show_beam_checkbox = QCheckBox("Beam")
        self.show_beam_checkbox.setChecked(True)
        self.show_beam_checkbox.setObjectName("Switch")
        self.show_beam_checkbox.setToolTip(BEAM_TIP)
        self.show_beam_checkbox.stateChanged.connect(self.on_checkbox_changed)
        self.beam_settings_button = _settings_button("Beam settings: its colours and width", self.show_beam_settings)

        self.show_grid_checkbox = QCheckBox("Coordinate grid")
        self.show_grid_checkbox.setChecked(False)
        self.show_grid_checkbox.setObjectName("Switch")
        self.show_grid_checkbox.setToolTip("Lines of equal coordinate over the image")
        self.show_grid_checkbox.stateChanged.connect(self.on_checkbox_changed)
        self.grid_settings_button = _settings_button(
            "Coordinate grid settings: its colour and lines", self.show_grid_settings
        )

        self.show_solar_disk_checkbox = QCheckBox("Solar disk")
        self.show_solar_disk_checkbox.setObjectName("Switch")
        self.show_solar_disk_checkbox.setToolTip("The Sun's outline, where the image's coordinates have it")
        self.show_solar_disk_checkbox.stateChanged.connect(self.on_checkbox_changed)
        self.solar_disk_center_button = _settings_button(
            "Solar disk settings: its line, place and size", self.set_solar_disk_center
        )

        self.show_contours_checkbox = QCheckBox("Contours")
        self.show_contours_checkbox.setChecked(False)
        self.show_contours_checkbox.setObjectName("Switch")
        self.show_contours_checkbox.setToolTip("Contours of this image, or of others")
        self.show_contours_checkbox.stateChanged.connect(self.on_contours_switched)
        self.contour_settings_button = _settings_button(
            "Contour settings: of which image, their levels and look", self.show_contour_settings
        )

        self.show_sun_grid_checkbox = QCheckBox("Sun grid")
        self.show_sun_grid_checkbox.setObjectName("Switch")
        self.show_sun_grid_checkbox.setToolTip(SUN_GRID_TIP)
        self.show_sun_grid_checkbox.stateChanged.connect(self.on_checkbox_changed)
        self.sun_grid_settings_button = _settings_button(
            "Sun grid settings: Stonyhurst or Carrington, how far apart its lines are, its look",
            self.show_sun_grid_settings,
        )

        self.show_scale_bar_checkbox = QCheckBox("Scale bar")
        self.show_scale_bar_checkbox.setObjectName("Switch")
        self.show_scale_bar_checkbox.setToolTip(SCALE_BAR_TIP)
        self.show_scale_bar_checkbox.stateChanged.connect(self.on_checkbox_changed)
        self.scale_bar_settings_button = _settings_button(
            "Scale bar settings: its unit, corner and compass", self.show_scale_bar_settings
        )

        self._overlay_rows = [
            toggle_row(self.show_beam_checkbox, self.beam_settings_button),
            toggle_row(self.show_grid_checkbox, self.grid_settings_button),
            toggle_row(self.show_solar_disk_checkbox, self.solar_disk_center_button),
            toggle_row(self.show_sun_grid_checkbox, self.sun_grid_settings_button),
            toggle_row(self.show_contours_checkbox, self.contour_settings_button),
            toggle_row(self.show_scale_bar_checkbox, self.scale_bar_settings_button),
        ]
        for index, row in enumerate(self._overlay_rows):
            grid.addWidget(row, index // 2, index % 2)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)
        return block

    def _intensity_block(self):
        block, layout, self.range_unit_label = _block("Intensity range", "")

        # The histogram, the range draggable on it
        self.levels = LevelsHistogram()
        self.levels.dragStarted.connect(self._on_levels_grabbed)
        self.levels.rangeEdited.connect(self._on_levels_dragged)
        self.levels.rangeChanged.connect(self._on_levels_set)
        self.levels.fitRequested.connect(lambda: self.apply_auto_range("minmax"))
        # The image follows a drag as a quick preview (rendering's
        # begin_range_preview), drawn at most every so often, not on
        # every mouse event
        self._levels_timer = QTimer(self)
        self._levels_timer.setSingleShot(True)
        self._levels_timer.setInterval(40)
        self._levels_timer.timeout.connect(self._draw_levels_preview)
        self._levels_range = None
        layout.addWidget(self.levels)

        # Min and Max, their names above them
        fields = QGridLayout()
        fields.setContentsMargins(0, 0, 0, 0)
        fields.setHorizontalSpacing(8)
        fields.setVerticalSpacing(3)
        self.vmin_entry = QLineEdit("0.0")
        self.vmin_entry.editingFinished.connect(self._on_range_typed)
        self.vmin_entry.setToolTip("The value drawn in the lowest colour, and all below it")
        self.vmax_entry = QLineEdit("1.0")
        self.vmax_entry.editingFinished.connect(self._on_range_typed)
        self.vmax_entry.setToolTip("The value drawn in the highest colour, and all above it")
        range_labels = []
        for column, (name, entry) in enumerate((("Min", self.vmin_entry), ("Max", self.vmax_entry))):
            label = QLabel(name)
            label.setObjectName("Meta")
            fields.addWidget(label, 0, column)
            fields.addWidget(entry, 1, column)
            range_labels.append(label)
        layout.addLayout(fields)

        # Gamma
        gamma_layout = QHBoxLayout()
        gamma_layout.setSpacing(10)
        gamma_label = QLabel("Gamma")
        gamma_label.setObjectName("Hint")
        self.gamma_slider = QSlider(Qt.Horizontal)
        self.gamma_slider.setRange(1, 60)
        self.gamma_slider.setValue(20)
        self.gamma_slider.valueChanged.connect(self.update_gamma_value)
        self.gamma_slider.sliderReleased.connect(self._apply_gamma_change)
        self.gamma_entry = QLineEdit("1.0")
        self.gamma_entry.setObjectName("Mono")
        self.gamma_entry.setAlignment(Qt.AlignRight)
        fit_width_to_text(self.gamma_entry, "00.00")
        self.gamma_entry.editingFinished.connect(self.update_gamma_slider)
        gamma_layout.addWidget(gamma_label)
        gamma_layout.addWidget(self.gamma_slider, 1)
        gamma_layout.addWidget(self.gamma_entry)
        layout.addLayout(gamma_layout)
        take_comma(self.vmin_entry, self.vmax_entry, self.gamma_entry)

        # Radial filter: coronagraph images drawn relative to the median
        # at each distance from the Sun (core/radial_filter.py)
        from .radial_filter import MODES

        self.radial_row = QWidget()
        radial_layout = QHBoxLayout(self.radial_row)
        radial_layout.setContentsMargins(0, 0, 0, 0)
        radial_layout.setSpacing(10)
        radial_label = QLabel("Radial filter")
        radial_label.setObjectName("Hint")
        self.radial_combo = QComboBox()
        self.radial_combo.addItems([name for name, _ in MODES.values()])
        self.radial_combo.setToolTip(
            "<qt>Flatten the radial fall-off of a coronagraph image for display: divide by "
            "the median brightness at each distance from the Sun, or show the departure "
            "from it in standard deviations. Values and statistics keep the image's unit.</qt>"
        )
        self.radial_combo.currentIndexChanged.connect(self.on_radial_filter_changed)
        radial_layout.addWidget(radial_label)
        radial_layout.addWidget(self.radial_combo, 1)
        # Shown for coronagraph images, or while a filter is on (the
        # Image menu offers it for any image)
        self.radial_row.hide()
        layout.addWidget(self.radial_row)

        # The background plane a prepared LASCO image carries (the F
        # corona and stray light) can be taken away; shown for such files
        self.background_row = QWidget()
        background_layout = QHBoxLayout(self.background_row)
        background_layout.setContentsMargins(0, 0, 0, 0)
        background_layout.setSpacing(10)
        background_label = QLabel("Background")
        background_label.setObjectName("Hint")
        self.background_checkbox = QCheckBox("Subtract the F corona and stray light")
        self.background_checkbox.setObjectName("Switch")
        self.background_checkbox.setToolTip(
            "<qt>Draw the image less the background stored with it (NRL's monthly minimum: "
            "F corona, stray light and the quietest K corona), leaving the K corona. "
            "Values and statistics keep the total brightness.</qt>"
        )
        self.background_checkbox.toggled.connect(self.on_background_toggled)
        background_layout.addWidget(background_label)
        background_layout.addWidget(self.background_checkbox, 1)
        self.background_row.hide()
        layout.addWidget(self.background_row)
        # (greyed for a difference, with their tooltips: show_radial_row)
        self._image_filters = {
            widget: widget.toolTip() for widget in (self.radial_combo, self.background_checkbox)
        }

        # The presets, the one last applied outlined
        self._preset_group = QButtonGroup(self)
        self._preset_group.setExclusive(True)
        buttons = []
        for mode in RANGE_PRESETS:
            auto = AUTO_RANGES[mode]
            button = QPushButton(auto.name)
            button.setCheckable(True)
            button.setToolTip(f"{auto.tip} ({auto.shortcut})")
            button.clicked.connect(lambda _=False, m=mode: self.apply_auto_range(m))
            self._preset_group.addButton(button)
            buttons.append(button)
        self.auto_minmax_button, self.auto_percentile_button, self.auto_wide_percentile_button = buttons
        layout.addWidget(segmented(buttons, stretch=True))

        # What sets the range, greyed for a stretch that finds its own
        # (zscale): update_gamma_slider_state, with their tooltips
        self._range_controls = {
            widget: widget.toolTip()
            for widget in (*range_labels, self.vmin_entry, self.vmax_entry, self.levels.canvas, *buttons)
        }
        self._range_controls[self.levels] = ""

        # The display kept for the images that follow, and back to how
        # this one opened
        self.keep_range_switch = QCheckBox("Keep for next images")
        self.keep_range_switch.setObjectName("Switch")
        self.keep_range_switch.setToolTip(
            "<qt>Show the next images in this pane as this one is shown: the same range, "
            "stretch, gamma and colormap, instead of each image scaled to its own values. "
            "For stepping through a time series ([ and ]). An image in another unit or "
            "Stokes product is scaled afresh.</qt>"
        )
        self.reset_display_btn = link_button("Reset", self.reset_display)
        self.reset_display_btn.setToolTip(
            "Back to how this image opened: its range, stretch, gamma and colormap"
        )
        self.reset_display_btn.setAccessibleName("Reset the display")
        keep_row = QHBoxLayout()
        keep_row.setContentsMargins(0, 0, 0, 0)
        keep_row.setSpacing(8)
        keep_row.addWidget(self.keep_range_switch)
        keep_row.addStretch()
        keep_row.addWidget(self.reset_display_btn)
        layout.addLayout(keep_row)
        return block

    def _on_range_typed(self):
        """A range typed in is no preset's. A box that holds no number
        goes back to the value shown, and the status bar says why. (Qt also
        says a box was edited when the keyboard only passed through it.)"""
        if (self.vmin_entry.text(), self.vmax_entry.text()) == self._range_written:
            return
        shown = getattr(self, "_last_norm_params", None)
        for index, (name, entry) in enumerate((("Min", self.vmin_entry), ("Max", self.vmax_entry))):
            try:
                value = float(entry.text())
            except ValueError:
                value = math.nan
            if abs(value) <= LARGEST:  # (not so for NaN)
                continue
            if self.current_image_data is None or shown is None:
                return
            typed = entry.text().strip()
            self.show_range(shown[0], shown[1])
            self.show_status_message(
                f"{name} must be a number{f' (not “{typed}”)' if typed else ''}: the range is unchanged"
            )
            return
        self.show_range_preset(None)
        self.update_display()

    def _on_levels_grabbed(self):
        self._levels_preview = self.begin_range_preview()

    def _on_levels_dragged(self, vmin, vmax):
        """The range dragged on the histogram: the fields follow at once,
        the image's preview shortly after."""
        self.show_range(vmin, vmax)
        self.show_range_preset(None)
        self._levels_range = (vmin, vmax)
        if not self._levels_timer.isActive():
            self._levels_timer.start()

    def _draw_levels_preview(self):
        if self._levels_range is None:
            return
        if getattr(self, "_levels_preview", False):
            self.preview_range(*self._levels_range)
        else:
            self.update_display()

    def _on_levels_set(self, vmin, vmax):
        """The marker let go: the full image takes the range now."""
        self._levels_timer.stop()
        self._levels_range = None
        self.end_range_preview()
        self.show_range(vmin, vmax)
        self.update_display()

    def show_range_preset(self, mode):
        """The range shown came from the rule ``mode`` (a compute_range mode;
        None: it was given): its button is marked, and the range is worked
        out by it again when the image is read again."""
        self.range_rule = mode
        self._preset_group.setExclusive(False)
        for preset_mode, button in zip(RANGE_PRESETS, self._preset_group.buttons()):
            button.setChecked(preset_mode == mode)
        self._preset_group.setExclusive(True)

    def _reading_row(self):
        """How the image is read: at full or preview resolution, where its
        noise is measured, and again from disk."""
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.downsample_toggle = QCheckBox("Fast load")
        self.downsample_toggle.setObjectName("Switch")
        self.downsample_toggle.setToolTip(
            "Read large images at a lower resolution, to look through them quickly.\n"
            "Values and statistics are then of the pixels read."
        )
        # Says "preview" while the image shown is a reduced one (show_image_stats)
        self.downsample_status = QLabel("")
        self.downsample_status.setObjectName("Hint")
        set_tone(self.downsample_status, "success")

        def update_fast_load_status(checked):
            # Contour data is reloaded at the new resolution
            self.invalidate_contours()
            if self.current_image_data is not None and self.imagename:
                view = self._view_shown()
                factor, restore = self._rescale_for_fast_load()
                if self.show_contours_checkbox.isChecked() and not self.prepare_contours():
                    self._contours_cancelled()
                shown = self.on_visualization_changed()
                if (getattr(self, "_downsample", 1) or 1) != factor:
                    restore()  # the plane is still the one read before
                if shown is None:
                    # Cancelled: the image read before is still the one shown
                    self.invalidate_contours()
                    self.downsample_toggle.blockSignals(True)
                    self.downsample_toggle.setChecked(not checked)
                    self.downsample_toggle.blockSignals(False)
                    return
                if view is not None:
                    self._show_same_part(view)
                self.show_status_message(self.contour_note() or self._pixels_read())

        self.downsample_toggle.stateChanged.connect(update_fast_load_status)
        row.addWidget(self.downsample_toggle)
        row.addWidget(self.downsample_status)
        row.addStretch()
        self.rms_settings_btn = link_button("RMS box…", self.show_rms_box_dialog)
        self.rms_settings_btn.setToolTip(
            "RMS box: where the noise (RMS) is measured, by default a band "
            "along the bottom of the image.\nThe RMS sets the threshold of the "
            "derived Stokes products, the image statistics (RMS, dynamic range) "
            "and contour levels in σ."
        )
        self.rms_settings_btn.setAccessibleName("RMS box settings")
        row.addWidget(self.rms_settings_btn)
        # Display changes apply as they are made; this reads the image
        # again, which is rarely needed
        self.plot_button = link_button("Reload", self.reload_image)
        self.plot_button.setToolTip(
            "Read the image again from disk. One on a server is fetched again if it has changed there"
        )
        row.addWidget(self.plot_button)
        return row

    def _statistics_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(14, 16, 14, 16)
        layout.setSpacing(18)

        # The region: its statistics appear with the first region drawn
        # Delete and Clear all beside the heading, shown with the Rectangle
        # and Ellipse tools only (see roi_stats.py)
        self.delete_region_btn = link_button("Delete", lambda: self.delete_region())
        self.delete_region_btn.setToolTip("Delete the selected region (Delete key)")
        self.region_links_dot = QLabel("·")
        self.region_links_dot.setObjectName("Meta")
        self.clear_regions_btn = link_button("Clear all", self._confirm_clear_regions)
        self.clear_regions_btn.setToolTip("Delete every region on this image")
        links = (self.delete_region_btn, self.region_links_dot, self.clear_regions_btn)
        for widget in links:
            # Their room is kept while they are hidden, so the heading stays put
            policy = widget.sizePolicy()
            policy.setRetainSizeWhenHidden(True)
            widget.setSizePolicy(policy)
            widget.hide()
        block, block_layout, _ = _block("Region", actions=links)
        self.info_label = QLabel(NO_REGION_HINT)
        self.info_label.setObjectName("Hint")
        self.info_label.setWordWrap(True)
        block_layout.addWidget(self.info_label)
        self.stats_table = _key_value_table(STATISTICS)
        self.stats_table.hide()
        block_layout.addWidget(self.stats_table)
        self.histogram_btn = QPushButton("Histogram")
        self.histogram_btn.setToolTip("Histogram of the pixel values in the region")
        self.histogram_btn.clicked.connect(self._show_roi_histogram)
        self.histogram_btn.hide()
        self.fit_gaussian_btn = QPushButton("Fit Gaussian")
        self.fit_gaussian_btn.setToolTip("Fit a 2D Gaussian to the selected region")
        self.fit_gaussian_btn.clicked.connect(self._fit_gaussian)
        self.fit_gaussian_btn.hide()
        # What needs values in the region, with their tooltips
        self._region_uses = {
            button: button.toolTip() for button in (self.histogram_btn, self.fit_gaussian_btn)
        }
        # The region's exports (the Region menu's), under one button
        self.export_region_btn = QPushButton("Export")
        self.export_region_btn.setToolTip("Export the region: as a sub-image, or as a CASA region file")
        export_menu = QMenu(self.export_region_btn)
        export_menu.addAction("Sub-image…", self._export_sub_image)
        export_menu.addAction("CASA region file…", self._export_region)
        self.export_region_btn.setMenu(export_menu)
        self.export_region_btn.hide()
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(self.histogram_btn)
        row.addWidget(self.fit_gaussian_btn)
        row.addWidget(self.export_region_btn)
        row.addStretch()
        block_layout.addLayout(row)
        layout.addWidget(block)

        # The whole image: its statistics appear with the image
        block, block_layout, self.image_unit_label = _block("Image", "")
        self.image_info_label = QLabel(STATS_TO_COME)
        self.image_info_label.setObjectName("Hint")
        self.image_info_label.setWordWrap(True)
        block_layout.addWidget(self.image_info_label)
        self.image_stats_table = _key_value_table(IMAGE_STATISTICS, tips=IMAGE_STATISTICS_TIPS)
        self.image_stats_table.hide()
        block_layout.addWidget(self.image_stats_table)
        layout.addWidget(block)
        layout.addStretch()
        # The two tables' values in one column: the names take the room of
        # the longest of either
        tables = (self.stats_table, self.image_stats_table)
        names = max(table.sizeHintForColumn(0) for table in tables)
        for table in tables:
            table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Fixed)
            table.setColumnWidth(0, names)
        return page

    # -------------------------------------------------------- empty canvas
    def create_empty_canvas(self):
        """What the canvas shows before an image: the welcome page. Returns
        the widget."""
        self.empty_canvas = EmptyCanvas(
            self._starts,
            "Or drop files anywhere",
            sessions=lambda: self.window().sessions_offered() if hasattr(self.window(), "sessions_offered") else (),
            icon_of=_icon_of,
        )
        self.empty_canvas.pathRequested.connect(self.open_path)
        self.empty_canvas.sessionRequested.connect(lambda path: self.window().reopen_session(Path(path)))
        self.empty_canvas.allRecentRequested.connect(self._show_recent_menu)
        return self.empty_canvas

    def _starts(self):
        """What one can start with (the welcome page's rows)."""
        window = self.window()
        starts = []
        connection = getattr(window, "remote_connection", None)
        # (while it is connected, the dialog shows the server's files)
        server = connection.connection_info if connection is not None and connection.is_connected() else ""
        waiting = self.session_waiting
        if waiting is not None:  # (an image of a session, on a server)
            its = waiting["file"]["server"]
            text, run = f"Connect to {its}…", window.show_remote_connection_dialog
            if server == its:  # (it did not come: the user cancelled, or it could not be had)
                text, run = f"Fetch it from {its}", lambda: window.open_waiting_images(self)
            line = f"{os.path.basename(waiting['file']['path'])} opens then"
            starts.append(Start("start_server.svg", text, line, run, accent=True))
        starts.append(Start(
            "start_image.svg", "Open image…", f"From {server}, or from this computer" if server
            else "A FITS file or a CASA image", self.select_file_or_directory, "Ctrl+O"))
        if not hasattr(window, "choose_session"):
            return starts  # (not in the application's window: only that)
        starts += [
            Start("start_spectrum.svg", "Open dynamic spectrum…", "A FITS file, in a viewer of its own",
                  window.open_dynamic_spectrum),
            Start("start_session.svg", "Open session…", "Tabs and images, as they were saved", window.choose_session),
        ]
        if not server and waiting is None:
            starts.append(Start("start_server.svg", "Connect to a server…", "Open images on it over SSH",
                                window.show_remote_connection_dialog, "Ctrl+Shift+R"))
        starts.append(Start("start_download.svg", "Download solar data…", "SDO, SOHO, STEREO, GOES, IRIS",
                            window.launch_data_downloader_gui))
        if whats_new.unread():
            starts.append(Start("start_new.svg", f"What's new in {whats_new.VERSION}",
                                "The main things, each with a link to try it", window.show_whats_new))
        return starts

    def _export_sub_image(self):
        """File > Export region as > Sub-image…"""
        window = self.window()
        if hasattr(window, "save_sub_image"):
            window.save_sub_image()

    def _export_region(self):
        """File > Export region as > CASA region file…"""
        window = self.window()
        if hasattr(window, "export_casa_region"):
            window.export_casa_region()

    def _fit_gaussian(self):
        """Image > Fit 2D Gaussian, on this tab's region."""
        window = self.window()
        if hasattr(window, "fit_2d_gaussian"):
            window.fit_2d_gaussian()

    def _show_recent_menu(self):
        """File > Open Recent, at the pointer."""
        from PyQt5.QtGui import QCursor

        menu = getattr(self.window(), "recent_menu", None)
        if menu is not None:
            menu.exec_(QCursor.pos())
