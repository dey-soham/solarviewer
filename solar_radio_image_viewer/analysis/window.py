"""
The Time series window: what the images of the folder measure, beside the
viewer, whose active pane it follows.
"""

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QStackedWidget,
)

from ..ui.geometry import fit_to_screen
from ..ui.styles import SPACE_M, SPACE_S, set_hand_cursor, themed
from ..ui.widgets import ElidedLabel, button_bar, dialog_layout, link_button, segmented
from .light_curves import LightCurvesPage
from .model import Model

PAGES = (LightCurvesPage,)  # (a page is a module of its own, and a line here)


class TimeSeriesWindow(QDialog):
    """The one window of the main window ``viewer``."""

    def __init__(self, viewer):
        super().__init__(viewer, Qt.Window)
        self.setWindowTitle("Time series")
        self.setMinimumSize(880, 520)
        self.model = model = Model(viewer, self)
        layout = dialog_layout(self)

        head = QHBoxLayout()
        head.setSpacing(SPACE_M)
        self.pages = [page(model) for page in PAGES]
        group = QButtonGroup(self)
        buttons = []
        for number, page in enumerate(self.pages):
            button = QPushButton(page.name)
            button.setCheckable(True)
            button.setAutoDefault(False)
            button.setToolTip(page.tip)
            group.addButton(button, number)
            buttons.append(button)
        buttons[0].setChecked(True)
        group.idClicked.connect(self.show_page)
        head.addWidget(segmented(buttons))
        self.sentence = ElidedLabel("", mode=Qt.ElideRight)
        head.addWidget(self.sentence, 1)
        self.frequency_box = QComboBox()
        self.frequency_box.setAccessibleName("Frequency")
        self.frequency_box.setToolTip("The images of which frequency are measured and shown")
        self.frequency_box.activated.connect(
            lambda _index: model.choose_frequency(self.frequency_box.currentData())
        )
        head.addWidget(self.frequency_box)
        layout.addLayout(head)

        self.stack = QStackedWidget()
        for page in self.pages:
            self.stack.addWidget(page)
        layout.addWidget(self.stack, 1)

        foot = QHBoxLayout()
        foot.setSpacing(SPACE_S)
        self.progress = QProgressBar()
        self.progress.setObjectName("ThinProgress")
        self.progress.setTextVisible(False)
        self.progress.setFixedWidth(120)
        foot.addWidget(self.progress)
        self.said = QLabel()
        self.said.setObjectName("Meta")
        foot.addWidget(self.said)
        self.stop_button = link_button("Stop", self._stop_or_go)
        self.stop_button.setAutoDefault(False)
        foot.addWidget(self.stop_button)
        foot.addStretch()
        box, _buttons = button_bar(secondary=("Close", self.close))
        foot.addWidget(box)
        layout.addLayout(foot)

        set_hand_cursor(self)
        model.renewed.connect(self._renew)
        model.grown.connect(self._grow)
        model.moved.connect(self._move)
        fit_to_screen(self, 1100, 640)
        themed(self, lambda _palette: self._renew())

    @property
    def page(self):
        return self.stack.currentWidget()

    def show_page(self, number):
        self.stack.setCurrentIndex(number)
        self.page.renew()

    # ------------------------------------------------------- what it says
    def _renew(self):
        model = self.model
        tracks = model.tracks
        self.frequency_box.setVisible(len(tracks) > 1)
        names = [(f"All {len(tracks)} frequencies", None), *((track.name, track.frequency) for track in tracks)]
        if [(self.frequency_box.itemText(at), self.frequency_box.itemData(at)) for at in range(self.frequency_box.count())] != names:
            self.frequency_box.clear()
            for name, frequency in names:
                self.frequency_box.addItem(name, frequency)
        self.frequency_box.setCurrentIndex([frequency for _name, frequency in names].index(model.frequency))
        self.sentence.setFullText(self._sentence())
        self.page.renew()
        self.model.mark_regions()
        self._say_progress()

    def _move(self):
        self.page.move()
        self.model.mark_regions()

    def _sentence(self):
        """"59 images · 2023-03-10 13:25:00–13:29:58 UT · 110.74 MHz · Stokes I"."""
        model = self.model
        if model.series is None:
            return ""
        count = sum(len(model.places_in(track)) for track in model.chosen)
        said = [f"{count:,} image{'' if count == 1 else 's'}"]
        if model.timed:
            page = self.pages[0]
            low, high = model.part or model.whole
            first, last = page.time_text(low, dated=True), page.time_text(high, dated=True)
            said.append(f"{first}–{last[11:] if last[:10] == first[:10] else last} UT")
        if len(model.tracks) == 1:
            said.append(model.tracks[0].name)
        said.append(f"Stokes {model.subject.settings.stokes}")
        return " · ".join(said)

    def _grow(self):
        self.page.grow()
        self.model.mark_regions()
        self._say_progress()

    def _say_progress(self):
        """How far the measuring is, while it goes on."""
        model, measurer = self.model, self.model.measurer
        done, total = measurer.progress()
        busy = measurer.reading or measurer.measuring
        self.progress.setVisible(busy)
        self.progress.setRange(0, max(1, total))
        self.progress.setValue(done)
        text = ""
        if measurer.reading:
            text = f"Reading the headers of {total:,} images"
        elif busy:
            text = f"Measuring {done:,} of {total:,}"
        elif model.stopped:
            text = f"Stopped: {done:,} of {total:,} measured" if model.series is not None else "Stopped"
        elif measurer.failed:
            text = "The images could not be measured: Help > Log says why"
        self.said.setText(text)
        self.stop_button.setVisible(busy or model.stopped)
        self.stop_button.setText("Go on" if model.stopped else "Stop")

    def _stop_or_go(self):
        if self.model.stopped:
            self.model.go_on()
        else:
            self.model.stop()

    # ------------------------------------------------------- the keys
    def keyPressEvent(self, event):
        """The keys of the timeline: along time, along frequency, and play."""
        model, key = self.model, event.key()
        does = {
            Qt.Key_Left: lambda: model.step(-1),
            Qt.Key_Right: lambda: model.step(1),
            Qt.Key_Up: lambda: model.step_frequency(1),
            Qt.Key_Down: lambda: model.step_frequency(-1),
            Qt.Key_Space: model.play,
        }.get(key)
        if does is None or event.modifiers() & ~Qt.KeypadModifier:
            super().keyPressEvent(event)
        else:
            does()

    def closeEvent(self, event):
        self.model.close()
        super().closeEvent(event)
