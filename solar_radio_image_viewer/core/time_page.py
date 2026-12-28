"""
The inspector's page Time: the images a pane goes through, how they are played,
what the curve of the strip under the picture is, and what can be made of them.
"""

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QButtonGroup,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
)

from ..dialogs.form import readable_number
from ..ui.controls import Choice, Section, Segments, Switch
from ..ui.icons import set_icon
from ..ui.styles import CONTROL_HEIGHT, SPACE_S, SPACE_XS
from ..ui.widgets import ElidedLabel, as_typed, link_button, segmented
from .display_page import FIELDS_AT

LINE = 26  # px, the height of a line of text, with or without a link in it
# Where a movie goes at its end (as playback.GOES), its word, and what that means
AT_THE_END = (
    ("loop", "Loop", "After the last image the first comes again"),
    ("back", "Back and forth", "After the last image it plays back to the first, and on again"),
    ("once", "Once", "It stops at the last image"),
)


def _row(name, field):
    """``field`` after its ``name``, from where the fields of all pages begin to
    the right edge."""
    row, label = QHBoxLayout(), QLabel(name)
    row.setSpacing(0)
    row.addStrut(CONTROL_HEIGHT)
    label.setObjectName("Label")
    label.setFixedWidth(FIELDS_AT)
    row.addWidget(label)
    if field.sizePolicy().expandingDirections() & Qt.Horizontal or isinstance(field, Segments):
        row.addWidget(field, 1)
    else:
        row.addWidget(field)
        row.addStretch()
    return row


def _segments(buttons):
    """The ``buttons`` as one choice, as wide as there is room: each what its
    words need, and a share of the rest."""
    group = segmented(buttons, stretch=True)
    group.setProperty("tight", True)
    for place, button in enumerate(buttons):
        group.layout().setStretch(place, button.sizeHint().width())
    return group


def _of_actions(actions):
    """The choice that ``actions`` are, one of which is in use, as segments."""
    buttons = []
    for action in actions:
        button = QToolButton()
        button.setDefaultAction(action)
        button.setToolButtonStyle(Qt.ToolButtonTextOnly)
        button.setAccessibleName(action.text())
        buttons.append(button)
    return _segments(buttons)


class TimePageMixin:
    """Builds the page Time of a pane, and keeps what it says current.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_file_base_dir``, ``_file_filter_pattern``, ``_file_list``, ``find_image``, ``_first_file_btn``, ``_folder_name``,
    ``_is_remote_mode``, ``_last_file_btn``, ``page``, ``planes``, ``_remote_base_dir``, ``setup_navigation``,
    ``shown_name``, ``source_path``, ``timeline``, ``toggle_overview``, ``_update_nav_buttons``, ``which_files``,
    ``window``
    """

    def _time_page(self):
        self.setup_navigation()
        page, layout = self._blank_page()
        for section in (self._series_section(), self._play_section(), self._curve_section(), self._make_section()):
            layout.addWidget(section)
        layout.addStretch()
        self._update_nav_buttons()  # (they are there now)
        self.setup_one_range()
        return page

    def _series_section(self):
        section, lines = Section("Images"), QVBoxLayout()
        lines.setSpacing(0)
        self.series_label = ElidedLabel()
        self.series_label.setMinimumHeight(LINE)
        lines.addWidget(self.series_label)
        # From when to when they go: two links, to the first and to the last
        self._to_label, self._zone_label = QLabel("to"), QLabel("UTC")
        lines.addLayout(self._line(self._first_file_btn, self._to_label, self._last_file_btn, self._zone_label))
        self._highest_label = ElidedLabel(mode=Qt.ElideRight, least=12)
        self._highest_label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        self.highest_button = link_button("Go there", self._go_to_highest)
        lines.addLayout(self._line(self._highest_label, self.highest_button))
        section.body.addLayout(lines)

        self._playlist_btn = QPushButton("Find an image…")
        self._playlist_btn.setAccessibleName("Find an image…")
        self._playlist_btn.clicked.connect(lambda: self.find_image())
        self._filter_btn = QPushButton("Which files…")
        self._filter_btn.setAccessibleName("Which files…")
        self._filter_btn.clicked.connect(lambda: self.which_files())
        section.body.addLayout(self._line(self._playlist_btn, self._filter_btn, apart=SPACE_S))
        self.follow_switch = Switch("Show new images as they are written")
        self.follow_switch.clicked.connect(lambda on: self.timeline.follow(on))
        section.body.addWidget(self.follow_switch)
        return section

    @staticmethod
    def _line(*widgets, apart=SPACE_XS):
        line = QHBoxLayout()
        line.setSpacing(apart)
        line.addStrut(LINE)
        for widget in widgets:
            line.addWidget(widget)
        line.addStretch()
        return line

    def _play_section(self):
        section = Section("Play")
        speeds = _of_actions(self.timeline.strip.speeds.actions())
        section.body.addLayout(_row("Images/s", speeds))
        self._goes_group, buttons = QButtonGroup(self), []
        for number, (goes, word, tip) in enumerate(AT_THE_END):
            button = QPushButton(word)
            button.setCheckable(True)
            button.setToolTip(tip)
            button.clicked.connect(lambda _on, goes=goes: self.page.player.set_goes(goes))
            self._goes_group.addButton(button, number)
            buttons.append(button)
        section.body.addWidget(_segments(buttons))
        self.part_switch = Switch("Play a part only")
        self.part_switch.clicked.connect(self.timeline.mark_part_here)
        self._part_label = QLabel()
        self._part_label.setObjectName("Caption")
        section.body.addLayout(self._line(self.part_switch, self._part_label, apart=SPACE_S))
        return section

    def _curve_section(self):
        line = self.timeline
        section = Section("Curve in the strip", fold="time_curve")
        self._curve_choice = Choice(menu=QMenu(self))
        self._curve_choice.menu().setToolTipsVisible(True)
        self._curve_choice.menu().addActions(line.curves.values())
        section.body.addLayout(_row("Value", self._curve_choice))
        section.body.addLayout(_row("Measured", _of_actions(line.measured_in.values())))
        section.body.addLayout(_row("Scale", _of_actions(line.scalings.values())))
        return section

    def _make_section(self):
        section, buttons = Section("Make"), []
        for text, icon, tip, does in (
            ("Light curves and spectra…", "chart-line",
             "Light curves of several regions, spectra, time–distance maps and source positions from these images "
             "(Ctrl+Shift+T)", lambda: self.window().show_time_series()),
            ("Save video…", "film", "", lambda: self.window().show_create_video_dialog()),
            ("All images", "layout-grid", "Small pictures of all of them, in the place of this one (O)", self.toggle_overview),
        ):
            button = QPushButton(text)
            button.setToolTip(tip)
            button.clicked.connect(lambda _on, does=does: does())
            set_icon(button, icon)
            buttons.append(button)
        curves, self.video_button, images = buttons
        section.body.addLayout(self._line(curves))
        section.body.addLayout(self._line(self.video_button, images, apart=SPACE_S))
        return section

    # ------------------------------------------------------------ what it says
    def show_time_page(self):
        """The images are others, or are gone through in another way."""
        if not hasattr(self, "part_switch") or getattr(self, "page", None) is None:
            return  # (it is still being built)
        line, strip = self.timeline, self.timeline.strip
        track, count = strip.track, len(line.steps)
        kind = self.planes().kind.lower() if line.along_planes else "image"
        folder = self._remote_base_dir if self._is_remote_mode else self._file_base_dir
        where = self.shown_name() if line.along_planes else self._folder_name()
        self.series_label.setFullText(" · ".join(filter(None, (f"{count:,} {kind}{'s' * (count != 1)}", where))))
        self.series_label.setToolTip(as_typed("\n".join(filter(None, (
            self.source_path() if line.along_planes else folder,
            "" if line.along_planes else f"Those named {self._file_filter_pattern}",
        )))))

        timed = track.times is not None and count > 1
        for button, place, word in ((self._first_file_btn, 0, "First"), (self._last_file_btn, count - 1, "Last")):
            button.setText(strip.when_text(place) if timed else f"{word} {kind}")
        self._to_label.setText("to" if timed else "·")
        self._zone_label.setVisible(timed)

        highest, word = track.highest, line.highest_word
        self.highest_button.setVisible(highest >= 0)
        if highest >= 0:
            when = strip.when_text(highest) if timed else strip.number_text(highest)
            value = f"{readable_number(track.values[highest])} {line.unit}".strip()
            self._highest_label.setFullText(f"{word} {when} · {value}")
        else:
            self._highest_label.setFullText(f"{word}: being measured" if line.measures else "")

        self.follow_switch.setChecked(line.following)
        why_not = line.why_not_follow()
        self.follow_switch.setEnabled(line.following or not why_not)
        self.follow_switch.setToolTip(
            why_not or "Images written into the folder come onto the strip, and each is shown while the last one is on screen"
        )

        player = self.page.player
        goes = [goes for goes, _word, _tip in AT_THE_END].index(player.goes)
        self._goes_group.button(goes).setChecked(True)
        self.part_switch.setChecked(track.part is not None)
        self.part_switch.setEnabled(count > 2 and not self._is_remote_mode)
        self.part_switch.setToolTip(
            "Shift+drag along the strip marks it, and its ends can be dragged there"
        )
        said = "" if track.part is None else " to ".join(
            strip.when_text(place) if timed else f"{place + 1:,}" for place in track.part
        )
        self._part_label.setText(said)
        line.refresh_choices()
        self._curve_choice.setText(line.curves[line.quantity].text())
        self.video_button.setToolTip(
            f"A video file of the {kind}s of this cube" if line.along_planes else "A video file of the images of this folder"
        )

    def _go_to_highest(self):
        line = self.timeline
        if line.strip.track.highest >= 0:
            self.page.player.go_to(self, line.steps[line.strip.track.highest])
