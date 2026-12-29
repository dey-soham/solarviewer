"""
The tools that work on the image, and what is drawn on it by hand.

A tool is a mixin with its methods, in a module of its own; ``viewer.py`` puts them together:

- ``SolarRadioImageTab``: RoiStatsMixin, MeasuringMixin, RulerMixin,
  ProfileMixin, AnnotationsMixin, ConvertedViewMixin, SolarDiskMixin,
  SunOverlaysMixin, ImageStatsMixin, SolarEventsMixin
- ``SolarRadioImageViewerApp``: AnnotationCommandsMixin, FittingMixin

Mixins have no ``__init__``; the state they use (e.g. ``self._ruler_mode``,
``self.canvas``) is still initialised in the host class.

The other modules are what the tools are made of:

- ``geometry``: which pixel a place is in, snapping, boxes turned and resized by their handles
- ``histogram``, ``histogram_plot``, ``region_histogram``: how often each value is found in a
  region, that painted, and the window of its own for it
- ``profile_panel``, ``profile_plot``: the panel of a profile over the picture, and its plot;
  ``plot_files``, ``save_figure``: the numbers and the figure of a plot, to be taken along
- ``annotation_model``, ``annotation_card``, ``annotation_ui``: what an annotation is, the
  card of its settings, and its frame and handles over the picture
- ``place_fields``, ``place_names``: fields for a place on an image, and where the names of
  marked places stand
- ``noise_box``: the section Noise of the page Measure
- ``disk_switch``: the switch of the solar disk
- ``distance_line``, ``series_layer``: what the window Light curves shows on the image: the
  line of a time-distance map, and the rest
- ``preview``: the colours that stand out on an image, and lines that follow the mouse
"""

from .annotations import AnnotationCommandsMixin, AnnotationsMixin
from .converted_view import ConvertedViewMixin
from .fitting import FittingMixin
from .image_stats import ImageStatsMixin
from .measuring import MeasuringMixin
from .profile import ProfileMixin
from .roi_stats import RegionMode, RoiStatsMixin
from .ruler import RulerMixin
from .solar_disk import SolarDiskMixin
from .solar_events import SolarEventsMixin
from .sun_overlays import SunOverlaysMixin

__all__ = [
    "RegionMode",
    "RoiStatsMixin",
    "MeasuringMixin",
    "RulerMixin",
    "ProfileMixin",
    "AnnotationsMixin",
    "AnnotationCommandsMixin",
    "FittingMixin",
    "ConvertedViewMixin",
    "SolarDiskMixin",
    "SunOverlaysMixin",
    "ImageStatsMixin",
    "SolarEventsMixin",
]
