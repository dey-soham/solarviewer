import logging
import os
import sys
import threading

import numpy as np

import matplotlib

matplotlib.use("Qt5Agg")
import matplotlib.pyplot as plt
import matplotlib.style as mplstyle
from matplotlib import rcParams

from PyQt5 import sip
from PyQt5.QtWidgets import (
    QApplication,
    QMainWindow,
    QWidget,
    QAction,
    QMessageBox,
    QHBoxLayout,
    QVBoxLayout,
    QPushButton,
    QDialogButtonBox,
    # QPlainTextEdit,
    # QListWidget,
)
from PyQt5.QtCore import Qt, QEventLoop, QSettings, QTimer, pyqtSignal, QThread
from PyQt5.QtGui import QIcon

from .ui.styles import (
    SPACE_S,
    theme_manager,
    set_hand_cursor,
    set_tone,
)
from .ui.app import apply_theme
from .ui.geometry import fit_to_screen
from .ui.icons import get_resource_path, launcher_icon, themed_icon
from .ui.document_tabs import DocumentTabs
from .ui.widgets import StatusDotButton, button_bar
from .utils.update_checker import CHECK_AT_STARTUP, SKIPPED as SKIPPED_UPDATE, check_for_updates
from .version import __version__
from .tools import (
    RegionMode,
    RoiStatsMixin,
    RulerMixin,
    ProfileMixin,
    TbModeMixin,
    AnnotationsMixin,
    AnnotationCommandsMixin,
    FittingMixin,
    HpcViewMixin,
    SolarDiskMixin,
    ImageStatsMixin,
    SolarEventsMixin,
)
from .core.presets import display_range
from .processing.colormaps import ensure_solar_colormaps
from .processing.fits_io import SPECTRUM, fits_kind
from .core import (
    CanvasMixin,
    ContoursMixin,
    FileNavigationMixin,
    PresetsMixin,
    RenderingMixin,
    ExportsMixin,
    ExternalToolsMixin,
    PresetMenuMixin,
    RemoteModeMixin,
)
from .core.canvas import EMPTY_HINT_GID
from .core.compare import ImagePage
from .core.figure_toolbar import FigureToolbarMixin
from .core.help import HelpMixin
from .core.loading import LoadingMixin
from .core.menus import MenusMixin
from .core.panels import PanelsMixin
from .core.window_dialogs import WindowDialogsMixin
from .ui import background
from .ui.background import Cancelled
from .ui.activity import hint
from .ui.busy import busy
from .processing.casa_tasks import CasaMissing
from .processing.contour_layers import default_contour_options, new_contour_layer
from .processing.dependencies import CASA_AVAILABLE
from .processing.prefetch import image_prefetcher
from .processing.image_data import ImageUnreadable
from .processing.stokes import SUN_RADIUS_ARCMIN, sun_limit, uses_rms
from .ui.errors import ask, show_error
from .processing.plot_style import (
    DEFAULT_BEAM_STYLE,
    DEFAULT_GRID_STYLE,
    DEFAULT_PLOT_SETTINGS,
    DEFAULT_SOLAR_DISK_STYLE,
    default_style,
)

logger = logging.getLogger(__name__)


def _preload_display_modules():
    """Import modules that drawing the first image otherwise waits ~1 s for:
    astropy.wcs (plot axes) and sunpy's coordinates (solar disk size)."""
    try:
        import astropy.wcs  # noqa: F401
        import sunpy.coordinates.sun  # noqa: F401
    except Exception:
        pass


class CheckUpdateThread(QThread):
    """Background thread to check for updates: on PyPI for a release, on its
    remote for a copy from git."""

    update_available = pyqtSignal(str)  # Emits what is newer: a version, or the new commits

    def run(self):
        try:
            is_available, latest_ver, error = check_for_updates(__version__)
            if is_available and latest_ver:
                self.update_available.emit(latest_ver)
        except Exception:
            pass  # Silently fail for updates


def update_matplotlib_theme():
    """Update matplotlib rcParams based on current theme."""
    rcParams.update(theme_manager.matplotlib_params)


# Initialize matplotlib with default theme
rcParams["axes.linewidth"] = 1.4
rcParams["font.size"] = 12
update_matplotlib_theme()
mplstyle.use("fast")


class SolarRadioImageTab(
    PanelsMixin,
    FigureToolbarMixin,
    LoadingMixin,
    RenderingMixin,
    CanvasMixin,
    ContoursMixin,
    FileNavigationMixin,
    PresetsMixin,
    RoiStatsMixin,
    RulerMixin,
    ProfileMixin,
    TbModeMixin,
    AnnotationsMixin,
    HpcViewMixin,
    SolarDiskMixin,
    ImageStatsMixin,
    SolarEventsMixin,
    QWidget,
):
    def __init__(self, parent=None, tab_name="", on_stage=None):
        super().__init__(parent)
        self.setObjectName(tab_name)

        # Register theme change callback for icon updates
        theme_manager.register_callback(self._on_theme_change)

        self.stokes_combo = None
        self.current_image_data = None
        self.current_wcs = None
        self.psf = None
        self.current_roi = None
        self.imagename = None
        self.solar_disk_center = None
        self.solar_disk_diameter_arcmin = 32.0
        self.solar_disk_auto_compute = True
        # Solar disk style properties
        self.solar_disk_style = default_style(DEFAULT_SOLAR_DISK_STYLE)

        # Annotations (tracked for remove/clear support)
        self.shape_annotations = []
        self.text_annotations = []
        self.arrow_annotations = []

        # Beam style properties
        self.beam_style = default_style(DEFAULT_BEAM_STYLE)

        # Grid style properties
        self.grid_style = default_style(DEFAULT_GRID_STYLE)

        # Initialize RMS box values
        self.current_rms_box = [0, 200, 0, 130]

        # File navigation state
        self._file_list = []  # List of file paths in current directory
        self._file_list_index = -1  # Current position in file list
        self._file_filter_pattern = "*"  # Glob pattern for filtering
        self._file_base_dir = None  # Base directory of loaded file

        # Remote file navigation state
        self._remote_file_list = []  # List of RemoteFileInfo for remote navigation
        self._remote_base_dir = None  # Remote directory path
        self._is_remote_mode = False  # Whether current file is from remote

        # Ruler/distance measurement state
        self._ruler_mode = False
        self._ruler_start = None  # (x, y) pixel coords
        self._ruler_line = None  # matplotlib line object
        self._ruler_text = None  # matplotlib text annotation

        # Profile cut tool state
        self._profile_mode = False
        self._profile_method = "line"  # "line" or "radial"
        self._profile_start = None  # (x, y) pixel coords
        self._profile_line = None  # matplotlib line object
        self._profile_crosshairs = []  # crosshair line objects
        self._profile_preview_line = None  # live preview line

        # Brightness temperature map state
        self._tb_mode = False  # Currently showing TB map?
        self._tb_original_imagename = None  # Original file before TB/Flux conversion
        self._tb_original_unit = None  # Original unit before conversion
        self._tb_temp_file = None  # Path to TB/Flux temp file
        self._original_flux_data = None  # Store original flux data when in TB mode
        self._original_bunit = None  # Store original unit

        # HPC (Helioprojective) conversion state
        self._original_imagename = None  # Original RA/Dec file before HPC conversion
        self._hpc_temp_file = None  # Path to HPC temp file
        self._hpc_original_imagename = (
            None  # Original HPC file before RA/Dec conversion
        )
        self._radec_temp_file = None  # Path to RA/Dec temp file (from HPC->RA/Dec)

        # Coordinate-transformed copies of contour images, by source path
        self._contour_conversions = {}

        # Track non-modal dialogs to prevent garbage collection
        self._open_dialogs = []

        # Unique ID for temp file naming (prevents collisions in multi-tab);
        # it carries the process id, so leftovers of closed sessions can be
        # told apart (processing.temp_files)
        from .processing.temp_files import session_id

        self._temp_file_id = session_id()

        # Image metadata cache for lazy WCS/colorbar computation
        # These are expensive to compute and only need to refresh when imagename changes
        self._cached_imagename = None  # Track which image is cached
        self._no_coordsys_for = None  # The image loaded, if CASA could not read it
        self._cached_fits_header = None  # FITS header cache
        self._cached_fits_flag = False  # Whether current image is FITS
        self._cached_csys = None  # CASA coordsys cache
        self._cached_summary = None  # CASA summary cache
        self._cached_csys_record = None  # CASA csys record cache

        # Debounce timers for UI responsiveness
        self._gamma_debounce_timer = None
        self._later_timers = []  # see call_later

        # Contour layers (up to MAX_CONTOUR_LAYERS) and options shared by all
        self.contour_layers = [new_contour_layer()]
        self.contour_options = default_contour_options()

        # Plot customization settings
        self.plot_settings = default_style(DEFAULT_PLOT_SETTINGS)

        # Rendering optimization state
        self._last_rendered_state = {}
        self.image_plot = None
        self.plot_title = ""  # the title over the plot (also the pane's header)
        self.compact_plot = False  # a pane of a compare page: no title, and
        self.pane_axes = False  # ticks and labels, and
        self.pane_colorbar = False  # a colorbar strip, only when asked for
        self.linked = True  # follows the other panes of its page (core/compare_sync.py)
        self.observation_time = None  # the image's time, as shown

        # View navigation: zoom/pan glides, drag panning
        self._zoom_timer = QTimer(self)
        self._zoom_timer.timeout.connect(self._perform_zoom_step)
        self._view_anim = None
        self._is_panning = False

        # Default mode
        self.region_mode = RegionMode.PAN

        on_stage = on_stage or (lambda text, percent: None)
        self.setup_ui(on_stage)
        on_stage("Setting up the controls…", 96)
        self._set_button_cursors()

    def _set_button_cursors(self):
        """Set pointing hand cursor on all buttons and interactive widgets for better UX"""
        for widget in self.chrome():
            set_hand_cursor(widget)

    def show_status_message(self, message, timeout=0, flush=True):
        """Helper method to show messages in the status bar

        ``flush`` puts the message on screen at once, before work that blocks;
        callers on every mouse move pass False, as the wait would slow them.
        """
        main_window = self.window()
        try:
            if main_window:
                main_window.statusBar().showMessage(message, timeout)
                if flush:
                    hint(message)
                    QApplication.processEvents(QEventLoop.ExcludeUserInputEvents)
        except AttributeError:
            pass

    def setup_ui(self, on_stage):
        """The canvas (the empty state until an image is loaded) fills this
        widget. The controls around it are built here for the page that
        holds the pane to place (core.compare.ImagePage): the top bar, the
        canvas bar, and the inspector's header, Display and Statistics
        pages and cursor readout. ``on_stage(text, percent)`` hears how far
        it got (the splash screen, the first time)."""
        from PyQt5.QtWidgets import QStackedWidget

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.page = None  # the ImagePage this pane is in
        on_stage("Building the top bar…", 84)
        self.top_bar = self.create_top_bar()

        on_stage("Building the image canvas…", 87)
        self._canvas_stack = QStackedWidget()
        self._canvas_stack.addWidget(self.create_empty_canvas())
        canvas_host = QWidget()
        host_layout = QVBoxLayout(canvas_host)
        host_layout.setContentsMargins(0, 0, 0, 0)
        host_layout.setSpacing(0)
        self.setup_canvas(host_layout)
        self._canvas_stack.addWidget(canvas_host)
        layout.addWidget(self._canvas_stack, 1)

        on_stage("Building the toolbar…", 90)
        self.canvas_bar = self.setup_figure_toolbar()
        on_stage("Building the inspector…", 93)
        self.create_inspector()
        self._name_icon_only_controls()

    def chrome(self):
        """This widget and the controls built for the page to place."""
        return (
            self,
            self.top_bar,
            self.canvas_bar,
            self.inspector_header,
            self.display_page,
            self.statistics_page,
            self.cursor_readout,
        )

    def _name_icon_only_controls(self):
        """Name the icon-only buttons and toolbar actions for screen readers,
        from the start of their tooltips ("Pan: drag ..." -> "Pan")."""
        from PyQt5.QtWidgets import QAbstractButton

        def short(tip):
            return tip.split("\n")[0].split(":")[0].split(" - ")[0].strip()

        for widget in self.chrome():
            for button in widget.findChildren(QAbstractButton):
                if not button.text() and not button.accessibleName() and button.toolTip():
                    button.setAccessibleName(short(button.toolTip()))
            for action in widget.findChildren(QAction):
                if not action.text() and action.toolTip():
                    action.setText(short(action.toolTip()))

    def update_tab_name_from_path(self, path):
        """The pane shows the image at ``path``: its tab is named after it
        (through the page, which names the tab for its panes). A copy made
        for another unit or frame keeps the name of the image it is of."""
        from .core.compare import is_own_copy, pane_name

        if path and self.page is not None:
            name = pane_name(self) if is_own_copy(path) else ""
            self.page.pane_renamed(self, name or os.path.basename(path.rstrip("/")))

    def schedule_plot(self, done=None):
        """Draw from the controls in a moment; then the status bar says
        ``done``, if given."""
        self._plot_done = done
        if not hasattr(self, "_plot_timer"):
            self._plot_timer = QTimer(self)
            self._plot_timer.setSingleShot(True)
            self._plot_timer.timeout.connect(self.plot_from_controls)
        self._plot_timer.start(50)

    # ------------------------------------------- what a range is kept by
    @property
    def range_locked(self):
        """Whether the display is kept for the next images (the switch
        under the range presets)."""
        switch = getattr(self, "keep_range_switch", None)
        return switch is not None and switch.isChecked()

    def range_key(self):
        """What the range shown is of: the Stokes product drawn and its
        unit. I and V are both in Jy/beam, and no ratio has a unit, so
        the unit alone does not say whether a range fits another image."""
        combo = getattr(self, "stokes_combo", None)
        product = getattr(self, "_range_stokes", None) or (combo.currentText() if combo is not None else "I")
        return product, self.display_unit()

    def _shown_display(self):
        """(range_key, vmin, vmax) of the image as it is drawn, or None."""
        params = getattr(self, "_last_norm_params", None)
        if self.current_image_data is None or params is None:
            return None
        key = getattr(self, "_shown_key", None) or self.range_key()
        return key, float(params[0]), float(params[1])

    def _display_to_keep(self):
        """With the lock on, the display the image about to be loaded
        keeps: the one a file step started from (the views a converted
        image passes through on the way are not the user's), else the one
        shown."""
        if not self.range_locked:
            return None
        return getattr(self, "_step_display", None) or self._shown_display()

    def _taken_range(self):
        """(vmin, vmax) a linked pane handed this one for its step
        (compare_sync's frame_stepped), if it is of what this image
        shows; else None."""
        given = getattr(self, "_given_range", None)
        if given is None or given[0] != self.range_key():
            return None
        return given[1], given[2]

    def with_range_note(self, message):
        """``message`` (the image is loaded), with why the kept range was
        not kept if it was not, that the image is blank if it is, and why it
        has no coordinates where there is no CASA."""
        notes = (
            getattr(self, "_range_note", ""),
            self.blank_product_note(),
            "" if CASA_AVAILABLE else "no coordinates: CASA is not installed",
        )
        return " · ".join([message, *filter(None, notes)])

    def blank_product_note(self):
        """What to say of a ratio or an angle with nothing in it: no pixel
        reaches the threshold, so every one is blank and the canvas is
        empty, which without a word looks like a failure. "" of any other
        image."""
        data = self.current_image_data
        stokes = getattr(self, "_range_stokes", None)
        if data is None or stokes is None or not uses_rms(stokes):
            return ""
        if np.isfinite(data).any():
            return ""
        threshold = getattr(self, "_loaded_threshold", None)
        sigma = f" of {threshold:g}σ" if isinstance(threshold, (int, float)) else ""
        # (an image read without its coordinates has no limit round the Sun)
        radius = getattr(self, "_loaded_sun_limit", 0.0) if self.current_wcs is not None else 0.0
        if radius:
            return (
                f"{stokes} is blank: no pixel within {radius:g}′ of the Sun reaches "
                f"the threshold{sigma}. Lower the threshold, or widen the limit "
                "beside it, to see more"
            )
        return (
            f"{stokes} is blank: no pixel reaches the threshold{sigma}. "
            "Lower the threshold to see more"
        )

    def sun_limit(self):
        """How far from the Sun's centre a ratio or the polarization angle
        is shown, in arcminutes, as the field beside the threshold has it;
        0.0 for no limit (the field empty or 0: the whole image). A field
        that is not a number stands for the limit in use."""
        entry = getattr(self, "sun_limit_entry", None)
        if entry is None:
            return float(SUN_RADIUS_ARCMIN)
        text = entry.text().strip().rstrip("′'").strip()
        if not text:
            return 0.0
        try:
            return sun_limit(float(text))
        except ValueError:
            return getattr(self, "_sun_limit", float(SUN_RADIUS_ARCMIN))

    def _range_in_boxes(self):
        """(low, high) as the Min and Max boxes give it, whichever way round,
        or (None, None) unless both are finite numbers."""
        try:
            low = float(self.vmin_entry.text())
            high = float(self.vmax_entry.text())
        except (ValueError, AttributeError):
            return None, None
        if not (np.isfinite(low) and np.isfinite(high)):
            return None, None
        if low > high:
            low, high = high, low
            self.show_range(low, high)
        return low, high

    def plot_from_controls(self):
        """plot_image with the current parameters."""
        vmin_val, vmax_val = self._range_in_boxes()
        if vmin_val is None:
            self.apply_auto_range("minmax")  # in the boxes too
        else:
            self.plot_image(
                vmin_val,
                vmax_val,
                self.stretch_combo.currentText(),
                self.cmap_combo.currentText(),
                self._current_gamma(),
            )
        if getattr(self, "_plot_after_preparing", False):
            return  # not drawn yet: ``done`` waits for that
        done, self._plot_done = getattr(self, "_plot_done", None), None
        if done:
            self.show_status_message(done)

    def plot_data(self):
        self.on_visualization_changed()

    def update_display(self, colormap_name=None):
        """
        Fast visualization update - only redraws without reloading data.
        Use this for colormap, stretch, gamma, vmin/vmax changes.
        """
        if self.current_image_data is None:
            return
        self.on_visualization_changed(colormap_name=colormap_name, reload_data=False)

    def on_visualization_changed(
        self, colormap_name=None, dir_load=False, reload_data=True
    ):
        """
        Handle visualization parameter changes.

        Args:
            colormap_name: Optional colormap to use
            dir_load: Whether this is a directory load (applies presets)
            reload_data: If False, skip load_data and just redraw (faster for viz-only changes)

        Returns True once shown, False if loading or drawing failed (after
        saying why), None if the user cancelled loading.
        """
        if not hasattr(self, "imagename") or not self.imagename:
            QMessageBox.warning(self, "No image", "Please open an image first.")
            return False

        label = self.load_label() if reload_data else "Updating the display…"
        with busy(label, self):
            return self._update_visualization(colormap_name, dir_load, reload_data)

    def _update_visualization(self, colormap_name, dir_load, reload_data):
        """on_visualization_changed's work, run with the wait cursor."""
        tight_layout = False  # (the layout itself is decided in _apply_layout_settings)

        main_window = self.window()
        if main_window:
            if reload_data:
                self.show_status_message(self.load_label())
            else:
                self.show_status_message("Updating the display…")

        stokes = self.stokes_combo.currentText() if self.stokes_combo else "I"
        try:
            threshold = float(self.threshold_entry.text())
        except (ValueError, AttributeError):
            threshold = 10.0
            if hasattr(self, "threshold_entry"):
                self.threshold_entry.setText("10.0")

        try:
            vmin_val, vmax_val = self._range_in_boxes()

            try:
                gamma = float(self.gamma_entry.text())
            except (ValueError, AttributeError):
                gamma = 1.0
                if hasattr(self, "gamma_entry"):
                    self.gamma_entry.setText("1.0")

            stretch = (
                self.stretch_combo.currentText()
                if hasattr(self, "stretch_combo")
                else "linear"
            )

            cmap = "viridis"
            requested = colormap_name or getattr(
                getattr(self, "cmap_combo", None), "currentText", lambda: ""
            )()
            if requested and requested not in plt.colormaps():
                ensure_solar_colormaps()
            if colormap_name and colormap_name in plt.colormaps():
                cmap = colormap_name
                self.cmap_combo.setCurrentText(cmap)
            elif hasattr(self, "cmap_combo"):
                cmap_text = self.cmap_combo.currentText()
                if cmap_text in plt.colormaps():
                    cmap = cmap_text
                else:
                    matches = [
                        cm for cm in plt.colormaps() if cmap_text.lower() in cm.lower()
                    ]
                    if matches:
                        cmap = matches[0]
                        self.cmap_combo.setCurrentText(cmap)
                    else:
                        logger.warning(
                            f"{cmap_text} colormap not available, using default"
                        )
                        if main_window:
                            self.show_status_message(
                                f"WARNING: {cmap_text} colormap not available, using default"
                            )
                        self.cmap_combo.setCurrentText("viridis")

            dropped = None  # (a filter, see keep_display_filters)
            # What the range lock keeps, read before the image changes
            kept = self._display_to_keep() if dir_load else None
            # Only reload data if needed (new image, stokes change, etc.)
            # Skip for visualization-only changes (colormap, stretch, gamma, vmin/vmax)
            if reload_data:
                if not dir_load and getattr(self, "_range_stokes", stokes) != stokes:
                    # The Min/Max boxes hold the range of the previously shown
                    # Stokes product, which means nothing for this one
                    vmin_val = vmax_val = None
                # A new image lacking the selected product shows Stokes I
                stokes = self.load_data(
                    self.imagename,
                    stokes,
                    threshold,
                    auto_adjust_rms=dir_load,
                    fallback_stokes="I" if dir_load else None,
                )
                self._range_stokes = stokes
                # (A new image starts unfiltered, below)
                if not dir_load:
                    dropped = self.keep_display_filters()
                    if dropped:
                        vmin_val = vmax_val = None  # the filter's, not the image's
                # What the contours need is loaded here, where the wait can
                # be cancelled: the draw below only draws
                if self.show_contours_checkbox.isChecked() and not self.prepare_contours():
                    self._contours_cancelled()
            if dir_load:
                self._range_note = ""
                held = None
                if kept is not None:
                    # The filters that were on are part of what is kept
                    self.keep_display_filters()
                    if kept[0] == self.range_key():
                        held = kept[1:]
                    else:
                        self._range_note = "range not kept (another unit or Stokes product)"
                if held is not None:
                    # The lock: this image as the last one was shown, its
                    # range, stretch, colormap and filters (no preset)
                    vmin_val, vmax_val = self._taken_range() or held
                    self.show_range(vmin_val, vmax_val)
                    self.show_range_preset(None)
                    self.plot_image(
                        vmin_val,
                        vmax_val,
                        stretch,
                        cmap,
                        gamma,
                        tight_layout=tight_layout,
                        preserve_view=False,
                    )
                else:
                    self._show_new_image(stretch, cmap, gamma, tight_layout)
                # What Reset goes back to, and what a file step converts again
                self.note_opened_display((vmin_val, vmax_val) if held is not None else None)
                if getattr(self, "_native_view", None) is None and self.current_image_data is not None:
                    self._native_view = self._view_kind()
            elif vmin_val is None or vmax_val is None:
                self.apply_auto_range("minmax")
            else:
                self.plot_image(
                    vmin_val,
                    vmax_val,
                    stretch,
                    cmap,
                    gamma,
                    tight_layout=tight_layout,
                    preserve_view=not dir_load,
                )

            if main_window:
                if dir_load:
                    img_name = os.path.basename(self.imagename)
                    self.show_status_message(self.with_range_note(f"Loaded {img_name}"))
                else:
                    self.show_status_message(
                        self.blank_product_note() or dropped or "Display updated"
                    )
            if dir_load:
                # After the caller has rescanned the directory
                QTimer.singleShot(0, self._prefetch_neighbour_files)
            return True
        except Exception as e:
            import traceback

            name = os.path.basename(str(self.imagename).rstrip("/"))
            if dir_load:
                # Show no image rather than the last one under this one's name
                self.current_image_data = None
                self.figure.clear()
                self.show_empty_hint()
                self.canvas.draw_idle()
            if isinstance(e, Cancelled):
                if main_window:
                    self.show_status_message(f"Loading {name} cancelled")
                return None
            if main_window:
                self.show_status_message(f"Could not show {name}")
            if isinstance(e, ImageUnreadable):
                message = (
                    f"{name} could not be read.\n\nCheck that it is a FITS file "
                    "or a CASA image, and that it is complete (not still being "
                    "copied or downloaded)."
                )
            elif isinstance(e, CasaMissing):
                message = f"{name} could not be read. {e}"
            else:
                message = (
                    f"Something went wrong loading or drawing {name}:\n\n{e}\n\n"
                    "The details below, and the log (View > Log console), "
                    "say more."
                )
            show_error(self, "Could not show the image", message, traceback.format_exc())
            return False

    def _show_new_image(self, stretch, cmap, gamma, tight_layout):
        """A new image as it opens with nothing kept: unfiltered, with its
        instrument's preset or from its minimum to its maximum; in the
        range a linked pane handed it for its step, if any."""
        mw = self.window()
        auto_presets = (
            hasattr(mw, "auto_preset_act") and mw.auto_preset_act.isChecked()
        )
        is_preset_matched = False

        # A new image starts unfiltered, with its background kept;
        # its preset may change both
        self.set_background_subtraction(False, redraw=False)
        self.set_radial_filter("off", redraw=False)
        given = self._taken_range()
        if auto_presets:
            is_preset_matched = self._auto_apply_instrument_preset(given)

        if not is_preset_matched:
            # Reset to defaults if the previous load was a preset
            if getattr(self, "_was_preset_image", False):
                if hasattr(self, "cmap_combo"):
                    self.cmap_combo.blockSignals(True)
                    self.cmap_combo.setCurrentText("viridis")
                    self.cmap_combo.blockSignals(False)
                if hasattr(self, "stretch_combo"):
                    self.stretch_combo.blockSignals(True)
                    self.stretch_combo.setCurrentText("linear")
                    self.stretch_combo.blockSignals(False)
                    self.update_gamma_slider_state()
                if hasattr(self, "gamma_entry"):
                    self.gamma_entry.blockSignals(True)
                    self.gamma_entry.setText("1.0")
                    self.gamma_entry.blockSignals(False)
                cmap = "viridis"
                stretch = "linear"
                gamma = 1.0

            if given is None:
                vmin_val = float(np.nanmin(self.display_data()))
                vmax_val = float(np.nanmax(self.display_data()))
                self.set_range(vmin_val, vmax_val)
                self.show_range_preset("minmax")
            else:
                vmin_val, vmax_val = given
                self.show_range(vmin_val, vmax_val)
                self.show_range_preset(None)
            # Only call plot_image here - preset methods already call it internally
            self.plot_image(
                vmin_val,
                vmax_val,
                stretch,
                cmap,
                gamma,
                tight_layout=tight_layout,
                preserve_view=False,
            )

        self._was_preset_image = is_preset_matched

    def _view_kind(self):
        """(sky frame, flux or temperature) of the image as it is drawn:
        "radec"/"solar"/None and "jy"/"k"/None."""
        from .core.compare_sync import frame_kind

        unit = (getattr(self, "_current_bunit", "") or "").strip().lower()
        scale = "k" if unit == "k" else "jy" if "jy" in unit and "beam" in unit else None
        return frame_kind(self), scale

    def set_range(self, vmin_val, vmax_val):
        if self.current_image_data is None:
            return

        # the range belongs to what is drawn (filtered, background taken
        # away), whose values differ from the image's
        data = self.display_data()
        finite = np.isfinite(data).any()
        dmin = float(np.nanmin(data)) if finite else float("nan")
        dmax = float(np.nanmax(data)) if finite else float("nan")
        if not dmax > dmin:
            # Constant or fully masked map: don't keep the previous range
            low, high = display_range(dmin, dmax)
            self.show_range(low, high)
            return

        if vmin_val < dmin:
            vmin_val = dmin
        if vmax_val > dmax:
            vmax_val = dmax
        if vmax_val <= vmin_val:
            vmax_val = vmin_val + 1e-6

        self.show_range(vmin_val, vmax_val)
        return vmin_val, vmax_val

    def show_range(self, vmin_val, vmax_val):
        """Write the display range into the Min/Max boxes, showing each start."""
        for entry, value in ((self.vmin_entry, vmin_val), (self.vmax_entry, vmax_val)):
            entry.setText(f"{value:.6g}")
            # A long number would otherwise show its end, hiding sign and digits
            entry.setCursorPosition(0)
            entry.setToolTip(f"{value:.10g}")

    def _on_threshold_edited(self):
        """Reload the image if the threshold was changed."""
        if self.current_image_data is None:
            return
        try:
            threshold = float(self.threshold_entry.text())
        except ValueError:
            return
        if threshold != getattr(self, "_loaded_threshold", None):
            self.on_visualization_changed()

    def _on_sun_limit_edited(self):
        """The limit round the Sun was edited: tidy the field and, if the
        limit changed, read again what depends on it (the ratio or angle
        shown, and the contours of one), and say what it now is."""
        limit = self.sun_limit()
        text = f"{limit:g}"
        if self.sun_limit_entry.text() != text:
            self.sun_limit_entry.setText(text)
        if limit == getattr(self, "_sun_limit", float(SUN_RADIUS_ARCMIN)):
            return
        self._sun_limit = limit
        said = (
            f"Ratios and the polarization angle are shown within {limit:g}′ of the Sun"
            if limit
            else "Ratios and the polarization angle are shown over the whole image"
        )
        if self.current_image_data is None:
            self.show_status_message(said)
            return
        # Contours of a ratio were read with the limit there was
        stale = [
            layer for layer in self.contour_layers if uses_rms(layer.get("stokes", "I"))
        ]
        for layer in stale:
            layer["contour_data"] = layer["contour_wcs"] = layer["loaded_path"] = None
        shown = getattr(self, "_range_stokes", None) or self.stokes_combo.currentText()
        redraw = stale and self.show_contours_checkbox.isChecked()
        if (uses_rms(shown) or redraw) and not self.on_visualization_changed():
            return  # (cancelled or failed: that has been said)
        self.show_status_message(self.blank_product_note() or said)

    def update_gamma_value(self):
        """Update gamma from slider - debounced for responsiveness."""
        gamma = self.gamma_slider.value() / 20.0
        self.gamma_entry.setText(f"{gamma:.1f}")

        # Only update plot if using power stretch
        if (
            self.current_image_data is not None
            and self.stretch_combo.currentText() == "power"
        ):
            # Use debouncing to avoid multiple redraws while dragging
            if self._gamma_debounce_timer is None:
                from PyQt5.QtCore import QTimer

                self._gamma_debounce_timer = QTimer(self)
                self._gamma_debounce_timer.setSingleShot(True)
                self._gamma_debounce_timer.timeout.connect(self._apply_gamma_change)

            # Only update the plot immediately if NOT dragging (e.g. keyboard or track click)
            # If dragging, we wait for sliderReleased
            if not self.gamma_slider.isSliderDown():
                # Restart the timer (30ms delay)
                self._gamma_debounce_timer.start(30)

    def _apply_gamma_change(self):
        """Actually apply the gamma change after debounce delay."""
        if self.current_image_data is None:
            return
        try:
            gamma = float(self.gamma_entry.text())
            vmin_val = float(self.vmin_entry.text())
            vmax_val = float(self.vmax_entry.text())
            stretch = self.stretch_combo.currentText()
            cmap = self.cmap_combo.currentText()
            self.plot_image(vmin_val, vmax_val, stretch, cmap, gamma)
        except ValueError:
            pass

    def update_gamma_slider(self):
        try:
            gamma = float(self.gamma_entry.text())
            # What the slider can show: a power of 0 or less draws nothing
            in_range = min(max(gamma, 0.05), 3.0)
            if in_range != gamma:
                gamma = in_range
                self.gamma_entry.setText(f"{gamma:g}")
            self.gamma_slider.blockSignals(True)
            self.gamma_slider.setValue(round(gamma * 20))
            self.gamma_slider.blockSignals(False)

            if (
                self.current_image_data is not None
                and self.stretch_combo.currentText() == "power"
            ):
                try:
                    vmin_val = float(self.vmin_entry.text())
                    vmax_val = float(self.vmax_entry.text())
                    stretch = self.stretch_combo.currentText()
                    cmap = self.cmap_combo.currentText()
                    self.plot_image(vmin_val, vmax_val, stretch, cmap, gamma)
                except ValueError:
                    pass
        except ValueError:
            self.gamma_entry.setText("1.0")
            self.gamma_slider.setValue(20)

    def on_stretch_changed(self, index):
        self.update_gamma_slider_state()
        stretch = self.stretch_combo.currentText()
        # The plot reads the range, stretch and gamma from the controls
        if self.current_image_data is not None:
            self.schedule_plot()
        if self.window():
            self.show_status_message(f"Changed stretch to {stretch}")

    def update_gamma_slider_state(self):
        """Grey what the stretch does not use: Gamma is the power
        stretch's alone, and zscale finds its own range in the image,
        whatever Min and Max say."""
        stretch = self.stretch_combo.currentText()
        is_power = stretch == "power"
        self.gamma_slider.setEnabled(is_power)
        self.gamma_entry.setEnabled(is_power)
        uses_range = stretch != "zscale"
        note = "Not used by zscale: it finds its own range in the image."
        for widget, tip in getattr(self, "_range_controls", {}).items():
            widget.setEnabled(uses_range)
            if widget is not self.levels:
                widget.setToolTip(tip if uses_range else f"{note}\n\n{tip}" if tip else note)

    def _on_theme_change(self, theme):
        """Handle theme change - update icons"""
        from .ui.styles import get_icon_path

        # Update ruler icon
        if hasattr(self, "ruler_action"):
            self.ruler_action.setIcon(
                QIcon(get_resource_path(f"assets/{get_icon_path('ruler.png')}"))
            )

        # Update profile icon
        if hasattr(self, "profile_action"):
            self.profile_action.setIcon(
                QIcon(get_resource_path(f"assets/{get_icon_path('profile.png')}"))
            )

        # The overlay rows' gears, in the theme's tones
        for row in getattr(self, "_overlay_rows", ()):
            row.refresh()

        # Update gamma slider disabled styling for new theme
        if hasattr(self, "gamma_slider") and hasattr(self, "stretch_combo"):
            self.update_gamma_slider_state()

    def on_checkbox_changed(self):
        if not hasattr(self, "current_image_data") or self.current_image_data is None:
            return

        # Determine which checkbox was changed
        sender = self.sender()
        if sender == self.show_beam_checkbox:
            status = "enabled" if self.show_beam_checkbox.isChecked() else "disabled"
            self.show_status_message(f"Beam display {status}")
        elif sender == self.show_grid_checkbox:
            status = "enabled" if self.show_grid_checkbox.isChecked() else "disabled"
            self.show_status_message(f"Grid display {status}")
        elif sender == self.show_solar_disk_checkbox:
            status = (
                "enabled" if self.show_solar_disk_checkbox.isChecked() else "disabled"
            )
            self.show_status_message(f"Solar disk display {status}")
        elif sender == self.show_contours_checkbox:
            status = (
                "enabled" if self.show_contours_checkbox.isChecked() else "disabled"
            )
            self.show_status_message(f"Contours display {status}")

        self.schedule_plot()

    def show_beam_settings(self):
        """Show non-modal beam settings dialog."""
        from .dialogs import BeamSettingsDialog

        # If dialog already exists and is visible, just raise it
        if (
            hasattr(self, "_beam_settings_dialog")
            and self._beam_settings_dialog is not None
        ):
            try:
                if self._beam_settings_dialog.isVisible():
                    self._beam_settings_dialog.raise_()
                    self._beam_settings_dialog.activateWindow()
                    return
            except RuntimeError:
                self._beam_settings_dialog = None

        dialog = BeamSettingsDialog(self, beam_style=self.beam_style)
        self._beam_settings_dialog = dialog

        # Set up for non-modal behavior
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.destroyed.connect(lambda: setattr(self, "_beam_settings_dialog", None))

        # Track dialog for garbage collection
        dialog.destroyed.connect(
            lambda: (
                self._open_dialogs.remove(dialog)
                if dialog in self._open_dialogs
                else None
            )
        )
        self._open_dialogs.append(dialog)

        dialog.show()

    def show_grid_settings(self):
        """Show non-modal grid settings dialog."""
        from .dialogs import GridSettingsDialog

        # If dialog already exists and is visible, just raise it
        if (
            hasattr(self, "_grid_settings_dialog")
            and self._grid_settings_dialog is not None
        ):
            try:
                if self._grid_settings_dialog.isVisible():
                    self._grid_settings_dialog.raise_()
                    self._grid_settings_dialog.activateWindow()
                    return
            except RuntimeError:
                self._grid_settings_dialog = None

        dialog = GridSettingsDialog(self, grid_style=self.grid_style)
        self._grid_settings_dialog = dialog

        # Set up for non-modal behavior
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.destroyed.connect(lambda: setattr(self, "_grid_settings_dialog", None))

        # Track dialog for garbage collection
        dialog.destroyed.connect(
            lambda: (
                self._open_dialogs.remove(dialog)
                if dialog in self._open_dialogs
                else None
            )
        )
        self._open_dialogs.append(dialog)

        dialog.show()

    def show_plot_customization_dialog(self):
        """Open a non-modal plot customization dialog."""
        from .dialogs import PlotCustomizationDialog

        # If dialog already exists and is visible, just raise it
        if (
            hasattr(self, "_plot_customization_dialog")
            and self._plot_customization_dialog is not None
        ):
            try:
                if self._plot_customization_dialog.isVisible():
                    self._plot_customization_dialog.raise_()
                    self._plot_customization_dialog.activateWindow()
                    return
            except RuntimeError:
                self._plot_customization_dialog = None

        dialog = PlotCustomizationDialog(self, self.plot_settings)
        self._plot_customization_dialog = dialog

        # Store reference to viewer
        viewer = self

        def on_apply():
            """Apply settings without closing dialog."""
            try:
                if sip.isdeleted(dialog):
                    return

                if not viewer:
                    try:
                        dialog.close()
                    except RuntimeError:
                        pass
                    return

                viewer.plot_settings = dialog.get_settings()
                # Refresh the plot with new settings
                if viewer.current_image_data is not None:
                    try:
                        vmin_val = float(viewer.vmin_entry.text())
                        vmax_val = float(viewer.vmax_entry.text())
                        stretch = viewer.stretch_combo.currentText()
                        cmap = viewer.cmap_combo.currentText()
                        gamma = float(viewer.gamma_entry.text())
                        viewer.plot_image(vmin_val, vmax_val, stretch, cmap, gamma)
                    except (ValueError, AttributeError):
                        viewer.plot_image()
                viewer.show_status_message("Plot settings applied")
            except RuntimeError:
                # Dialog was likely deleted during long-running plot update
                pass
            except Exception as e:
                if viewer:
                    viewer.show_status_message(f"Error applying settings: {e}")

        def on_close():
            dialog.close()

        def on_dialog_destroyed():
            if hasattr(viewer, "_plot_customization_dialog"):
                viewer._plot_customization_dialog = None

        # Its buttons here apply at once and leave the window open
        button_box = dialog.findChild(QDialogButtonBox)
        if button_box:
            bar, _ = button_bar(
                primary=("Apply", on_apply), secondary=("Close", on_close),
                extras=[("Reset to defaults", dialog.reset_to_defaults)],
            )
            button_box.parentWidget().layout().replaceWidget(button_box, bar)
            button_box.deleteLater()

        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.destroyed.connect(on_dialog_destroyed)

        # Track dialog for garbage collection
        dialog.destroyed.connect(
            lambda: (
                self._open_dialogs.remove(dialog)
                if dialog in self._open_dialogs
                else None
            )
        )
        self._open_dialogs.append(dialog)

        dialog.show()

    '''def _toggle_fullscreen(self):
        """Toggle fullscreen mode for the main window"""
        main_window = self.window()
        if main_window:
            if main_window.isFullScreen():
                main_window.showNormal()
            else:
                main_window.showFullScreen()
    '''

    def call_later(self, msec, function):
        """Call ``function`` in ``msec`` ms, unless the tab is closed first."""
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.timeout.connect(function)
        timer.start(msec)
        self._later_timers.append(timer)

    def cleanup(self):
        """Release what the tab holds once it is closed: its timers, its
        temporary files (HPC, RA/Dec, TB and converted contour images) and
        its image."""
        for timer in (
            self._zoom_timer,
            getattr(self, "_settle_timer", None),
            getattr(self, "_plot_timer", None),
            self._gamma_debounce_timer,
            *self._later_timers,
        ):
            if timer is not None:
                timer.stop()
        for path in (self._hpc_temp_file, self._radec_temp_file, self._tb_temp_file):
            if path and os.path.exists(path):
                try:
                    os.remove(path)
                except OSError:
                    pass
        self._hpc_temp_file = self._radec_temp_file = self._tb_temp_file = None
        self.remove_contour_conversions()
        self.figure.clear()
        self.image_plot = None
        self.current_image_data = None
        self._cached_transposed = None
        theme_manager.unregister_owner(self)

    def closeEvent(self, event):
        self.cleanup()
        super().closeEvent(event)

    def refresh_icons(self):
        """Refresh all icons to match the current theme."""
        if hasattr(self, "browse_action"):
            self.browse_action.setIcon(QIcon(themed_icon("browse.png")))
        for row in getattr(self, "_overlay_rows", ()):
            row.refresh()  # the gears, in the theme's tones
        if hasattr(self, "_set_summary_link"):
            self._set_summary_link()

        # Update navigation buttons (if they exist in left panel)
        if hasattr(self, "zoom_in_button"):
            self.zoom_in_button.setIcon(QIcon(themed_icon("zoom_in.png")))
        if hasattr(self, "zoom_out_button"):
            self.zoom_out_button.setIcon(QIcon(themed_icon("zoom_out.png")))
        if hasattr(self, "reset_view_button"):
            self.reset_view_button.setIcon(QIcon(themed_icon("reset.png")))
        if hasattr(self, "zoom_60arcmin_button"):
            self.zoom_60arcmin_button.setIcon(QIcon(themed_icon("zoom_60arcmin.png")))

        # Update toolbar actions (in the figure toolbar)
        if hasattr(self, "zoom_in_action"):
            self.zoom_in_action.setIcon(QIcon(themed_icon("zoom_in.png")))
        if hasattr(self, "zoom_out_action"):
            self.zoom_out_action.setIcon(QIcon(themed_icon("zoom_out.png")))
        if hasattr(self, "zoom_60arcmin_action"):
            self.zoom_60arcmin_action.setIcon(QIcon(themed_icon("zoom_60arcmin.png")))
        if hasattr(self, "reset_view_action"):
            self.reset_view_action.setIcon(QIcon(themed_icon("reset.png")))
        if hasattr(self, "pan_action"):
            self.pan_action.setIcon(QIcon(themed_icon("pan.png")))
        if hasattr(self, "rect_action"):
            self.rect_action.setIcon(QIcon(themed_icon("rectangle_selection.png")))
        if hasattr(self, "ellipse_action"):
            self.ellipse_action.setIcon(QIcon(themed_icon("ellipse_selection.png")))
        if hasattr(self, "info_action"):
            self.info_action.setIcon(QIcon(themed_icon("icons8-info-90.png")))
        if hasattr(self, "_filter_btn"):
            self._filter_btn.setIcon(QIcon(themed_icon("filter.svg")))
        if hasattr(self, "noaa_events_btn"):
            self.noaa_events_btn.setIcon(launcher_icon("activity.svg"))
        if hasattr(self, "helioviewer_btn"):
            self.helioviewer_btn.setIcon(launcher_icon("sun.svg"))
        # Update search button in colormap selector
        if hasattr(self, "colormap_selector") and hasattr(
            self.colormap_selector, "search_button"
        ):
            self.colormap_selector.search_button.setIcon(
                QIcon(themed_icon("search.png"))
            )


class SolarRadioImageViewerApp(
    MenusMixin,
    HelpMixin,
    WindowDialogsMixin,
    AnnotationCommandsMixin,
    FittingMixin,
    ExportsMixin,
    ExternalToolsMixin,
    PresetMenuMixin,
    RemoteModeMixin,
    QMainWindow,
):
    def __init__(self, imagename=None, fast_preview=False, on_stage=None):
        """``imagename`` is opened by :meth:`open_start_image`, once the
        window is up. ``on_stage(text, percent)`` hears how the building of
        the window goes (the splash screen)."""
        super().__init__()

        self._fast_preview = fast_preview
        self._start_image = None  # opens imagename: see open_start_image
        on_stage = on_stage or (lambda text, percent: None)

        # Initialize bundled fonts before any widgets are created
        theme_manager.initialize_fonts()

        self.setWindowTitle("SolarViewer")

        # Low enough for a 1920x1080 laptop at 150% (fit_to_screen lowers it
        # further where that does not fit); the bars need the width
        self.setMinimumHeight(560)
        fit_to_screen(self, 1920, 1080)
        self.setMinimumWidth(1100)

        # The image tabs: their strip at the right end of the menu bar
        self.tab_widget = DocumentTabs()
        self.tab_widget.tabCloseRequested.connect(self.close_tab)
        self.tab_widget.currentChanged.connect(self.update_window_title)
        self.tab_widget.add_tab_button.clicked.connect(self.handle_add_tab)
        self.tabs = []
        self.settings = QSettings("SolarViewer", "SolarViewer")
        self._open_dialogs = []  # Track non-modal dialogs to prevent garbage collection

        # Remote mode state
        self.remote_connection = None  # SSHConnection when connected
        self.remote_cache = None  # RemoteFileCache for downloaded files

        # Remote connection status indicator in status bar (clickable),
        # its dot green while connected and red while not
        self.remote_status_btn = StatusDotButton("Not connected")
        self.remote_status_btn.setCursor(Qt.PointingHandCursor)
        self.remote_status_btn.setToolTip("Click to connect to a remote server")
        self.remote_status_btn.clicked.connect(self._on_remote_status_clicked)
        self.statusBar().addPermanentWidget(self.remote_status_btn)

        # Update Notification Button (Hidden by default)
        self.update_btn = QPushButton("Update available")
        self.update_btn.setObjectName("StatusButton")
        set_tone(self.update_btn, "success")
        self.update_btn.setCursor(Qt.PointingHandCursor)
        self.update_btn.setVisible(False)
        self.update_btn.clicked.connect(self._on_update_clicked)
        self.statusBar().addPermanentWidget(self.update_btn)

        # Start update check in background (unless turned off: Preferences,
        # or the switch in Help > Check for updates)
        self._update_thread = CheckUpdateThread()
        self._update_thread.update_available.connect(self._on_update_available)
        if self.settings.value(CHECK_AT_STARTUP, True, type=bool):
            self._update_thread.start()

        # Import what the first image will need while the user picks one
        # (once the window is built: imports running beside its building
        # double the time it takes)
        QTimer.singleShot(
            0, lambda: threading.Thread(target=_preload_display_modules, daemon=True).start()
        )
        # Start the process that reads images
        QTimer.singleShot(0, background.warm_up)

        # Register for theme changes
        theme_manager.register_callback(self._on_theme_changed)

        # Enable drag and drop
        self.setAcceptDrops(True)

        self.statusBar().showMessage("Ready")
        on_stage("Building the menus…", 75)
        self.create_menus()
        self._place_tab_strip()

        # Set hand cursor for all interactive elements programmatically
        self._set_hand_cursor_recursive(self)

        on_stage("Building the first tab…", 81)
        first_tab = self.add_new_tab("Tab 1", on_stage)  # (the pane of the first page)

        # Apply fast preview flag from CLI
        if self._fast_preview and hasattr(first_tab, "downsample_toggle"):
            first_tab.downsample_toggle.setChecked(True)

        if imagename and os.path.exists(imagename) and fits_kind(imagename) == SPECTRUM:
            self._start_image = lambda: self.open_spectrum(imagename)
        elif imagename and os.path.exists(imagename):
            first_tab.imagename = imagename
            first_tab.dir_entry.setText(imagename)
            first_tab.update_tab_name_from_path(imagename)

            # (not if the tab is closed first)
            self._start_image = lambda: first_tab.call_later(
                0, lambda: first_tab.open_image_path(imagename)
            )
        """else:
            first_tab.imagename = get_resource_path("assets/splash.fits")
            QTimer.singleShot(
                20,
                lambda: first_tab.on_visualization_changed(
                    dir_load=True, colormap_name="inferno"
                ),
            )"""

    def open_start_image(self):
        """Open the image given to the constructor. Only now: a load says what
        it is doing in the status bar, the pill and its Cancel dialog, which
        need the window on screen (and the splash, always on top, gone)."""
        opening, self._start_image = self._start_image, None
        if opening is not None:
            opening()

    def _place_tab_strip(self):
        """The tab strip at the right end of the menu bar; on macOS, where
        the menus are in the system's bar at the top of the screen and the
        window's own bar is empty, in a row of its own above the pages."""
        from PyQt5.QtWidgets import QFrame

        native_menu_bar = sys.platform == "darwin" and not QApplication.testAttribute(
            Qt.AA_DontUseNativeMenuBar
        )
        if not native_menu_bar:
            self.menuBar().setCornerWidget(self.tab_widget.strip, Qt.TopRightCorner)
            self.setCentralWidget(self.tab_widget)
            return
        row = QFrame()
        row.setObjectName("TabRow")
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(SPACE_S, 2, 0, 2)
        row_layout.addStretch()
        row_layout.addWidget(self.tab_widget.strip)
        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(row)
        layout.addWidget(self.tab_widget, 1)
        self.setCentralWidget(central)

    def dragEnterEvent(self, event):
        """Handle drag enter events for file dropping."""
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        """Handle drop events to load images/files."""
        if event.mimeData().hasUrls():
            urls = event.mimeData().urls()

            # Use QTimer to delay processing slightly so the drag operation completes properly
            from PyQt5.QtCore import QTimer

            QTimer.singleShot(10, lambda: self._process_dropped_urls(urls))

            event.acceptProposedAction()

    def _process_dropped_urls(self, urls):
        """Process dropped URLs and open them in tabs."""
        files = [
            (i, url.toLocalFile())
            for i, url in enumerate(urls)
            if url.isLocalFile() and os.path.exists(url.toLocalFile())
        ]
        total = len(files)
        with busy(f"Opening {total} files…" if total > 1 else "Opening the file…", self):
            for number, (i, file_path) in enumerate(files, 1):
                if fits_kind(file_path) == SPECTRUM:
                    self.open_spectrum(file_path)
                    continue

                # If there's only one tab and it's empty, use it. Otherwise add tab.
                current_tab = self.tab_widget.currentWidget()
                if current_tab and not current_tab.imagename and i == 0:
                    target_tab = current_tab
                else:
                    basename = os.path.basename(file_path.rstrip("/"))
                    target_tab = self.add_new_tab(basename)

                if total > 1:
                    target_tab.batch_position = (number, total)
                shown = target_tab.open_image_path(file_path)
                target_tab.batch_position = None
                if shown is None:  # the user cancelled: the rest too
                    if total > number:
                        self.statusBar().showMessage(
                            f"Cancelled: {total - number} more not opened", 8000
                        )
                    break

    def _on_update_available(self, latest_ver):
        """Show the update button when an update is found (one the user
        asked not to hear of again stays unannounced)."""
        self.latest_version = latest_ver
        if latest_ver == self.settings.value(SKIPPED_UPDATE, ""):
            return
        self.update_btn.setText(f"Update available: {latest_ver}")
        self.update_btn.setToolTip(
            f"Newer than this copy: {latest_ver}. Click for what is new and to update."
        )
        self.update_btn.setVisible(True)

    def _on_update_clicked(self):
        """Show the software update dialog."""
        self.show_update_dialog()

    def close_tab(self, index):
        """Close the tab at the given index (the last one gives way to an
        empty tab)"""
        if index >= 0 and index < len(self.tabs):
            if len(self.tabs) == 1:
                self.add_new_tab("Tab 1")
            page = self.tabs.pop(index)
            self.tab_widget.removeTab(index)
            # A removed page is not deleted by Qt: free it and its images
            page.cleanup()
            page.deleteLater()
            # (closing the current tab moves on without always saying so)
            self.update_window_title()

    def close_current_tab(self):
        """Close the currently active tab"""
        current_idx = self.tab_widget.currentIndex()
        self.close_tab(current_idx)

    def handle_add_tab(self):
        """Handle the add tab button click"""
        names = {self.tab_widget.tabText(i) for i in range(self.tab_widget.count())}
        number = 1
        while f"Tab {number}" in names:
            number += 1
        self.add_new_tab(f"Tab {number}")

    def add_new_tab(self, name, on_stage=None):
        """A new tab, with one pane: returns the pane (the page holding it
        goes in ``tabs``)."""
        page = ImagePage(name)
        pane = SolarRadioImageTab(page, name, on_stage)
        page.add_pane(pane)
        self.tabs.append(page)
        self.tab_widget.addTab(page, name)
        self.tab_widget.setCurrentWidget(page)

        # Refresh icons to match current theme
        page.refresh_icons()

        # Apply hand cursors to the new tab
        self._set_hand_cursor_recursive(page)
        return pane

    def all_panes(self):
        """Every pane of every tab."""
        return [pane for page in self.tabs for pane in page.panes]

    def set_tab_title(self, page, title, caption=""):
        """Name ``page``'s tab (``caption``: what stands for a name too long
        for it), and the window after the current one."""
        try:
            index = self.tabs.index(page)
        except ValueError:
            return
        self.tab_widget.setTabText(index, title, caption)
        self.update_window_title()

    def update_window_title(self, *args):
        """Window title: the current tab's image, then the app name."""
        tab = self.tab_widget.currentWidget()
        if tab is not None and getattr(tab, "imagename", None):
            name = self.tab_widget.tabText(self.tab_widget.currentIndex())
            self.setWindowTitle(f"{name} — SolarViewer")
        else:
            self.setWindowTitle("SolarViewer")

    def toggle_theme(self):
        """Toggle between dark and light themes."""
        with busy("Applying the theme…", self):
            new_theme = theme_manager.toggle_theme()
        self.statusBar().showMessage(
            f"Switched to {'Light' if new_theme == 'light' else 'Dark'} mode"
        )

    def _toggle_fullscreen(self):
        """Toggle fullscreen mode for the main window."""
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    def _open_preferences_dialog(self):
        """Open the application preferences dialog (non-modal)."""
        # Reuse existing dialog or create new one
        if (
            hasattr(self, "_preferences_dialog")
            and self._preferences_dialog is not None
        ):
            try:
                self._preferences_dialog.raise_()
                self._preferences_dialog.activateWindow()
                return
            except RuntimeError:
                # Dialog was deleted
                self._preferences_dialog = None

        from .dialogs import PreferencesDialog

        self._preferences_dialog = PreferencesDialog(self)
        self._preferences_dialog.setAttribute(Qt.WA_DeleteOnClose)
        self._preferences_dialog.destroyed.connect(
            lambda: setattr(self, "_preferences_dialog", None)
        )
        self._preferences_dialog.show()

    def _on_theme_changed(self, new_theme):
        """Handle theme change events."""
        # Update matplotlib rcParams
        update_matplotlib_theme()

        # The tools' windows follow
        link = getattr(self, "_tool_link", None)
        if link is not None:
            link.broadcast({"theme": new_theme})

        # Update Qt application palette BEFORE refreshing icons
        self._update_application_palette()

        # Update theme action text
        self._update_theme_action_text()

        # Icons are pictures of the theme
        for page in self.tabs:
            page.refresh_icons()

        # Refresh tab bar theme (colors and icons)
        if hasattr(self, "tab_widget"):
            self.tab_widget.refresh_theme()

        # Refresh all matplotlib plots
        self.refresh_all_plots()

        # Re-apply hand cursors to any recreated or theme-affected widgets
        self._set_hand_cursor_recursive(self)

    def _set_hand_cursor_recursive(self, widget):
        """Recursively set PointingHandCursor for all buttons and interactive widgets."""
        set_hand_cursor(widget)


    def _update_theme_action_text(self):
        """Update theme toggle action text based on current theme."""
        if theme_manager.is_dark:
            self.theme_action.setText("Switch to light mode")
        else:
            self.theme_action.setText("Switch to dark mode")

    def _update_application_palette(self):
        """Restyle the application (palette and stylesheet) for the theme."""
        apply_theme(QApplication.instance())

    def refresh_all_plots(self):
        """Refresh all matplotlib plots to apply new theme colors."""
        palette = theme_manager.palette
        is_dark = theme_manager.is_dark

        # Use plot-specific colors for light mode, otherwise use standard palette
        if is_dark:
            fig_bg = palette["window"]
            axes_bg = palette["base"]
            text_color = palette["text"]
        else:
            fig_bg = axes_bg = palette["plot_bg"]
            text_color = palette["plot_text"]

        for tab in self.all_panes():
            if hasattr(tab, "figure") and tab.figure:
                # Update figure background
                tab.figure.set_facecolor(fig_bg)
                for text in tab.figure.texts:
                    if text.get_gid() == EMPTY_HINT_GID:
                        text.set_color(text_color)

                # Update axes if present
                for ax in tab.figure.get_axes():
                    ax.set_facecolor(axes_bg)
                    ax.tick_params(colors=text_color)
                    ax.xaxis.label.set_color(text_color)
                    ax.yaxis.label.set_color(text_color)
                    ax.title.set_color(text_color)
                    for spine in ax.spines.values():
                        spine.set_color(text_color)

                    # Handle WCSAxes
                    # WCSAxes use ax.coords for coordinate handling instead of standard xaxis/yaxis
                    if hasattr(ax, "coords"):
                        try:
                            # Update axis labels and tick labels for each coordinate
                            for coord in ax.coords:
                                # Get current label text and set with new color
                                current_label = coord.get_axislabel()
                                if current_label:
                                    coord.set_axislabel(current_label, color=text_color)
                                coord.set_ticklabel(color=text_color)
                                coord.set_ticks(color=text_color)

                            # Update frame (border) color for WCSAxes
                            if hasattr(ax.coords, "frame"):
                                ax.coords.frame.set_color(text_color)
                        except Exception as e:
                            logger.error(f"Error updating WCSAxes colors: {e}")
                            self.statusBar().showMessage(
                                f"Error updating WCSAxes colors: {e}"
                            )

                # Redraw canvas
                if hasattr(tab, "canvas") and tab.canvas:
                    tab.canvas.draw_idle()

    def keyPressEvent(self, event):
        if (
            event.key() == Qt.Key_Space
            or event.key() == Qt.Key_Return
            or event.key() == Qt.Key_Enter
        ):
            current_tab = self.tab_widget.currentWidget()
            if current_tab:
                current_tab.schedule_plot(done="Plot updated")
        elif event.key() == Qt.Key_Escape:
            # Leave a text field so the view keys work again
            current_tab = self.tab_widget.currentWidget()
            if current_tab:
                current_tab.canvas.setFocus()
        elif (
            self.tab_widget.currentWidget() is not None
            and self.tab_widget.currentWidget().handle_view_key(event)
        ):
            pass
        elif event.key() == Qt.Key_F5:
            current_tab = self.tab_widget.currentWidget()
            if current_tab:
                current_tab.apply_auto_range("minmax")
        elif event.key() == Qt.Key_F6:
            current_tab = self.tab_widget.currentWidget()
            if current_tab:
                current_tab.apply_auto_range("p1_99")
        elif event.key() == Qt.Key_F7:
            current_tab = self.tab_widget.currentWidget()
            if current_tab:
                current_tab.apply_auto_range("p01_999")
        else:
            super().keyPressEvent(event)

    def _close_other_windows(self):
        """Close the windows opened from this one as if each were closed by
        hand: it keeps its settings, and stops what it is doing. Asks first
        if that would lose work (a downloader's ``work_to_stop()`` says what).
        Whether they have all gone: one making a video closes only once that
        has stopped, and this window then closes after it."""
        others = [
            window
            for window in QApplication.topLevelWidgets()
            if window.isVisible()
            and window.windowType() in (Qt.Window, Qt.Dialog)
            and not isinstance(window, SolarRadioImageViewerApp)
        ]
        work = [window.work_to_stop() for window in others if hasattr(window, "work_to_stop")]
        work = [sentence for sentence in work if sentence]
        if work and not ask(
            self,
            "Stop and close SolarViewer?",
            " ".join(f"{sentence}." for sentence in work) + " Closing SolarViewer stops that.",
            "Stop and close",
            "Keep it open",
        ):
            return False
        for window in others:
            if not sip.isdeleted(window):
                window.close()
        self._closing_after = [w for w in others if not sip.isdeleted(w) and w.isVisible()]
        if not self._closing_after:
            return True
        self.statusBar().showMessage("Stopping what is still running, then closing…")
        QTimer.singleShot(100, self._close_after_others)
        return False

    def _close_after_others(self):
        """Close once the windows still stopping their work have gone."""
        if any(not sip.isdeleted(w) and w.isVisible() for w in self._closing_after):
            QTimer.singleShot(100, self._close_after_others)
        else:
            self.close()

    def closeEvent(self, event):
        if not self._close_other_windows():
            event.ignore()
            return
        # Gone at once: the cleaning up below takes a moment
        self.hide()
        image_prefetcher.shutdown()
        background.shutdown()
        # The tools' windows close with this one
        link = getattr(self, "_tool_link", None)
        if link is not None:
            link.close_tools()
        # Tabs get no close event of their own when the window closes
        for page in self.tabs:
            page.cleanup()
        super().closeEvent(event)

        # Ensure the entire application (including the log console) quits
        QApplication.instance().quit()


