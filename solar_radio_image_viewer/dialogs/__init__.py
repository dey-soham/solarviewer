"""
Dialogs package for SolarViewer. A dialog is loaded when it is first asked
for: the windows that are programs of their own take small pieces from here
(``form``), and would load CASA with all of them.
"""

from importlib import import_module

_MODULES = {
    "AboutDialog": "about",
    "ContourSettingsDialog": "contour_settings",
    "ImageInfoDialog": "image_info",
    "PhaseShiftDialog": "phase_shift",
    "CoordinateTransformationDialog": "coordinate_transform",
    "PlotCustomizationDialog": "plot_customization",
    "BeamSettingsDialog": "beam_settings",
    "GridSettingsDialog": "grid_settings",
    "SunGridSettingsDialog": "sun_overlay_settings",
    "ScaleBarSettingsDialog": "sun_overlay_settings",
    "PreferencesDialog": "preferences",
    "RadioCalculatorDialog": "radio_calculator",
    "UpdateDialog": "update_dialog",
    "UpdateCheckThread": "update_dialog",
    "UnitConversionDialog": "unit_conversion",
    "FormatConversionDialog": "format_conversion",
    "ShortcutsDialog": "shortcuts",
}


def __getattr__(name):
    if name not in _MODULES:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return getattr(import_module(f".{_MODULES[name]}", __name__), name)
