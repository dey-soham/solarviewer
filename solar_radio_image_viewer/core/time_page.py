"""
The inspector's page Time: the images a pane goes through, how they are played,
what the curve of the strip under the picture is, and what can be made of them.
"""

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..dialogs.form import readable_number
from ..ui.controls import Section, Switch
from ..ui.icons import set_icon
from ..ui.styles import SPACE_S, SPACE_XS
from ..ui.timeline import Arrows
from ..ui.widgets import FIELDS_AT, ElidedLabel, as_typed, field_row, link_button, segmented
from ..utils.words import counted
from .finding import how_chosen
from .playback import APART

LINE = 26  # px, the height of a line of text, with or without a link in it
IN_SIGHT = 6  # frequencies, or channels
ALL_IMAGES_TIP = "Small pictures of all of them, in the place of this one (O)"
# Where a movie goes at its end (as playback.GOES), its word, and what that means
AT_THE_END = (
    ("loop", "Loop", "After the last image the first comes again"),
    ("back", "Back and forth", "After the last image it plays back to the first, and on again"),
    ("once", "Once", "It stops at the last image"),
)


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


class PartFields(QWidget):
    """The first and the last image of the part that is played, by their times or
    their numbers, to be typed: in a line, or one under the other where they are
    longer than a time of the day. ``typed(place, text)`` is called with what was entered
    for the first (0) or the last (1)."""

    def __init__(self, typed):
        super().__init__()
        self._typed, self._shown, self._long = typed, ("", ""), None
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(0)
        self._grid.setVerticalSpacing(SPACE_S)
        self._grid.setColumnMinimumWidth(0, FIELDS_AT)
        self._names, self.fields = (QLabel("From"), QLabel("to")), (QLineEdit(), QLineEdit())
        for place, (label, field, name) in enumerate(zip(self._names, self.fields, ("From", "To"))):
            label.setObjectName("Label")
            field.setAccessibleName(f"{name}, of the part to play")
            field.editingFinished.connect(lambda place=place: self._edited(place))

    def show_ends(self, first, last, long):
        """They are called so; ``long``: more than a time of the day."""
        if long != self._long:
            self._long = long
            for widget in (*self._names, *self.fields):
                self._grid.removeWidget(widget)
            (from_label, to_label), (from_field, to_field) = self._names, self.fields
            to_label.setText("To" if long else "to")
            to_label.setContentsMargins(*(0, 0, 0, 0) if long else (SPACE_S, 0, SPACE_S, 0))
            self._grid.addWidget(from_label, 0, 0)
            self._grid.addWidget(from_field, 0, 1, 1, 3 if long else 1)
            self._grid.addWidget(to_label, *(1, 0) if long else (0, 2))
            self._grid.addWidget(to_field, *(1, 1, 1, 3) if long else (0, 3))
        self._shown = first, last
        for field, text in zip(self.fields, self._shown):
            if not (field.hasFocus() and field.isModified()):  # (somebody is typing there)
                field.setText(text)
                field.setCursorPosition(0)

    def put_back(self):
        """What was typed is none of them."""
        for field, text in zip(self.fields, self._shown):
            field.setText(text)

    def _edited(self, place):
        text = self.fields[place].text().strip()
        self.fields[place].setModified(False)
        if text != self._shown[place]:
            self._typed(place, text)


class FittingLabel(ElidedLabel):
    """Says as much as there is room for: the first of its texts (``setTexts``)
    that fits, or the last one shortened. The whole is in its tooltip."""

    _shorter = ()

    def setTexts(self, whole, *shorter):
        self._shorter = shorter
        self.setFullText(whole)

    def elided(self, mode, width):
        metrics, texts = self.fontMetrics(), (self._full, *self._shorter)
        fits = (text for text in texts if metrics.horizontalAdvance(text) <= width - 2)
        return next(fits, metrics.elidedText(texts[-1], mode, max(0, width - 2)))


class SpectrumSection(Section):
    """The frequencies there are images at, or the channels of the cube: the
    ``spectrum`` as a list, and up and down to the next."""

    def __init__(self, spectrum):
        from ..dialogs.frequency_list import SpectrumList

        super().__init__(spectrum.kind)
        self._spectrum = spectrum
        self.said, self.arrows = FittingLabel(role="Caption", mode=Qt.ElideRight), Arrows(beside=True)
        self.said.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.head.addWidget(self.said, 1)
        self.head.addWidget(self.arrows)
        self.arrows.stepped.connect(spectrum.step)
        self.rows = SpectrumList(spectrum, IN_SIGHT)
        self.rows.setFocusPolicy(Qt.TabFocus)  # (after a press the keys are the picture's)
        self.rows.told.connect(self._say)
        self.body.addWidget(self.rows)

    def _say(self):
        """What the bars are of; and where the arrows go from what is on screen."""
        rows, spectrum = self.rows, self._spectrum
        said = rows.when, rows.unit, rows.in_powers
        self.set_title(spectrum.kind)
        self.said.setTexts(*spectrum.in_short(*said))
        whole = spectrum.words(*said)
        for widget in (self.said, self.rows):
            widget.setToolTip(whole)
        self.arrows.tell(spectrum.current(), len(spectrum.names()), *spectrum.steps)


class TimePageMixin:
    """Builds the page Time of a pane, and keeps what it says current.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``channels``, ``_file_base_dir``, ``_file_filter_pattern``, ``_file_list``, ``files_chosen``, ``find_image``,
    ``_first_file_btn``, ``_folder_name``, ``frequencies``,
    ``_is_remote_mode``, ``_last_file_btn``, ``page``, ``planes``, ``_remote_base_dir``, ``setup_navigation``,
    ``shown_name``, ``source_path``, ``timeline``, ``toggle_overview``, ``_update_nav_buttons``, ``which_files``,
    ``why_no_overview``, ``window``
    """

    def _time_page(self):
        self.setup_navigation()
        page, layout = self._blank_page("Time")
        page.setProperty(APART, True)  # (a movie goes on, whatever is said of how)
        body = layout.parentWidget()  # (each section in its place from the first: see _blank_page)
        images, play, curve, make = (
            self._series_section(body), self._play_section(body), self._curve_section(body), self._make_section(body)
        )
        for section in (images, play, curve, make):
            layout.addWidget(section)
        self._not_on_a_server = play, curve  # (whose images are fetched one at a time)
        layout.addStretch()
        self._time_layout, self._across = layout, {}  # the SpectrumSection of each spectrum that had a choice
        self._update_nav_buttons()  # (they are there now)
        self.setup_one_range()
        return page

    def _series_section(self, page):
        section, lines = Section("Images", parent=page), QVBoxLayout()
        lines.setSpacing(0)
        self.series_label = ElidedLabel()
        self.series_label.setMinimumHeight(LINE)
        lines.addWidget(self.series_label)
        # From when to when they go: two links, to the first and to the last
        self._to_label, self._zone_label = QLabel("to"), QLabel("UTC")
        self._to_label.setContentsMargins(SPACE_XS, 0, 0, 0)  # (as beside a link that does not begin the line)
        self._ends_line, ends = QWidget(), (self._first_file_btn, self._to_label, self._last_file_btn, self._zone_label)
        self._ends_line.setLayout(self._line(*ends, apart=0))
        self._ends_line.layout().setContentsMargins(0, 0, 0, 0)
        lines.addWidget(self._ends_line)
        self._highest_label = FittingLabel(mode=Qt.ElideRight, least=12)
        self.highest_button = link_button("Go there", self._go_to_highest, flush=True)
        self._highest_line = QWidget()
        highest = QHBoxLayout(self._highest_line)
        highest.setContentsMargins(0, 0, 0, 0)
        highest.setSpacing(SPACE_S)
        highest.addStrut(LINE)
        highest.addWidget(self._highest_label, 1)
        highest.addWidget(self.highest_button)
        lines.addWidget(self._highest_line)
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

    def _play_section(self, page):
        section = Section("Play", parent=page)
        speeds = _of_actions(self.timeline.strip.speeds.actions())
        section.body.addWidget(field_row("Images/s", speeds))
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
        self.part_switch.setToolTip("Shift+drag along the strip marks it, and its ends can be dragged there")
        self.part_switch.clicked.connect(self.timeline.mark_part_here)
        section.body.addWidget(self.part_switch)
        self._part_fields = PartFields(self.timeline.mark_part_typed)
        section.body.addWidget(self._part_fields)
        return section

    def _curve_section(self, page):
        line = self.timeline
        section = Section("Curve in the strip", fold="time_curve", parent=page)
        self._curve_choice = QComboBox()
        # (its longest entry asked for more than the inspector has)
        self._curve_choice.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        for place, (name, curve) in enumerate(line.curves.items()):
            self._curve_choice.addItem(curve.iconText(), name)
            self._curve_choice.setItemData(place, curve.toolTip(), Qt.ToolTipRole)
        self._curve_choice.activated.connect(lambda place: line.curves[self._curve_choice.itemData(place)].trigger())
        section.body.addWidget(field_row("Value", self._curve_choice))
        section.body.addWidget(field_row("Measured", _of_actions(line.measured_in.values())))
        section.body.addWidget(field_row("Scale", _of_actions(line.scalings.values())))
        return section

    def _make_section(self, page):
        section, buttons = Section("Make", parent=page), []
        for text, icon, tip, does in (
            ("Light curves and spectra…", "chart-line",
             "Light curves of several regions, spectra, time–distance maps and source positions from these images "
             "(Ctrl+Shift+T)", lambda: self.timeline.show_in_window()),
            ("Save video…", "film", "", lambda: self.window().show_create_video_dialog()),
            ("All images", "layout-grid", ALL_IMAGES_TIP, self.toggle_overview),
        ):
            button = QPushButton(text)
            button.setToolTip(tip)
            button.clicked.connect(lambda _on, does=does: does())
            set_icon(button, icon)
            buttons.append(button)
        curves, self.video_button, self.all_images_button = buttons
        section.body.addLayout(self._line(curves))
        section.body.addLayout(self._line(self.video_button, self.all_images_button, apart=SPACE_S))
        return section

    def _show_across(self):
        """The frequencies, and the channels, have a section where there are several."""
        for place, spectrum in enumerate((self.frequencies, self.channels), 1):
            section, several = self._across.get(spectrum), len(spectrum.names()) > 1
            if section is None and several:
                section = self._across[spectrum] = SpectrumSection(spectrum)
                self._time_layout.insertWidget(place if self.frequencies in self._across else 1, section)
            if section is not None:
                section.setVisible(several)

    # ------------------------------------------------------------ what it says
    def show_time_page(self):
        """The images are others, or are gone through in another way."""
        if not hasattr(self, "part_switch") or getattr(self, "page", None) is None:
            return  # (it is still being built)
        line, strip = self.timeline, self.timeline.strip
        track, count = strip.track, len(line.steps)
        self._show_across()
        kind, named = line.kind, strip.named and count > 1  # (each has a time, or a frequency)
        folder = self._remote_base_dir if self._is_remote_mode else self._file_base_dir
        where = self.shown_name() if line.along_planes else self._folder_name()
        chosen = "" if line.along_planes else self.files_chosen()
        what = counted(count, kind) + (f" {how_chosen(chosen)}" if chosen else "")
        self.series_label.setMode(Qt.ElideRight if chosen else Qt.ElideMiddle)  # (which files comes first)
        self.series_label.setFullText(" · ".join(filter(None, (what, where))))
        self.series_label.setToolTip(as_typed("\n".join(filter(None, (
            self.source_path() if line.along_planes else folder,
            "" if line.along_planes else f"Those {how_chosen(self._file_filter_pattern)}",
        )))))

        for button, place, word in ((self._first_file_btn, 0, "First"), (self._last_file_btn, count - 1, "Last")):
            button.setText(strip.when_in_short(place) if named and strip.has_name(place) else f"{word} {kind}")
        self._to_label.setText("to" if named else "·")
        self._zone_label.setVisible(named and strip.timed)
        alone = not count or count == 1 and line.place_on_screen() == 0  # (neither a first nor a last, and no curve)
        self._ends_line.setVisible(not alone)

        highest, word = track.highest, line.highest_word
        self.highest_button.setVisible(highest >= 0)
        if highest >= 0:
            when = strip.when_in_short(highest) if named and strip.has_name(highest) else strip.number_text(highest)
            value = f"{word} {when} · {readable_number(track.values[highest])}"
            self._highest_label.setTexts(f"{value} {line.unit}".strip(), value, f"{word} {when}")
        else:
            self._highest_label.setTexts(f"{word}: being measured" if line.measures else "")
        self.offer_highest()
        self._highest_line.setVisible(not (alone or line.on_server))  # (of theirs there is no curve)

        self.follow_switch.setChecked(line.following)
        why_not = line.why_not_follow()
        self.follow_switch.setEnabled(line.following or not why_not)
        self.follow_switch.setVisible(self.follow_switch.isEnabled())
        self.follow_switch.setToolTip(
            why_not or "Images written into the folder come onto the strip, and each is shown while the last one is on screen"
        )

        for section in self._not_on_a_server:
            section.setVisible(not line.on_server)
        why_no_overview = self.why_no_overview()
        self.all_images_button.setEnabled(not why_no_overview)
        self.all_images_button.setToolTip(why_no_overview or ALL_IMAGES_TIP)

        player = self.page.player
        goes = [goes for goes, _word, _tip in AT_THE_END].index(player.goes)
        self._goes_group.button(goes).setChecked(True)
        self.part_switch.setChecked(track.part is not None)
        self.part_switch.setEnabled(count > 2)
        if track.part is not None:
            ends = [strip.when_text(place, own=False) if named else f"{place + 1:,}" for place in track.part]
            self._part_fields.show_ends(*ends, strip.over_days or named and not strip.timed)
        self._part_fields.setVisible(track.part is not None)
        line.refresh_choices()
        self._curve_choice.setCurrentIndex(self._curve_choice.findData(line.quantity))
        self._curve_choice.setToolTip(line.curves[line.quantity].toolTip())
        self.video_button.setToolTip(
            f"A video file of the {kind}s of this cube" if line.along_planes else "A video file of the images of this folder"
        )

    def offer_highest(self):
        """One can go to where the curve is highest, unless one is there."""
        line = self.timeline
        elsewhere = line.strip.playing or line.strip.track.highest != line.place_on_screen()
        self.highest_button.setEnabled(elsewhere)
        self.highest_button.setToolTip("" if elsewhere else f"The {line.kind} on screen is the one")

    def _go_to_highest(self):
        line = self.timeline
        if line.strip.track.highest >= 0:
            self.page.player.go_to(self, line.steps[line.strip.track.highest])
