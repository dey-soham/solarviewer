"""
The panel at the right of the dynamic spectrum viewer: cleaning first, then the
colours and their range (spectra_colours.py), averaging and the frequency axis,
and what was measured last (spectra_measured.py). At its foot the values under the
pointer, and what there is of that time elsewhere.
"""

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..ui.controls import Section, SplitButton, Switch, show_state
from ..ui.folding_page import APART
from ..ui.styles import CONTROL_HEIGHT, SPACE_L, SPACE_M, SPACE_S, SPACE_XS
from ..ui.widgets import ElidedLabel, ScrollPage, link_button, quiet_button
from ..ui.work_window import Block, Rows
from .spectra_common import NAMES, set_usable

INDENT = 28  # pixels: what a step sets stands under its name, not under its number
WHAT_IT_REMOVES = (
    "Takes out what transmitters on the ground add, and the steady background of each channel, so that bursts stand out."
)


class _SidePage(ScrollPage):
    """The blocks of the panel, one under the other."""

    def __init__(self, blocks, parent):
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(SPACE_L, SPACE_L, SPACE_L, SPACE_L)
        layout.setSpacing(APART)
        for block in blocks:
            layout.addWidget(block)
        layout.addStretch()
        super().__init__(body, fades=True, parent=parent)

    def bring(self, block):
        """``block`` into sight, once it is laid out."""
        QTimer.singleShot(0, lambda: self.ensureWidgetVisible(block, 0, SPACE_L))


class _Step(QWidget):
    """One of the steps of the cleaning, with its number, which is filled while it
    is on: in its first line what switches it, under that what it sets."""

    def __init__(self, number, name, *fields):
        super().__init__()
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(SPACE_XS)
        head = QHBoxLayout()
        head.setSpacing(SPACE_S)
        self.dot = QLabel(str(number))
        self.dot.setObjectName("StepNumber")
        self.dot.setProperty("small", "true")
        self.dot.setAlignment(Qt.AlignCenter)
        title = QLabel(name)
        title.setObjectName("Strong")
        head.addWidget(self.dot)
        head.addWidget(title)
        head.addStretch(1)
        for field in fields:
            head.addWidget(field, 1 if isinstance(field, ElidedLabel) else 0)
        head.addStrut(CONTROL_HEIGHT)
        column.addLayout(head)
        self.body = QVBoxLayout()
        self.body.setContentsMargins(INDENT, 0, 0, 0)
        self.body.setSpacing(SPACE_S)
        column.addLayout(self.body)
        self.set_on(False)

    def set_on(self, on):
        self.dot.setProperty("on", "true" if on else "false")
        self.dot.style().unpolish(self.dot)
        self.dot.style().polish(self.dot)

    def say(self, text="", role="Hint"):
        """A sentence of it. Returns its label."""
        label = QLabel(text)
        label.setObjectName(role)
        label.setWordWrap(True)
        self.body.addWidget(label)
        return label


class SpectraSideMixin:
    """The panel of :class:`MainWindow`.

    Host attributes/methods used:

    ``FREQUENCY_AXES``, ``_apply_binning``, ``_bandpass_method``,
    ``_bandpass_scope``, ``_bin``, ``_colours_section``,
    ``_frequency_axis_setting``, ``_is_bandpass_enabled``, ``_mask_words``,
    ``_measured_section``, ``_nav_mode``, ``_range_section``, ``_redisplay``,
    ``_rfi_enabled``, ``_rfi_settings_changed``, ``_set_frequency_axis``,
    ``_undivided_text``, ``_update_status_summary``, ``extendAllAct``,
    ``extendSelectedAct``, ``onBandpassMethodChanged``, ``onBandpassNorm``,
    ``onBandpassScopeChanged``, ``onClearMasks``, ``onExtendDefault``,
    ``onImageAtTime``, ``onRfiToggled``, ``openRfiSettings``,
    ``showActivityAtTime``, ``showHelioviewerAtTime``, ``turn_edges``
    """

    def _side_panel(self):
        panel = QFrame(self.mainSplitter)
        panel.setObjectName("Inspector")
        column = QVBoxLayout(panel)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        self.cleanBlock, self.coloursBlock = self._clean_section(), self._colours_section()
        blocks = (
            self.cleanBlock, self.coloursBlock, self._range_section(), self._averaging_section(), self._measured_section(),
        )
        self.sideScroll = _SidePage(blocks, panel)
        column.addWidget(self.sideScroll, 1)
        column.addWidget(self._foot())
        return panel

    # -------------------------------------------------------------- cleaning
    def _clean_section(self):
        """Changes of the data, for the whole file, and saved with it: a switch for
        what most want, and the steps that it takes, in their order."""
        section = Section("Clean")
        self.cleanSwitch = Switch("Remove interference and background")
        self.cleanSwitch.setToolTip(WHAT_IT_REMOVES)
        self.cleanSwitch.toggled.connect(self.onCleanToggled)
        section.body.addWidget(self.cleanSwitch)

        self.rfiSlider = QSlider(Qt.Horizontal)
        self.rfiSlider.setRange(0, 100)
        self.rfiSlider.setValue(50)
        self.rfiSlider.setProperty("usual", 50)  # (a double click goes back to it)
        self.rfiSlider.setToolTip(
            "How weak something may be and still count as interference: strong finds more, and may take parts of "
            "bursts too. The middle suits most files"
        )
        self.rfiSlider.setAccessibleName("Interference, from gentle to strong")
        self._rfi_timer = QTimer(self)
        self._rfi_timer.setSingleShot(True)
        self._rfi_timer.timeout.connect(self._rfi_settings_changed)
        self.rfiSlider.valueChanged.connect(lambda _: self._rfi_timer.start(300))
        gentle, strong = QLabel("Gentle"), QLabel("Strong")
        self.strengthRow = QWidget()
        strength = QHBoxLayout(self.strengthRow)
        strength.setContentsMargins(0, 0, 0, 0)
        strength.setSpacing(SPACE_S)
        for part, stretch in ((gentle, 0), (self.rfiSlider, 1), (strong, 0)):
            if stretch == 0:
                part.setObjectName("Caption")
            strength.addWidget(part, stretch)
        section.body.addWidget(self.strengthRow)

        # What it does; once it is on how much of what is shown it takes, what
        # it leaves out, and why
        self.rfiNote = QLabel(WHAT_IT_REMOVES)
        self.rfiNote.setObjectName("Hint")
        self.rfiNote.setWordWrap(True)
        section.body.addWidget(self.rfiNote)
        # (where a burst rises as steeply as interference: the other way with sharp edges)
        self.edgesBtn = link_button("", self.turn_edges, flush=True)
        self.edgesBtn.setToolTip("In this and in other files. Interference settings… has the switch")
        self.edgesBtn.hide()
        section.body.addWidget(self.edgesBtn, 0, Qt.AlignLeft)

        self.stepsBlock = Block("Steps", "", "spectrum/steps")
        self.stepsBlock.heading.setProperty("small", "true")  # (a part of this section)
        self.stepsBlock.folded.connect(lambda _closed: self._sum_up_steps())
        self.stepsBlock.body.setContentsMargins(0, 0, 0, 0)
        self.stepsBlock.body.setSpacing(SPACE_M)
        for step in (self._masks_step(), self._interference_step(), self._background_step()):
            self.stepsBlock.body.addWidget(step)
        section.body.addWidget(self.stepsBlock)
        return section

    def _masks_step(self):
        self.maskSummary = ElidedLabel(role="Caption", mode=Qt.ElideRight)
        self.maskSummary.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.masksCard = step = _Step(1, "Masks", self.maskSummary)
        step.say("Drag boxes with Mask, at the left, over what to hide. They hold for the whole file, and are "
                 "there again when it is opened the next time.")
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        menu.addAction(self.extendSelectedAct)
        menu.addAction(self.extendAllAct)
        self.extendMaskBtn = SplitButton("Hide at all times", slot=self.onExtendDefault, menu=menu)
        self.clearMaskBtn = QPushButton("Clear")
        self.clearMaskBtn.setAutoDefault(False)
        self.clearMaskBtn.setAccessibleName("Clear the masks")
        self.clearMaskBtn.setToolTip("Remove all masks and Keep boxes. Undo brings them back")
        self.clearMaskBtn.clicked.connect(self.onClearMasks)
        deeds = QHBoxLayout()
        deeds.setSpacing(SPACE_S)
        deeds.addWidget(self.extendMaskBtn)
        deeds.addWidget(self.clearMaskBtn)
        deeds.addStretch()
        step.body.addLayout(deeds)
        return step

    def _interference_step(self):
        """Found by itself (rfi_flagging.py), in all that is shown and saved."""
        self.rfiSettingsBtn = quiet_button("Settings…", self.openRfiSettings)
        self.rfiSettingsBtn.setToolTip("What counts as interference, what comes in its place, and how it is shown")
        self.rfiBtn = Switch()
        self.rfiBtn.setAccessibleName("Interference")
        self.rfiBtn.setToolTip("Take out interference alone, in all that is shown and saved")
        self.rfiBtn.toggled.connect(self.onRfiToggled)
        self.rfiCard = step = _Step(2, "Interference", self.rfiSettingsBtn, self.rfiBtn)
        step.say("What transmitters on the ground and the receiver add (radio frequency interference, RFI): spikes, "
                 "narrow lines, sharp edges. The slider above says how much is taken.")
        self.edgesNote = step.say()  # (which of them are not looked for in the file shown, and why)
        self.edgesNote.hide()
        return step

    def _background_step(self):
        """Each channel's median over time, divided out or subtracted."""
        self.normBtn = Switch()
        self.normBtn.setAccessibleName("Background")
        self.normBtn.setToolTip("Take out each channel's median over time: the receiver's response and the quiet Sun")
        self.normBtn.toggled.connect(self.onBandpassNorm)
        self.bgCard = step = _Step(3, "Background", self.normBtn)
        self.bandpassMethodCombo = QComboBox()
        self.bandpassMethodCombo.addItem("Divide", "divide")
        self.bandpassMethodCombo.addItem("Subtract", "subtract")
        self.bandpassMethodCombo.setToolTip(
            "Divide: how many times the background. Subtract: how much above it, in the file's unit"
        )
        self.bandpassMethodCombo.setAccessibleName("Divide or subtract")
        self.bandpassMethodCombo.currentIndexChanged.connect(self.onBandpassMethodChanged)
        self.bandpassScopeCombo = QComboBox()
        self.bandpassScopeCombo.addItem("Whole file", "file")
        self.bandpassScopeCombo.addItem("Page", "page")
        self.bandpassScopeCombo.setCurrentIndex(self.bandpassScopeCombo.findData(self._bandpass_scope))
        self.bandpassScopeCombo.setAccessibleName("The times the background is taken over")
        self.bandpassScopeCombo.setToolTip("The times that the median is taken over")
        self.bandpassScopeCombo.currentIndexChanged.connect(self.onBandpassScopeChanged)
        choices = QHBoxLayout()
        choices.setSpacing(SPACE_S)
        choices.addWidget(self.bandpassMethodCombo, 1)
        choices.addWidget(self.bandpassScopeCombo, 1)
        step.body.addLayout(choices)
        self.bandpassDescription = step.say()
        self._describe_background()
        return step

    def _describe_background(self):
        """The choice of times, named after the time bar's mode, and what the step
        does as it is set."""
        page = self.bandpassScopeCombo.findData("page")
        self.bandpassScopeCombo.setItemText(
            page, {"Windowed": "Each page", "Range": "The range"}.get(self._nav_mode, "Whole file")
        )
        over = {"Windowed": "each page", "Range": "the range"}.get(self._nav_mode, "the whole file")
        if self._bandpass_scope == "file":
            over = "the whole file"
        does = "Divides each channel by its" if self._bandpass_method == "divide" else "Subtracts each channel's"
        blank = self._undivided_text()
        self.bandpassDescription.setText(f"{does} median over {over}.{f' {blank}.' if blank else ''}")

    def onCleanToggled(self, on):
        """Interference and background together, drawn once."""
        self._rfi_enabled = self._is_bandpass_enabled = on
        self._show_steps()
        self._update_status_summary()
        self._redisplay()
        self.statusBar().showMessage(
            self._undivided_text() if on else "Interference and background are in the spectrum again", 5000
        )

    def _show_steps(self):
        """The switches of the steps, and the one of both, as they are."""
        for switch, on in (
            (self.rfiBtn, self._rfi_enabled), (self.normBtn, self._is_bandpass_enabled),
            (self.cleanSwitch, self._rfi_enabled and self._is_bandpass_enabled),
        ):
            show_state(switch, on)
        self.rfiCard.set_on(self._rfi_enabled)
        self.bgCard.set_on(self._is_bandpass_enabled)
        set_usable(self.strengthRow, "" if self._rfi_enabled else "How much interference is taken once that is on")

    def _sum_up_steps(self):
        """Beside "Steps", while they are closed, what of them is on that the
        switch over them does not say."""
        on = self._mask_words()
        if self._rfi_enabled != self._is_bandpass_enabled:
            on.append("interference" if self._rfi_enabled else "background")
        self.stepsBlock.set_aside("" if self.stepsBlock.is_open() else " · ".join(on))
        self.masksCard.set_on(bool(self._mask_words()))

    # -------------------------------------------------- averaging, the axis
    def _averaging_section(self):
        self.averagingBlock = block = Block("Averaging and axis", "", "spectrum/averaging")
        block.body.setContentsMargins(0, 0, 0, 0)
        rows = Rows()
        rows.setColumnMinimumWidth(0, NAMES)
        block.body.addLayout(rows)
        # (flags and masks are applied before it, the background after)
        self.timeBinSpin, self.freqBinSpin = QSpinBox(), QSpinBox()
        self._bin_timer = QTimer(self)
        self._bin_timer.setSingleShot(True)
        self._bin_timer.timeout.connect(self._apply_binning)
        for name, spin, most, what in (
            ("Times", self.timeBinSpin, 10000, "samples in time"), ("Channels", self.freqBinSpin, 4096, "channels"),
        ):
            spin.setRange(1, most)
            spin.setSpecialValueText("each")
            spin.setPrefix("mean of ")
            spin.setAccessibleName(f"Average over so many {what}")
            spin.setToolTip(f"The mean of every so many {what}: less noise, less detail. In saved files too")
            spin.valueChanged.connect(lambda _: self._bin_timer.start(400))
            rows.add(name, spin)
        self.frequencyAxisCombo = QComboBox()
        for mode, name, tip in self.FREQUENCY_AXES:
            self.frequencyAxisCombo.addItem(name, mode)
            self.frequencyAxisCombo.setItemData(self.frequencyAxisCombo.count() - 1, tip, Qt.ToolTipRole)
        self.frequencyAxisCombo.setToolTip(
            "Automatic is logarithmic for the receivers of spacecraft, whose channels crowd at low frequencies, "
            "and linear for all others"
        )
        self.frequencyAxisCombo.activated.connect(
            lambda number: self._set_frequency_axis(self.frequencyAxisCombo.itemData(number))
        )
        rows.add("Frequency axis", self.frequencyAxisCombo)
        self._sum_up_averaging()
        return block

    def _sum_up_averaging(self):
        times, channels = self._bin
        said = [f"{count} {what}" for count, what in ((times, "times"), (channels, "channels")) if count > 1]
        axis = self._frequency_axis_setting()
        self.frequencyAxisCombo.setCurrentIndex(self.frequencyAxisCombo.findData(axis))
        said += {"log": ["logarithmic"], "linear": ["linear"]}.get(axis, [])
        self.averagingBlock.set_aside(" · ".join(said))

    # --------------------------------------------------------------- the foot
    def _foot(self):
        """The pointer, and what there is at its time in other windows."""
        foot = QFrame()
        foot.setObjectName("Pinned")
        column = QVBoxLayout(foot)
        column.setContentsMargins(SPACE_L, SPACE_S, SPACE_L, SPACE_S)
        column.setSpacing(SPACE_XS)
        self.cursorReadout = _Readout()
        column.addWidget(self.cursorReadout)
        line = QHBoxLayout()
        line.setContentsMargins(0, SPACE_XS, 0, 0)
        line.setSpacing(SPACE_S)
        self.atTimeLabel, self.atTimeNote = QLabel("At this time"), QLabel()
        self.atTimeLabel.setObjectName("Strong")
        self.atTimeNote.setObjectName("Caption")
        line.addWidget(self.atTimeLabel)
        line.addStretch()
        line.addWidget(self.atTimeNote)
        column.addLayout(line)
        links = QHBoxLayout()
        links.setSpacing(SPACE_M)
        self.imageAtTimeBtn = link_button("Image", self.onImageAtTime, flush=True)
        self.activityBtn = link_button("Solar activity", self.showActivityAtTime, flush=True)
        self.helioviewerBtn = link_button("Images of the Sun", self.showHelioviewerAtTime, flush=True)
        for button in (self.imageAtTimeBtn, self.activityBtn, self.helioviewerBtn):
            links.addWidget(button)
        links.addStretch()
        column.addLayout(links)
        return foot


class _Readout(QWidget):
    """The time, the frequency and the value under the pointer."""

    ROWS = ("Time", "Frequency", "Value")

    def __init__(self):
        super().__init__()
        rows = Rows()
        rows.setColumnMinimumWidth(0, NAMES)
        rows.setVerticalSpacing(SPACE_XS)
        self.setLayout(rows)
        self.values = {}
        for name in self.ROWS:
            value = QLabel()
            value.setTextInteractionFlags(Qt.TextSelectableByMouse)
            value.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)  # (no value moves the panel's edge)
            self.what = rows.add(name, value)  # (at last: what the value is of)
            # (they are read, not set: as close as lines of text, and the settings over them have the room)
            rows.setRowMinimumHeight(rows.rowCount() - 1, 0)
            for words in (self.what, value):
                words.setContentsMargins(0, 0, 0, 0)
            self.values[name] = value
        self.show_cursor("", "", "")

    def show_cursor(self, *values):
        """A dash for what there is none of: the pointer is not on the spectrum."""
        for name, value in zip(self.ROWS, values):
            self.values[name].setText(value or "—")
