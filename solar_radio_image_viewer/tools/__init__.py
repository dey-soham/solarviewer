"""
Interactive analysis tools for SolarViewer.

Each module provides a mixin class holding one tool's methods. The mixins are
combined into the main classes in ``viewer.py``:

- ``SolarRadioImageTab``: RoiStatsMixin, MeasuringMixin, RulerMixin,
  ProfileMixin, AnnotationsMixin, ConvertedViewMixin, SolarDiskMixin,
  SunOverlaysMixin, ImageStatsMixin, SolarEventsMixin
- ``SolarRadioImageViewerApp``: AnnotationCommandsMixin, FittingMixin

Mixins have no ``__init__``; the state they use (e.g. ``self._ruler_mode``,
``self.canvas``) is still initialised in the host class.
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
