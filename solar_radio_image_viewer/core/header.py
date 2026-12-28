"""
What stands over the image: the file, Stokes, and what the image is in (its
unit, its coordinates).
"""

import os

from PyQt5 import sip
from PyQt5.QtCore import QSize, Qt
from PyQt5.QtGui import QIcon
from PyQt5.QtWidgets import QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton

from ..processing.dependencies import CASA_AVAILABLE, NO_CASA
from ..ui.conversion_control import ConversionControl
from ..ui.icons import launcher_icon, themed_icon
from ..ui.open_image import path_from_text
from ..ui.stokes_picker import StokesPicker
from ..ui.widgets import PathEdit, vrule
from .figure_toolbar import _CanvasBar


def _clock(time):
    """``time`` ("2023-03-10T13:24:07.3") as a clock reading ("13:24")."""
    text = str(time)
    if "T" in text:
        text = text.split("T", 1)[1]
    elif " " in text:
        text = text.split(" ", 1)[1]
    return text[:5] if len(text) >= 5 and text[2] == ":" else str(time)


class HeaderMixin:
    """Builds what stands over the image of a pane, and keeps it in step.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.
    """

    # ------------------------------------------------------------ top bar
    def create_top_bar(self):
        """The bar above the image: the file and Stokes. Returns the widget."""
        bar = _CanvasBar()
        bar.setObjectName("TopBar")
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(14, 7, 14, 7)
        layout.setSpacing(14)
        rule = vrule()

        # The file: typed or pasted and entered, or chosen with the icon
        self.dir_entry = PathEdit()
        self.dir_entry.setPlaceholderText("FITS file or CASA image")
        self.dir_entry.setAccessibleName("Image shown")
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
            QIcon(themed_icon("fd_folder.svg")), QLineEdit.LeadingPosition
        )
        self.browse_action.setToolTip("Open a FITS file or CASA image (Ctrl+O)")
        self.browse_action.triggered.connect(self.select_file_or_directory)
        layout.addWidget(self.dir_entry, 1)
        layout.addWidget(rule)

        # Stokes
        self.stokes_label = QLabel("Stokes")
        self.stokes_label.setObjectName("Hint")
        self.stokes_picker = StokesPicker()
        self.stokes_combo = self.stokes_picker.combo
        self.stokes_combo.currentTextChanged.connect(self.on_stokes_changed)
        layout.addWidget(self.stokes_label)
        layout.addWidget(self.stokes_picker)

        # Where the window has no room for all of it (a laptop at 200%) the
        # word goes, which the buttons and the tooltips say as well
        bar.optional = [[rule, self.stokes_label]]
        return bar

    def _open_entered_path(self):
        """Open the path typed or pasted into the file field."""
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
            "This needs an image in Jy/beam or K, with beam information",
        )
        self.tb_btn.setEnabled(False)  # enabled when the units are Jy/beam or K
        self.tb_btn.clicked.connect(self._toggle_tb_mode)
        layout.addWidget(self.tb_btn)

        self.hpc_btn = ConversionControl(
            ("RA/Dec", "Solar XY"),
            {"HPC": 0, "RA/DEC": 1},
            "Reproject the image between equatorial (RA/Dec) and helioprojective "
            "(Solar XY) coordinates.",
            "This needs an image with sky coordinates" if CASA_AVAILABLE else f"This needs CASA, which {NO_CASA}",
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

    def show_header_context(self, time):
        """What the header says of the image shown, at ``time``."""
        loaded = self.current_image_data is not None
        if not loaded:
            self.tb_btn.clear()
            self.hpc_btn.clear()
            for button in (self.tb_btn, self.hpc_btn, self.noaa_events_btn, self.helioviewer_btn):
                button.setEnabled(False)  # (loading an image enables them)
        when = f" around {_clock(time)} UTC" if time else "" if loaded else " of an image, once one is open"
        self.noaa_events_btn.setToolTip(
            f"Solar activity{when} — NOAA events, active regions, CMEs"
        )
        self.helioviewer_btn.setToolTip(f"Helioviewer images{when} — SDO, SOHO, STEREO and more, with this image's field boxed")
