"""
From image to image of the folder (and from plane to plane of a cube): the
buttons, with where one is between them.
"""

from PyQt5.QtCore import QPointF, QSize, Qt
from PyQt5.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QToolButton, QWidget

from ..ui.icons import launcher_icon
from ..ui.styles import themed
from .planes import PlaneStepper
from .playback import APART

NAV_ICON = 14  # the file navigation's icons, which share the bar's narrowest gap
NAV_WIDTH = 22  # of a file navigation button

# The file navigation's marks: lines on a 16px grid, drawn as the SVG icons are
NAV_MARKS = {
    "first": (((11, 4), (7, 8), (11, 12)), ((4.5, 4), (4.5, 12))),
    "prev": (((10, 4), (6, 8), (10, 12)),),
    "next": (((6, 4), (10, 8), (6, 12)),),
    "last": (((5, 4), (9, 8), (5, 12)), ((11.5, 4), (11.5, 12))),
}


def _nav_icon(marks, palette):
    """An icon of ``marks`` in the theme, greyed while its button is disabled."""
    icon = QIcon()
    for mode, colour in ((QIcon.Normal, "text_strong"), (QIcon.Disabled, "disabled")):
        for scale in (1, 2):
            pixmap = QPixmap(NAV_ICON * scale, NAV_ICON * scale)
            pixmap.fill(Qt.transparent)
            painter = QPainter(pixmap)
            painter.setRenderHint(QPainter.Antialiasing)
            painter.scale(pixmap.width() / 16, pixmap.height() / 16)
            painter.setPen(QPen(QColor(palette[colour]), 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            for line in marks:
                painter.drawPolyline(*[QPointF(x, y) for x, y in line])
            painter.end()
            icon.addPixmap(pixmap, mode)
    return icon


class NavigationMixin:
    """Builds the navigation of a pane.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.
    """

    @staticmethod
    def _nav_button(name, slot, marks=None):
        """One of the file buttons; its tooltip comes with the file list
        (_update_nav_buttons)."""
        button = QToolButton()
        button.setAutoRaise(True)
        button.setFixedWidth(NAV_WIDTH)
        button.setIconSize(QSize(NAV_ICON, NAV_ICON))
        button.setAccessibleName(name)
        button.clicked.connect(slot)
        if marks is not None:
            themed(button, lambda palette: button.setIcon(_nav_icon(marks, palette)))
        return button

    def setup_navigation(self):
        """The buttons through the files, and through the planes of a cube.
        Returns the widget."""
        holder = QWidget()
        nav = QHBoxLayout(holder)
        nav.setContentsMargins(0, 0, 0, 0)
        nav.setSpacing(0)
        self._first_file_btn = self._nav_button(
            "First file in the folder", self._on_first_file, NAV_MARKS["first"]
        )
        self._prev_file_btn = self._nav_button(
            "Previous file in the folder", lambda: self.step_by_button("prev"), NAV_MARKS["prev"]
        )
        self._file_pos_label = QLabel("—/—")
        self._file_pos_label.setObjectName("Meta")
        self._file_pos_label.setAlignment(Qt.AlignCenter)
        # Room for a count like 12/345, the text centred in it so a short
        # one leaves no gap before the next button
        self._file_pos_label.setMinimumWidth(
            self._file_pos_label.fontMetrics().horizontalAdvance("00/000") + 8
        )
        self._next_file_btn = self._nav_button(
            "Next file in the folder", lambda: self.step_by_button("next"), NAV_MARKS["next"]
        )
        self._last_file_btn = self._nav_button(
            "Last file in the folder", self._on_last_file, NAV_MARKS["last"]
        )
        self._filter_btn = self._nav_button("File filter", self._show_filter_dialog)
        self._playlist_btn = self._nav_button("File list", self._show_playlist_dialog)
        self._overview_btn = self._nav_button("Overview", self.toggle_overview)
        self._overview_btn.setCheckable(True)
        self._overview_btn.setProperty(APART, True)
        for button, icon in (
            (self._filter_btn, "filter.svg"), (self._playlist_btn, "fd_list.svg"), (self._overview_btn, "overview.svg"),
        ):
            themed(
                button,
                lambda _palette, button=button, icon=icon: button.setIcon(launcher_icon(icon, NAV_ICON)),
            )
        self._update_nav_buttons()
        for widget in (
            self._first_file_btn,
            self._prev_file_btn,
            self._file_pos_label,
            self._next_file_btn,
            self._last_file_btn,
            self._filter_btn,
            self._playlist_btn,
            self._overview_btn,
        ):
            nav.addWidget(widget)
        # Of a cube, its planes too
        plane_buttons = [
            self._nav_button("Previous plane", lambda: self.step_by_button("prev", "plane"), NAV_MARKS["prev"]),
            self._nav_button("Next plane", lambda: self.step_by_button("next", "plane"), NAV_MARKS["next"]),
        ]
        self.plane_stepper = PlaneStepper(*plane_buttons, self)
        nav.addWidget(self.plane_stepper)
        for button in (self._prev_file_btn, self._next_file_btn, *plane_buttons):
            button.setProperty(APART, True)  # (a step sees to a movie itself)
        return holder
