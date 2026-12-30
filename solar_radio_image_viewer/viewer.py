"""
The main window (:class:`SolarRadioImageViewerApp`) and the pane of an image
(:class:`SolarRadioImageTab`), each put together of a mixin per feature. The mixins are in
``core/`` and ``tools/``; here is what they are made with.
"""

import logging
import math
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
    QCheckBox,
    QMainWindow,
    QWidget,
    QAction,
    QHBoxLayout,
    QVBoxLayout,
    QPushButton,
)
from PyQt5.QtCore import QByteArray, QSettings, QSize, Qt, QThread, QTimer, pyqtSignal

from .ui.styles import (
    SPACE_M,
    SPACE_S,
    theme_manager,
    set_tone,
)
from .ui.app import apply_theme, start_again_at_exit
from .ui import geometry
from .ui.document_tabs import DocumentTabs
from .ui.widgets import StatusDotButton, to_type_over
from .ui.looks import LOWER_RESOLUTION
from .utils.saved_settings import saved
from .utils.update_checker import CHECK_AT_STARTUP, SKIPPED as SKIPPED_UPDATE, check_for_updates
from .tools import (
    RegionMode,
    RoiStatsMixin,
    MeasuringMixin,
    RulerMixin,
    ProfileMixin,
    AnnotationsMixin,
    AnnotationCommandsMixin,
    ConvertedViewMixin,
    FittingMixin,
    SolarDiskMixin,
    SunOverlaysMixin,
    ImageStatsMixin,
    SolarEventsMixin,
)
from .core.presets import display_range
from .processing.colormaps import ensure_solar_colormaps
from .core.canvas import CanvasMixin
from .core.contours import ContoursMixin
from .core.exports import ExportsMixin
from .core.external_tools import ExternalToolsMixin
from .core.file_navigation import FileNavigationMixin
from .core.presets import PresetMenuMixin, PresetsMixin
from .core.rendering import RenderingMixin
from .core.compare import PAGES, ImagePage
from .core.composite import CompositeMixin
from .core.composite_controls import CompositeCommandsMixin, CompositeControlsMixin
from .core.composite_layers import CompositeLayersMixin
from .core.composite_pictures import CompositePicturesMixin
from .core.copying import CopyingMixin
from .core.help import HelpMixin
from .core.loading import LoadingMixin, why_not_shown
from .core.marks import MarksMixin
from .core.menus import MenusMixin
from .core.header import HeaderMixin, what_is_shown
from .core.display_page import DisplayPageMixin
from .core.full_screen import FullScreen
from .core.info_page import InfoPageMixin
from .core.keys_home import KeysHome
from .core.measure_page import MeasurePageMixin
from .core.image_range import ImageRangeMixin
from .core.navigation import NavigationMixin
from .core.panels import PanelsMixin
from .core.rail import RailMixin
from .core.start_page import StartPageMixin
from .core.status_line import StatusLine
from .core.time_page import TimePageMixin
from .core.planes import PlanesMixin
from .core.difference import DifferenceMenuMixin, DifferenceMixin
from .core.overview import OverviewMixin
from .core.playback import TYPED, PlaybackMixin
from .core.timeline import PaneTimeline
from .core.canvas_menu import CanvasMenuMixin
from .core.region_commands import RegionCommandsMixin
from .core.region_panel import RegionPanelMixin
from .core.screen_plot import SIZES_THERE
from .core.remote_mode import RemoteModeMixin
from .core.session import Files, KeptSessions
from .core.session_window import SessionsMixin, sessions_folder
from .core.window_commands import CommandPaletteMixin
from .core.window_dialogs import WindowDialogsMixin
from .ui import background
from .ui.background import Cancelled
from .ui.activity import hint
from .ui.beside import going_on
from .ui.busy import busy, delete_after_work, is_asking, is_busy, is_showing, show_now, waiting
from .processing.contour_layers import default_contour_options, forget_loaded, new_contour_layer
from .processing.dependencies import CASA_AVAILABLE, NO_CASA
from .processing.fits_io import COMING
from .processing.image_data import ImageNotShown
from .processing.prefetch import image_prefetcher
from .processing.series_pool import series_pool
from .processing.image_meta import disk_asked_once, flux_scale
from .processing.stokes import SUN_RADIUS_ARCMIN, sun_limit, uses_rms
from .ui.errors import ask, say_image_needed
from .ui.messages import THE_IMAGE, THE_PICTURE, Banner, FaultsOf, clear_fault, fault
from .ui.product_names import product_words
from .ui.tab_order import ReadingOrder
from .processing.plot_style import (
    DEFAULT_BEAM_STYLE,
    DEFAULT_GRID_STYLE,
    DEFAULT_PLOT_SETTINGS,
    DEFAULT_SCALE_BAR_STYLE,
    DEFAULT_SOLAR_DISK_STYLE,
    DEFAULT_SUN_GRID_STYLE,
    clear_figure,
    default_style,
    find_fonts,
    leave_users_settings,
)

logger = logging.getLogger(__name__)

EMPTY_TAB = "New tab"  # what one without an image is called
OPENS_AT = QSize(1680, 1050)  # the first time, on a screen with room for it
LEAST = QSize(960, 560)  # what the header, the tools and the inspector need: half of a common screen
WINDOW = "windows/main"  # the setting that has its size and place
STOPPING_S = 3  # so long the window waits at most, to close, for an image that is being saved to be given up


def _preload_display_modules():
    """Import modules that drawing the first image otherwise waits ~1 s for:
    astropy.wcs and its axes (the plot) and sunpy's coordinates (solar disk size);
    and find the fonts of the plot."""
    try:
        import astropy.wcs  # noqa: F401
        import astropy.visualization.wcsaxes  # noqa: F401

        find_fonts(SIZES_THERE)
        import sunpy.coordinates.sun  # noqa: F401
    except Exception:
        pass


class CheckUpdateThread(QThread):
    """Background thread to check for updates: on PyPI for a release, on its
    remote for a copy from git."""

    update_available = pyqtSignal(str)  # Emits what is newer: a version, or the new commits

    def run(self):
        try:
            is_available, latest_ver, error = check_for_updates()
            if is_available and latest_ver:
                self.update_available.emit(latest_ver)
        except Exception:
            pass  # Silently fail for updates


leave_users_settings()
rcParams.update(theme_manager.matplotlib_params)  # (apply_theme did not, if Matplotlib was not there yet)
mplstyle.use("fast")


class SolarRadioImageTab(
    HeaderMixin,
    PanelsMixin,
    DisplayPageMixin,
    MeasurePageMixin,
    TimePageMixin,
    InfoPageMixin,
    StartPageMixin,
    RailMixin,
    NavigationMixin,
    ImageRangeMixin,
    LoadingMixin,
    PlanesMixin,
    DifferenceMixin,
    RenderingMixin,
    MarksMixin,
    CanvasMixin,
    CanvasMenuMixin,
    ContoursMixin,
    FileNavigationMixin,
    PresetsMixin,
    RoiStatsMixin,
    RegionPanelMixin,
    MeasuringMixin,
    RulerMixin,
    ProfileMixin,
    AnnotationsMixin,
    ConvertedViewMixin,
    SolarDiskMixin,
    SunOverlaysMixin,
    ImageStatsMixin,
    SolarEventsMixin,
    PlaybackMixin,
    CompositeMixin,
    CompositeControlsMixin,
    CompositeLayersMixin,
    CompositePicturesMixin,
    OverviewMixin,
    QWidget,
):
    content_changed = pyqtSignal()  # its files, how it reads them or its regions may be others
    last_word = ""  # what it said last in the status bar

    def __init__(self, parent=None, tab_name="", on_stage=None):
        super().__init__(parent)
        self.setObjectName(tab_name)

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

        # The solar grid's and the scale bar's
        self.sun_grid_style = default_style(DEFAULT_SUN_GRID_STYLE)
        self.scale_bar_style = default_style(DEFAULT_SCALE_BAR_STYLE)

        # Initialize noise box values
        self.current_rms_box = [0, 200, 0, 130]
        self._boxes_in_full = {}  # {(downsample factor, a box in its pixels): what it was made of, in all pixels}

        # File navigation state
        self._file_list = []  # List of file paths in current directory
        self._file_list_index = -1  # Current position in file list
        self._file_filter_pattern = "*"  # Glob pattern for filtering
        self._file_base_dir = None  # Base directory of loaded file

        # Remote file navigation state
        self._remote_file_list = []  # List of RemoteFileInfo for remote navigation
        self._remote_base_dir = None  # Remote directory path
        self._is_remote_mode = False  # Whether current file is from remote
        self._server_image = None  # The image there (file_navigation.ServerImage)

        # The Ruler (tools/ruler.py): its points, and what a figure has of them
        self._ruler_mode = False
        self._ruler_start = None
        self._ruler_ends = None
        self._ruler_marks = []

        # The Profile tool (tools/profile.py), likewise
        self._profile_mode = False
        self._profile_method = "line"  # "line" or "radial"
        self._profile_start = None
        self._profile_cut = None
        self._profile_marks = []

        self._measured_image = None  # the image a line was begun on

        # The views of the image in another sky frame or unit than its file
        # (tools/converted_view.py)
        self.native_view = None  # The file's own (frame, unit)
        self.file_unit = None  # "jy" or "k", that of the file shown, whatever is shown of it
        self._converted = {}  # The temporary copies in others, by (frame, unit)
        self._converted_from = None  # The file they are copies of
        self._copies_before = []  # Those of the image before, till this one is on screen
        self._factor = 1.0  # What those in the other unit multiplied it by
        self._converting = None  # What is kept while one is loaded (Kept)

        # Of the session its image came with (core/session.py): the entries
        # nothing here knows, with that image; and, while the image waits for
        # a connection to its server, all there is of it, where the other
        # files that names are (core/session.py's Files), and over which
        # connection it was asked for last
        self.session_unknown = None, {}
        self.session_waiting = self.session_files = self.session_tried = None

        # How the image, its differences and its ratios were shown last
        self._looks = {}  # (core/difference.py's Look, by their kind)

        self.range_rule = None  # how the range shown was found (show_range_preset)
        self.range_by_hand = False  # the user typed it, or dragged it on the histogram
        self.range_fixed = False  # it is the one that images of this kind always have
        self._range_written = None  # the Min/Max boxes' texts, as written or taken last
        # The open settings windows, by name (see settings_window), and the cards
        # of what lies on the picture that were opened so far (dialogs/overlay_cards.py)
        self.settings_windows = {}
        self.overlay_cards = {}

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
        self._gamma_debounce_timer = QTimer(self)
        self._gamma_debounce_timer.setSingleShot(True)
        self._gamma_debounce_timer.timeout.connect(self._apply_gamma_change)
        self._loaded_threshold = 10.0  # (σ) what the image shown was read with
        self._later_timers = []  # see call_later
        self.closed = False  # (Qt deletes it some time after)

        # Contour layers (up to MAX_CONTOUR_LAYERS) and options shared by all
        self.contour_layers = [new_contour_layer()]
        self.contour_options = default_contour_options()

        # Plot customization settings
        self.plot_settings = default_style(DEFAULT_PLOT_SETTINGS)
        self._labels_were_of = {}  # what its labels were typed for (plot_style)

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

    def show_status_message(self, message, timeout=0, flush=True):
        """Helper method to show messages in the status bar

        ``flush`` puts the message on screen at once, before work that blocks;
        callers on every mouse move pass False, as the wait would slow them.
        """
        main_window = self.window()
        self.last_word = message
        try:
            if main_window:
                main_window.statusBar().showMessage(message, timeout)
                if flush:
                    hint(message)
                    with waiting():  # (a timer that comes now comes in the middle of something)
                        show_now()
        except AttributeError:
            pass

    def setup_ui(self, on_stage):
        """The canvas (the empty state until an image is loaded) fills this
        widget. The controls around it are built here for the page that
        holds the pane to place (core.compare.ImagePage): its part of the
        header, the tools, the bar under the image and the pages of the
        inspector. ``on_stage(text, percent)`` hears how far it got (the
        splash screen, the first time)."""
        from PyQt5.QtWidgets import QStackedWidget

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.page = None  # the ImagePage this pane is in
        on_stage("Building the top bar…", 84)
        self.top_bar = self.create_top_bar()

        on_stage("Building the image canvas…", 87)
        self._canvas_stack = QStackedWidget(self)
        self._canvas_stack.addWidget(self.create_empty_canvas())
        canvas_host = QWidget()
        host_layout = QVBoxLayout(canvas_host)
        host_layout.setContentsMargins(0, 0, 0, 0)
        host_layout.setSpacing(0)
        self.setup_canvas(host_layout)
        self._canvas_stack.addWidget(canvas_host)
        layout.addWidget(self._canvas_stack, 1)

        on_stage("Building the toolbar…", 90)
        self.timeline = PaneTimeline(self)
        self.rail = self.setup_rail()
        self.setup_composite_action()
        self.offer_tools(False)
        on_stage("Building the panels…", 93)
        self.create_inspector()
        self.take_usual_look()
        self._name_icon_only_controls()

    def chrome(self):
        """This widget and the controls built for the page to place."""
        return (
            self,
            self.top_bar,
            self.rail,
            self.timeline.strip,
            *(getattr(self, attribute) for _name, attribute in PAGES),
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
        (through the page, which names the tab for its panes). A pane with
        no image (it could not be shown) names nothing."""
        if path and self.imagename and self.page is not None:
            self.page.pane_renamed(self, os.path.basename(path.rstrip("/")))

    def schedule_plot(self, done=None):
        """Draw from the controls as soon as what goes on has ended; then the
        status bar says ``done``, if given."""
        self._plot_done = done
        if not hasattr(self, "_plot_timer"):
            self._plot_timer = QTimer(self)
            self._plot_timer.setSingleShot(True)
            self._plot_timer.timeout.connect(self._plot_that_is_due)
        self._plot_timer.start(0)  # (all that is changed by one click is there then, and is drawn once)

    def _plot_that_is_due(self):
        if is_showing():  # (all that it is to show may not be set yet)
            self._plot_timer.start(0)
        else:
            self.plot_from_controls()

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
        return product, self.range_unit(self.display_unit())

    def _shown_display(self):
        """(range_key, vmin, vmax) of the image as it is drawn, or None."""
        params = getattr(self, "_last_norm_params", None)
        if self.current_image_data is None or params is None:
            return None
        key = getattr(self, "_shown_key", None) or self.range_key()
        return key, float(params[0]), float(params[1])

    def _display_to_keep(self, path):
        """The display the image about to be loaded, at ``path``, keeps: the one
        a movie was in or, where one range is for all, a file step started
        from; that of the image shown, if it is only converted (show_view)
        or has the same range; else none."""
        if self._step_display is not None:
            return self._step_display
        if self._converting is not None:
            return self._converting.display
        return self.display_to_hold(path)

    def _taken_range(self):
        """(vmin, vmax) a linked pane handed this one for its step
        (compare_sync's frame_stepped), if it is of what this image
        shows; else None."""
        given = getattr(self, "_given_range", None)
        if given is None or given[0] != self.range_key():
            return None
        return given[1], given[2]

    def say_of_image(self):
        """What there is to say of the image that has come on the screen, after its name
        in the status line; nothing of most, as one sees that it is there: why it is
        another Stokes product than before, why it is no difference and why the kept
        range was not kept if they were to be, that the image is blank if it is, which
        regions it has no place for, what is the matter with its contours and its
        composite, and why it has no coordinates where there is no CASA."""
        notes = list(filter(None, (
            self.stokes_note,
            self.difference_note(),
            getattr(self, "_range_note", ""),
            self.blank_product_note(),
            self.marks_note(),
            self.contour_note(),
            self.composite_note(),
            "" if CASA_AVAILABLE else f"no coordinates: CASA {NO_CASA}",
        )))
        self.show_status_message(" · ".join([self.shown_name(), *notes]) if notes else "")

    def blank_product_note(self):
        """What to say of an image with nothing in it, whose canvas is empty,
        which without a word looks like a failure: the file has no value, or
        of a ratio or an angle no pixel reaches the threshold. "" of any
        other image."""
        data = self.current_image_data
        if data is None or np.isfinite(data).any():
            return ""
        stokes = getattr(self, "_range_stokes", None)
        if stokes is None or not uses_rms(stokes):
            what = "The image" if stokes in (None, "I") else product_words(stokes, first=True)
            return f"{what} is blank: none of its pixels has a value"
        threshold = getattr(self, "_loaded_threshold", None)
        sigma = f" of {threshold:g}σ" if isinstance(threshold, (int, float)) else ""
        # (an image read without its coordinates has no limit round the Sun)
        radius = getattr(self, "_loaded_sun_limit", 0.0) if self.current_wcs is not None else 0.0
        what = product_words(stokes, first=True)
        if radius:
            return (
                f"{what} is blank: no pixel within {radius:g}′ of the Sun reaches "
                f"the threshold{sigma}. Lower the threshold, or widen the limit "
                "beside it, to see more"
            )
        return (
            f"{what} is blank: no pixel reaches the threshold{sigma}. "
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

    def threshold(self):
        """How many times the noise a ratio, or the polarized intensity of an
        angle, has to reach to be shown: as the field has it, or, if that is
        no such number, what the image shown was read with."""
        try:
            value = float(self.threshold_entry.text())
        except ValueError:
            value = math.nan
        return value if math.isfinite(value) and value >= 0 else self._loaded_threshold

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
            self.apply_auto_range(self.usual_range())  # in the boxes too
        else:
            self.plot_image(
                vmin_val,
                vmax_val,
                self.stretch_combo.currentText(),
                self.cmap_combo.currentText(),
                self._current_gamma(),
            )
        if self._plot_put_off():
            return  # not drawn yet: ``done`` waits for that
        done, self._plot_done = getattr(self, "_plot_done", None), None
        if done:
            self.show_status_message(" · ".join(filter(None, (done, self.contour_note()))))

    def update_display(self, colormap_name=None):
        """
        Fast visualization update - only redraws without reloading data.
        Use this for colormap, stretch, gamma, vmin/vmax changes.
        """
        if self.current_image_data is None:
            return
        self.on_visualization_changed(colormap_name=colormap_name, reload_data=False)

    def on_visualization_changed(
        self, colormap_name=None, dir_load=False, reload_data=True, path=None, said="", view=None, anew=False
    ):
        """
        Handle visualization parameter changes.

        Args:
            colormap_name: Optional colormap to use
            dir_load: Whether the image is a new one (it opens as new images
                do: with its instrument's preset, or its whole range)
            reload_data: If False, skip load_data and just redraw (faster for viz-only changes)
            path: The image to open in the place of the one shown (with
                ``dir_load``). The tab goes over to it once it is read: if it
                cannot be, or the user cancels, the tab is as it was.
            said: What the status line says then of the image shown before
            view: Of a step to ``path``: the sky frame and the unit it is
                converted to first, each None for its own. The same part of
                the sky stays in view
            anew: The file may hold another image than it did: its contours are
                read again, too, once that is read

        Returns True once shown, False if loading or drawing failed (after
        saying why), None if the user cancelled loading.
        """
        if not path and not getattr(self, "imagename", None):
            say_image_needed(self)
            return False
        if reload_data and not path and not self.copy_is_here():
            return False

        label = self.load_label(path) if reload_data else "Updating the display…"
        try:
            with busy(label, self), disk_asked_once():
                return self._update_visualization(colormap_name, dir_load, reload_data, path, said, view, anew)
        finally:
            if path:
                self.read_as_it_is = self.state_before = None
                self.canvas.setUpdatesEnabled(True)
            self.drop_copies_before()

    def _update_visualization(self, colormap_name, dir_load, reload_data, path, said, view, anew):
        """on_visualization_changed's work, run with the wait cursor."""
        # Whether the tab is the new image's, or still that of the one before
        gone_over = path is None

        def go_over(coming):
            nonlocal gone_over
            gone_over = True
            # Till it is drawn, which may wait for its composite or for contours, the one
            # before is seen, and a session is of that: not half the one and half the other
            if hasattr(main_window, "_pane_state"):
                self.state_before = main_window._pane_state(self, Files())
            self.canvas.setUpdatesEnabled(False)
            self._go_over_to(path, coming, view)

        main_window = self.window()
        stokes = self.stokes_combo.currentText() if self.stokes_combo else "I"
        threshold = self.threshold()

        try:
            vmin_val, vmax_val = self._plane_range or self._range_in_boxes()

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
                        said = f"There is no colormap {cmap_text}: this is viridis"
                        logger.warning(said)
                        self.cmap_combo.setCurrentText("viridis")

            dropped = None  # (a filter, see keep_display_filters)
            another_look = False  # (that of a difference, or of an image again)
            # What the range lock keeps, read before the image changes
            kept = self._display_to_keep(path or self.imagename) if dir_load else None
            # Only reload data if needed (new image, stokes change, etc.)
            # Skip for visualization-only changes (colormap, stretch, gamma, vmin/vmax)
            if reload_data:
                if not dir_load and getattr(self, "_range_stokes", stokes) != stokes:
                    # The Min/Max boxes hold the range of the previously shown
                    # Stokes product, which means nothing for this one
                    vmin_val = vmax_val = None
                # A new image lacking the selected product shows Stokes I
                stokes = self.load_data(
                    path or self.imagename,
                    stokes,
                    threshold,
                    auto_adjust_rms=dir_load
                    and not (self._converting is not None and self._converting.pixels),
                    fallback_stokes="I" if dir_load else None,
                    on_read=go_over if path else None,
                    view=view or (None, None),
                )
                if self._converting is None:  # (else show_view does, which may only go back to what was shown)
                    clear_fault(self, THE_PICTURE)
                self._range_stokes = stokes
                if anew:
                    self.invalidate_contours()
                another_look, kept = self.go_over_to_look(kept)
                if another_look:
                    stretch, cmap = self.stretch_combo.currentText(), self.cmap_combo.currentText()
                    gamma = self._current_gamma()
                # (A new image starts unfiltered, below)
                if not dir_load:
                    dropped = self.keep_display_filters()
                    if dropped:
                        vmin_val = vmax_val = None  # the filter's, not the image's
                # What the contours need is loaded here, where the wait can
                # be cancelled: the draw below only draws
                if self.show_contours_checkbox.isChecked() and not self.prepare_contours():
                    self._contours_cancelled()
                self.follow_composite()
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
                    # The lock, or the same image converted: this one as the
                    # last one was shown, its range, stretch, colormap and
                    # filters (no preset)
                    vmin_val, vmax_val = self._taken_range() or held
                    self.show_range(vmin_val, vmax_val)
                    if kept is self._step_display and not self.range_locked:
                        self.show_range_preset(None, self.range_by_hand)  # (that of a movie was given, by no rule)
                    self.plot_image(
                        vmin_val,
                        vmax_val,
                        stretch,
                        cmap,
                        gamma,
                        preserve_view=False,
                    )
                else:
                    self._show_new_image(stretch, cmap, gamma)
                if self.native_view is None and self.current_image_data is not None:
                    self.native_view = self._view_kind()
            elif another_look:
                self.show_in_its_look(kept)
            elif vmin_val is None or vmax_val is None:
                self.apply_auto_range(self.usual_range())
            elif reload_data and self.range_rule:
                # Other pixels may be there now (another threshold, noise box
                # or resolution): a range found from them is found again
                self.apply_auto_range(self.range_rule)
            else:
                self.plot_image(
                    vmin_val,
                    vmax_val,
                    stretch,
                    cmap,
                    gamma,
                    preserve_view=not dir_load,
                )

            if main_window:
                if dir_load:
                    self.say_of_image()
                else:
                    self.show_status_message(self.blank_product_note() or dropped or self.contour_note() or said)
            if dir_load:
                # After the caller has rescanned the directory
                QTimer.singleShot(0, self._prefetch_neighbour_files)
            return True
        except Exception as e:
            if self.closed:
                return None
            import traceback

            name = self.shown_name(path)
            if dir_load and gone_over:
                # Show no image rather than the last one under this one's name
                self._show_no_image(for_now=isinstance(e, Cancelled) or self._converting is not None)
            said = self.say_why_no_image(path, e)
            if isinstance(e, Cancelled):
                if main_window:
                    self.show_status_message(f"Stopped: {name} was not read")
                return None
            if main_window:
                self.show_status_message("")  # (why is said over the picture, or in its place)
            reason, advice = why_not_shown(name, e)
            if self.batch_refused is not None:
                self.batch_refused.append((reason, traceback.format_exc()))
            elif not said:
                again = ("Try again", (lambda: self.open_path(path)) if path else self.reload_image) if COMING in reason else None
                more = "" if isinstance(e, ImageNotShown) else traceback.format_exc()
                fault(self, reason, link=again, advice=advice, detail=more, about=THE_IMAGE if path else THE_PICTURE)
            return False

    def _show_no_image(self, for_now=False):
        """The tab as it was before its first image, with nothing left of the
        last one to read or to press. ``for_now``: a converted copy of it was
        to be loaded, and what converted it shows the image again (show_view)."""
        self.current_image_data = None
        clear_figure(self.figure)
        if not for_now:
            self.forget_composite()
            self._reset_hpc_state()
            self.drop_copies_before()
            self.forget_difference()
            self.imagename = None
            self.current_wcs = self.psf = self.current_header = None
            self._current_bunit = ""
            self._last_norm_params = None
            self.show_range(0.0, 1.0)
            self.show_range_preset(None)
            self.levels.set_data(None)
            if self.page is not None:
                self.page.pane_renamed(self, "")
        self.show_empty_state()

    def _show_new_image(self, stretch, cmap, gamma, preserve_view=False):
        """A new image as it opens with nothing kept: unfiltered, with its
        instrument's preset or in its usual_range; in the range a linked pane
        handed it for its step, if any. A difference has a look of its own,
        which no preset is for."""
        mw = self.window()
        difference = self.difference_of() is not None
        auto_presets = (
            hasattr(mw, "auto_preset_act") and mw.auto_preset_act.isChecked() and not difference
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
            # Not in the look of the last image's preset
            if getattr(self, "_was_preset_image", False) and not difference:
                stretch, cmap, gamma = self.take_usual_look()

            if given is None:
                rule = self.range_chosen or self.usual_range()
                vmin_val, vmax_val, _note = self.range_by(rule)
                if self.read_as_it_is is None:
                    self.set_range(vmin_val, vmax_val)
                else:
                    self.show_range(vmin_val, vmax_val)  # (that of its file, whatever the values it was converted to)
                self.show_range_preset(rule)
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
                preserve_view=preserve_view,
            )

        if not difference:
            self._was_preset_image = is_preset_matched

    def _view_kind(self):
        """(sky frame, flux or temperature) of the image as it is drawn:
        "radec"/"solar"/None and "jy"/"k"/None."""
        from .core.compare_sync import frame_kind

        return frame_kind(self), flux_scale(getattr(self, "_current_bunit", ""))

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

        # (that of a difference reaches as far to both sides, and one for all images may lie beyond this one's)
        if self.difference_of() is None and not self.range_locked:
            vmin_val, vmax_val = max(vmin_val, dmin), min(vmax_val, dmax)
        if vmax_val <= vmin_val:
            vmax_val = vmin_val + 1e-6

        self.show_range(vmin_val, vmax_val)
        return vmin_val, vmax_val

    def show_range(self, vmin_val, vmax_val):
        """Write the display range into its two fields, showing each start."""
        for entry, value in ((self.vmin_entry, vmin_val), (self.vmax_entry, vmax_val)):
            entry.setText(to_type_over(value))
            # A long number would otherwise show its end, hiding sign and digits
            entry.setCursorPosition(0)
        self.say_range_in_full(vmin_val, vmax_val)
        self._range_written = self.vmin_entry.text(), self.vmax_entry.text()

    def _typed(self, entry, name, unit, used, empty=math.nan):
        """The number typed in ``entry``, called ``name``, with its ``unit``
        or without, 0 or more; ``empty`` for an empty field. ``used``, the
        one in use, for anything else, and the status bar says so. The field
        then shows it as a plain number, which others read there."""
        typed = entry.text().strip()
        try:
            value = float(typed.rstrip(unit).strip()) if typed else empty
        except ValueError:
            value = math.nan
        if not (math.isfinite(value) and value >= 0):
            value = used
            self.show_status_message(
                f"{name} must be a number, 0 or more{f' (not “{typed}”)' if typed else ''}: it is still {used:g}{unit[0]}"
            )
        if entry.text() != f"{value:g}":
            entry.setText(f"{value:g}")
        return value

    def _on_threshold_edited(self):
        """The threshold was typed: read the image again if it changed."""
        threshold = self._typed(self.threshold_entry, "The threshold", "σ", self._loaded_threshold)
        if self.current_image_data is not None and threshold != self._loaded_threshold:
            self.on_visualization_changed()

    def _on_sun_limit_edited(self):
        """The limit round the Sun was edited: tidy the field and, if the
        limit changed, read again what depends on it (the ratio or angle
        shown, and the contours of one), and say what it now is."""
        limit = sun_limit(self._typed(self.sun_limit_entry, "Within", "′'", self.sun_limit(), empty=0.0))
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
            forget_loaded(layer)
        shown = getattr(self, "_range_stokes", None) or self.stokes_combo.currentText()
        redraw = stale and self.show_contours_checkbox.isChecked()
        if (uses_rms(shown) or redraw) and not self.on_visualization_changed():
            return  # (cancelled or failed: that has been said)
        self.show_status_message(self.blank_product_note() or said)

    def on_checkbox_changed(self):
        if not hasattr(self, "current_image_data") or self.current_image_data is None:
            return

        switch = self.sender()
        if isinstance(switch, QCheckBox):  # ("Grid shown")
            self.show_status_message(f"{switch.text()} {'shown' if switch.isChecked() else 'hidden'}")
        self.schedule_plot()

    def settings_window(self, name, make):
        """Show the settings window ``name`` beside the image: the one that
        is open, or a new one from ``make()``. It is in ``settings_windows``
        until it is closed."""
        window = self.settings_windows.get(name)
        if window is None:
            window = self.settings_windows[name] = make()
            window.setAttribute(Qt.WA_DeleteOnClose)
            window.finished.connect(lambda: self.settings_windows.pop(name, None))
        geometry.bring_forward(window)

    def showEvent(self, event):
        super().showEvent(event)
        self._show_settings_windows(True)

    def hideEvent(self, event):
        super().hideEvent(event)
        if not event.spontaneous():  # (a window that is minimized takes them with it)
            self._show_settings_windows(False)

    def _show_settings_windows(self, shown):
        """The settings windows are there while the image they are about is:
        over that of another tab, they would seem to be about it."""
        for window in self.settings_windows.values():
            window.setAttribute(Qt.WA_ShowWithoutActivating)
            window.setVisible(shown)

    def show_plot_customization_dialog(self):
        """The title, the names of the axes, the text and the ground of the
        picture, in a window beside it."""
        from .dialogs import PlotCustomizationDialog
        from .ui.geometry import stand_beside

        def made():
            window = PlotCustomizationDialog(self, live=True)
            stand_beside(window, self.window())
            return window

        self.close_overview()  # (it is seen on the image as one types)
        self.settings_window("plot style", made)

    def call_later(self, msec, function):
        """Call ``function`` in ``msec`` ms, unless the tab is closed first."""
        timer = QTimer(self)
        timer.setSingleShot(True)

        def due():
            self._later_timers.remove(timer)
            timer.deleteLater()
            function()

        timer.timeout.connect(due)
        timer.start(msec)
        self._later_timers.append(timer)

    def cleanup(self):
        """Release what the tab holds once it is closed: its timers, its
        temporary files (HPC, RA/Dec and TB images) and its image."""
        self.closed = True
        for timer in (
            self._zoom_timer,
            getattr(self, "_settle_timer", None),
            getattr(self, "_plot_timer", None),
            self._gamma_debounce_timer,
            self._gamma_timer,
            self._levels_timer,
            *self._later_timers,
        ):
            if timer is not None:
                timer.stop()
        self.timeline.close()
        self.fits.close()
        if self._overview is not None:
            self._overview.close_down()
        self.forget_composite()
        self.leave_composite_server()
        self._drop_copies()
        self.drop_copies_before()
        zoom_box, self._zoom_box = getattr(self, "_zoom_box", None), None
        if zoom_box is not None:  # (matplotlib keeps the canvas, and so the tab, for as long as this is there)
            zoom_box.disconnect_events()
        clear_figure(self.figure)
        self.image_plot = None
        self.current_image_data = None
        self._cached_transposed = None
        theme_manager.unregister_owner(self)

    def closeEvent(self, event):
        self.cleanup()
        super().closeEvent(event)


class SolarRadioImageViewerApp(
    MenusMixin,
    SessionsMixin,
    CommandPaletteMixin,
    HelpMixin,
    WindowDialogsMixin,
    AnnotationCommandsMixin,
    CompositeCommandsMixin,
    FittingMixin,
    ExportsMixin,
    RegionCommandsMixin,
    CopyingMixin,
    ExternalToolsMixin,
    PresetMenuMixin,
    DifferenceMenuMixin,
    RemoteModeMixin,
    ReadingOrder,
    QMainWindow,
):
    pane_changed = pyqtSignal()  # another pane is the active one, or it has another image

    def __init__(self, start=None, fast_preview=False, on_stage=None):
        """``start``, a path or a list of them, is opened by
        :meth:`open_start_image`, once the window is up. ``on_stage(text,
        percent)`` hears how the building of the window goes (the splash
        screen)."""
        super().__init__()

        # Large images open at a lower resolution: typed as --fast, or chosen in Preferences
        self.fast_preview = fast_preview or saved(*LOWER_RESOLUTION)
        self._start_paths = [start] if isinstance(start, str) else list(start or [])
        self._closing_after = []  # windows this one waits for, to close
        self._restarting = False  # closing to start again
        on_stage = on_stage or (lambda text, percent: None)

        # (before there is a widget; ui.app.create_app has done it, if it made the application)
        theme_manager.initialize_fonts()

        self.setWindowTitle("SolarViewer")

        self._open_as_left()

        # The image tabs: their strip at the right end of the menu bar
        self.tab_widget = DocumentTabs()
        self.tab_widget.tabCloseRequested.connect(self.close_tab)
        self.tab_widget.currentChanged.connect(self.update_window_title)
        self.tab_widget.currentChanged.connect(self._keyboard_to_image)
        self.tab_widget.renamed.connect(self.update_window_title)
        self.tab_widget.moved.connect(lambda start, end: self.tabs.insert(end, self.tabs.pop(start)))
        self.tab_widget.add_tab_button.clicked.connect(self.handle_add_tab)
        self.tabs = []
        self.keys_home = KeysHome(self)
        self.full_screen = FullScreen(self)
        self.settings = QSettings("SolarViewer", "SolarViewer")
        self._open_dialogs = []  # Track non-modal dialogs to prevent garbage collection

        # What was open last, and what is open now
        self.kept_sessions = KeptSessions(sessions_folder())
        self.kept_sessions.take_over()

        # Remote mode state
        self.remote_connection = None  # SSHConnection when connected
        self.remote_cache = None  # RemoteFileCache for downloaded files

        # What is under the pointer, what is said, and at the right end the
        # server while there is one
        self.status_line = StatusLine(self.tab_widget.currentWidget)
        self.setStatusBar(self.status_line)
        self.tab_widget.currentChanged.connect(self.status_line.tab_changed)
        self.remote_status_btn = StatusDotButton()
        self.remote_status_btn.clicked.connect(self._on_remote_status_clicked)
        self.remote_status_btn.hide()

        # Update Notification Button (Hidden by default)
        self.update_btn = QPushButton("Update available")
        self.update_btn.setObjectName("StatusButton")
        set_tone(self.update_btn, "success")
        self.update_btn.setVisible(False)
        self.update_btn.clicked.connect(self._on_update_clicked)
        self.status_line.add(self.remote_status_btn, self.update_btn)

        # Start update check in background (unless turned off: Preferences,
        # or the switch in the window of Help > Check for updates…)
        self._update_thread = CheckUpdateThread()
        self._update_thread.update_available.connect(self._on_update_available)
        if saved(CHECK_AT_STARTUP, True):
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

        on_stage("Building the menus…", 75)
        self.create_menus()
        self._place_tab_strip()  # (first: a strip in no window would stand on the screen as one)
        self.tab_widget.put_beside(self.make_find_field())

        on_stage("Building the first tab…", 81)
        self.tell_who_comes_back()  # (it asks before this window has written any setting)
        first = self.add_new_tab(EMPTY_TAB, on_stage)
        if self._start_paths:
            first.await_image(self._start_paths[0], at_once=True)  # (not the start page, for a moment)

    def _open_as_left(self):
        """As large as it was closed, and there; the first time nearly all of
        a small screen, and with room round it on a large one."""
        self.setMinimumSize(LEAST)
        geometry.fit_to_screen(self, OPENS_AT.width(), OPENS_AT.height(), 0.94)
        there_is = geometry.available_size(self).width()
        self.setMinimumWidth(there_is if 900 <= there_is < LEAST.width() else LEAST.width())  # (at 200%: 960)
        left = saved(WINDOW, QByteArray())
        if not left.isEmpty() and self.restoreGeometry(left):
            self.setWindowState(self.windowState() & ~Qt.WindowFullScreen)
            if not self.isMaximized():  # (the screen may be a smaller one now)
                geometry.fit_to_screen(self, self.width(), self.height(), 1)

    def open_start_image(self):
        """Open the paths given to the constructor. Only now: a load says what
        it is doing in the status bar, the pill and its Cancel dialog, which
        need the window on screen (and the splash gone)."""
        paths, self._start_paths = self._start_paths, []
        self.start_keeping_session()
        if not self.reopen_at_start(paths) and paths:
            first = self.tab_widget.currentWidget()
            self.open_paths(paths)
            if first.no_image is not None and not first.no_image.why:
                first.await_image(None)  # (it was no image that was named, or not one there is)

    def _place_tab_strip(self):
        """The tab strip at the right end of the menu bar; on macOS, where
        the menus are in the system's bar at the top of the screen and the
        window's own bar is empty, in a row of its own above the pages. Between
        them stands what is wrong for all the pages, if something is: that the server
        is out of reach (``banner``), and what went wrong last (``faults``)."""
        from PyQt5.QtWidgets import QFrame

        native_menu_bar = sys.platform == "darwin" and not QApplication.testAttribute(
            Qt.AA_DontUseNativeMenuBar
        )
        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        if not native_menu_bar:
            self.menuBar().setCornerWidget(self.tab_widget.strip, Qt.TopRightCorner)
        else:
            row = QFrame()
            row.setObjectName("TabRow")
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(SPACE_S, 2, 0, 2)
            row_layout.addStretch()
            row_layout.addWidget(self.tab_widget.strip)
            layout.addWidget(row)
        self.banner, self.faults = Banner(), FaultsOf(self._on_screen)
        self.banner.close_button.clicked.connect(self._loss_was_read)
        above = QVBoxLayout()
        above.setContentsMargins(SPACE_M, 0, SPACE_M, 0)
        above.setSpacing(0)
        for banner in (self.banner, self.faults):
            banner.setProperty("under", "line")
            above.addWidget(banner)
        layout.addLayout(above)
        layout.addWidget(self.tab_widget, 1)
        self.setCentralWidget(central)

    def dragEnterEvent(self, event):
        """Files and folders of this computer can be dropped here."""
        if any(url.isLocalFile() for url in event.mimeData().urls()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        """Handle drop events to load images/files."""
        if event.mimeData().hasUrls():
            urls = event.mimeData().urls()

            # (a moment later, for the drag to end properly)
            QTimer.singleShot(10, lambda: self._process_dropped_urls(urls))

            event.acceptProposedAction()

    def _process_dropped_urls(self, urls):
        """Open the files and folders dropped on the window: one after the
        other, for a drop comes through while another file is being opened."""
        if is_busy() or is_asking():
            QTimer.singleShot(100, lambda: self._process_dropped_urls(urls))
            return
        paths = [url.toLocalFile() for url in urls if url.isLocalFile()]
        if len(paths) == 1:
            self.open_path(paths[0], chosen=True)
        elif paths:
            self.open_paths(paths)

    def _on_update_available(self, latest_ver):
        """Show the update button when an update is found (one the user
        asked not to hear of again stays unannounced)."""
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
                self.add_new_tab(EMPTY_TAB)
            page = self.tabs.pop(index)
            has_keys = page.isAncestorOf(self.focusWidget() or self)
            self.tab_widget.removeTab(index)
            # A removed page is not deleted by Qt: free it and its images
            page.cleanup()
            theme_manager.forget_with(page)
            delete_after_work(page)
            # (closing the current tab moves on without always saying so)
            self.update_window_title()
            if has_keys:  # (or what comes next in the window would have them)
                self.keys_home.give_back()

    def close_current_tab(self):
        """Close the currently active tab"""
        current_idx = self.tab_widget.currentIndex()
        self.close_tab(current_idx)

    def handle_add_tab(self):
        """Handle the add tab button click"""
        self.add_new_tab(EMPTY_TAB)

    def add_new_tab(self, name, on_stage=None, place=None):
        """A new tab, with one pane: returns the pane (the page holding it
        goes in ``tabs``). It comes last and is shown, or, given its
        ``place`` among the tabs, goes there behind the one shown."""
        page = ImagePage(name, self.tab_widget)  # (to come into the window later has all of it styled twice)
        pane = SolarRadioImageTab(page, name, on_stage)
        page.add_pane(pane)
        if place is None:
            self.tabs.append(page)
            self.tab_widget.addTab(page, name)
            self.tab_widget.setCurrentWidget(page)
        else:
            self.tabs.insert(place, page)
            self.tab_widget.insertTab(place, page, name)
        pane.downsample_toggle.setChecked(self.fast_preview)
        return pane

    def all_panes(self):
        """Every pane of every tab."""
        return [pane for page in self.tabs for pane in page.panes]

    def _keyboard_to_image(self, _index):
        """The keyboard has come along to the tab that is shown now: its image
        has it, for Space, the arrows and the letters. (Qt gives it to the
        first field of a page never seen, as those of a session are.)"""
        pane, field = self.tab_widget.currentWidget(), self.focusWidget()
        if pane is None or pane.current_image_data is None or field is None:
            return
        if pane.page.isAncestorOf(field):  # (it is not in the tab strip, say)
            pane.canvas.setFocus()

    def set_tab_title(self, page, title, caption=""):
        """Name ``page``'s tab (``caption``: what stands for a name too long
        for it), and the window after the current one."""
        try:
            index = self.tabs.index(page)
        except ValueError:
            return
        self.tab_widget.setTabText(index, title, caption)
        self.update_window_title()

    def name_window(self):
        """Window title: the current tab's image as the header has it, or the
        name the user gave the tab, then the app name."""
        tab = self.tab_widget.currentWidget()
        if tab is not None and getattr(tab, "imagename", None):
            given = self.tab_widget.tabBar().given_name(self.tab_widget.currentIndex())
            shown = what_is_shown(tab)
            self.setWindowTitle(f"{given or ' · '.join(filter(None, (shown.first, shown.own)))} — SolarViewer")
        else:
            self.setWindowTitle("SolarViewer")

    def update_window_title(self, *args):
        """The window is named after another image. The menus follow it too, and
        the tools are told of it."""
        self.name_window()
        self.refresh_commands()
        self.faults.follow()
        link = getattr(self, "_tool_link", None)
        if link is not None:
            link.images_changed()
        self.pane_changed.emit()

    def _on_screen(self):
        """What is in front: a pane, and the image it has (in K or in Solar XY it is the same)."""
        pane = self.tab_widget.currentWidget()
        return pane, pane.source_path() if pane is not None else None

    def toggle_theme(self):
        """Toggle between dark and light themes."""
        with busy("Applying the theme…", self):
            theme_manager.toggle_theme()

    def _open_preferences_dialog(self, page="", setting=""):
        """Open the preferences (not modal), at a ``page`` of theirs and one ``setting`` there."""
        from .dialogs import PreferencesDialog

        dialog = self._show_one(PreferencesDialog)
        if page:
            dialog.show_page(page, setting)

    def _on_theme_changed(self, new_theme):
        """The application, its plots and the tools' windows follow."""
        link = getattr(self, "_tool_link", None)
        if link is not None:
            link.broadcast({"theme": new_theme})

        apply_theme(QApplication.instance())

        for pane in self.all_panes():
            pane.recolour()


    def activity_area(self):
        """Where the window says what is going on (ui.activity): over the
        images, clear of the timeline and the bar under them."""
        tabs = getattr(self, "tab_widget", None)
        page = tabs.currentPage() if tabs is not None else None
        if page is None:
            return None
        alone = page.active_pane if page.layout_size == 1 else None
        return alone._canvas_stack if alone is not None and alone.overview_open() else page._grid_host

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter):
            if isinstance(self.focusWidget(), TYPED):  # (which has taken its Enter, and said what came of it)
                if event.key() != Qt.Key_Space:
                    self.keys_home.entered()
                return
            page = self.tab_widget.currentPage()
            if page is None:
                return
            if event.key() == Qt.Key_Space:
                page.player.toggle()
            elif page.active_pane is not None:
                page.active_pane.schedule_plot(done="Picture drawn again")
        elif event.key() == Qt.Key_Escape:
            # Leave a text field so the view keys work again
            current_tab = self.tab_widget.currentWidget()
            if current_tab:
                player = current_tab.page.player
                if not (player.playing or isinstance(self.focusWidget(), TYPED)):  # (those are left first)
                    if current_tab.overview_open():
                        current_tab.close_overview()
                    elif self.full_screen.on:
                        self.full_screen.toggle()
                player.stop()
                current_tab.dir_entry.restore()  # (a path typed and not opened)
                current_tab.canvas.setFocus()
        elif event.key() == Qt.Key_D and event.modifiers() == Qt.NoModifier:
            self.difference_or_image()
        elif (
            self.tab_widget.currentWidget() is not None
            and self.tab_widget.currentWidget().handle_view_key(event)
        ):
            pass
        elif not self.explain_shortcut(event):
            super().keyPressEvent(event)

    def close_other_windows(self):
        """Close the windows opened from this one as if each were closed by
        hand: it keeps its settings, and stops what it is doing. Asks first,
        once for all of them, if that would lose work: a window's
        ``work_to_stop()`` says what (a downloader's may be hidden,
        downloading in the background), and ``stop_work()``, where it has
        one, then stops it without a question of its own.
        Whether they have all gone: one making a video closes only once that
        has stopped, and this window then closes after it."""
        self._closing_after = []
        others, working = [], []
        own = going_on(self)  # (an image is being saved)
        work = [f"{one.says}." for one in own]
        for window in QApplication.topLevelWidgets():
            if window.windowType() not in (Qt.Window, Qt.Dialog) or isinstance(window, SolarRadioImageViewerApp):
                continue
            stops = window.work_to_stop() if hasattr(window, "work_to_stop") else ""
            if stops:
                working.append(window)
                work.append(f"{stops}.")
            if stops or window.isVisible():
                others.append(window)
        if work and not ask(
            self,
            "Stop and close SolarViewer?",
            " ".join(work) + " Closing SolarViewer stops that.",
            "Stop and close",
            "Keep it open",
        ):
            return False
        for one in own:
            one.stop()
        for one in own:
            one.wait(STOPPING_S)  # (nothing half-written stays)
        for window in working:
            if hasattr(window, "stop_work"):
                window.stop_work()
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

    def restart(self):
        """Close, and start SolarViewer again as it was started, with what is
        open now: for a new UI scale, or an update. Not if the closing is
        called off."""
        self._restarting = True
        if not self.close() and not self._closing_after:
            self._restarting = False

    def leave(self):
        """File > Exit."""
        if self.say_it_is_kept():
            self.close()

    def closeEvent(self, event):
        # (by the button in its title, too; not when SolarViewer closes it itself)
        if (event.spontaneous() and not self.say_it_is_kept()) or not self.close_other_windows():
            event.ignore()
            return
        self.settings.setValue(WINDOW, self.saveGeometry())
        # Gone at once: the cleaning up below takes a moment
        self.hide()
        self.close_session()
        image_prefetcher.shutdown()
        series_pool.shutdown()
        background.shutdown()
        # The tools' windows close with this one
        link = getattr(self, "_tool_link", None)
        if link is not None:
            link.close_tools()
        self.end_starting_tools()
        # Tabs get no close event of their own when the window closes
        for page in self.tabs:
            page.cleanup()
        self._drop_connection()  # (what still fetches from a server ends, not the process after it)
        super().closeEvent(event)

        # Ensure the entire application (including Messages of SolarViewer) quits
        if self._restarting:
            start_again_at_exit()
        QApplication.instance().quit()


