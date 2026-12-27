"""
The Time series window: what the images of the folder measure, beside the
viewer, whose active pane it follows.
"""

import re
from datetime import datetime

import numpy as np
from PyQt5 import sip
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QKeySequence
from PyQt5.QtWidgets import (
    QApplication,
    QButtonGroup,
    QComboBox,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QWidget,
)

from ..core.exports import figure_kinds
from ..pipeline.spectra_common import file_stem, utc, write_replacing
from ..core.places import menu_path
from ..ui.background import Cancelled, run_in_thread
from ..ui.busy import busy
from ..ui.errors import show_error, show_warning
from ..ui.geometry import fit_to_screen
from ..ui.styles import (
    SPACE_L,
    SPACE_M,
    SPACE_S,
    SPACE_XS,
    set_hand_cursor,
    set_mono,
    set_tone,
    theme_manager,
    themed,
)
from ..ui.tab_order import ReadingOrder
from ..ui.widgets import ElidedLabel, button_bar, dialog_layout, link_button, segmented
from .dynamic_spectrum import DynamicSpectrumPage
from .light_curves import LightCurvesPage
from .measuring import images
from .model import MJD_1970, Model
from .output import as_text, write_figure
from .source_position import SourcePositionPage
from .spectrum import SpectrumPage
from .time_distance import TimeDistancePage

# (a page is a module of its own, and a word here)
PAGES = (LightCurvesPage, SpectrumPage, DynamicSpectrumPage, TimeDistancePage, SourcePositionPage)
BESIDE = "beside"  # among the frequencies: those of the folders beside, too
_TIME = re.compile(r"(?:(\d{4}-\d\d-\d\d)[T ]+)?(\d{1,2}):(\d\d)(?::(\d\d)(\.\d+)?)?")


class RangeEdit(QLineEdit):
    """One end of the time range chosen; what is typed counts on Enter, and
    on leaving the field."""

    def __init__(self, last, chosen):
        super().__init__()
        self._last, self._shown = last, ""
        self._chosen = chosen  # called with the end typed, None if it is no time
        self.day = None  # of what is shown
        set_mono(self)
        self.setAlignment(Qt.AlignCenter)
        self.setAccessibleName("To" if last else "From")
        self.editingFinished.connect(self._typed)

    def show_end(self, text, day):
        self._shown, self.day = text, day
        self.setText(text)
        set_tone(self, None)
        self.setFixedWidth(self.fontMetrics().horizontalAdvance("0" * len(text)) + 2 * SPACE_S + SPACE_XS)

    def _typed(self):
        if self.text() != self._shown:
            self._chosen(self._read(self.text().strip()))

    def _read(self, text):
        """The end ``text`` says, as the plots have it, or None. The image
        that is said to be of that time is in the range, whatever was rounded."""
        if self.day is None:
            return float(text) if text.isdigit() else None
        found = _TIME.fullmatch(text)
        if found is None:
            return None
        day, hours, minutes, seconds, part = found.groups()
        try:
            day = datetime.strptime(day, "%Y-%m-%d") if day else self.day
        except ValueError:
            return None
        when = (day - datetime(1970, 1, 1)).total_seconds() + 3600 * int(hours) + 60 * int(minutes)
        when += int(seconds or 0) + float(part or 0)
        digits = max(len(end.partition(".")[2]) for end in (text, self._shown))
        # (rounded to these, but without any the second as a clock shows it: spectra_common.clock)
        rounded = (-0.501, 0.501) if digits else (-0.0004, 0.9994)
        return when + MJD_1970 + rounded[self._last] * 10.0**-digits


class TimeSeriesWindow(ReadingOrder, QDialog):
    """The one window of the main window ``viewer``."""

    def __init__(self, viewer):
        super().__init__(viewer, Qt.Window)
        self._viewer = viewer
        self.setMinimumSize(820, 520)
        self.model = model = Model(viewer, self)
        layout = dialog_layout(self)
        self.pages = [page(model) for page in PAGES]
        layout.addLayout(self._build_head())
        self.stack = QStackedWidget()
        for page in self.pages:
            self.stack.addWidget(page)
            page.turned_to.connect(lambda name: self.show_page([page.name for page in PAGES].index(name)))
            page.changed.connect(self._page_changed)
        layout.addWidget(self.stack, 1)
        layout.addLayout(self._build_foot())
        set_hand_cursor(self)
        model.renewed.connect(self._renew)
        model.grown.connect(self._grow)
        model.moved.connect(self._move)
        fit_to_screen(self, 1180, 700)
        self._told = ""  # what was just done, till something else is shown
        themed(self, lambda _palette: self._renew())

    # --------------------------------------------------------- how it is made
    def _build_head(self):
        """The pages, and a line that says what is measured, its time range
        and its frequency to be chosen there."""
        group = QButtonGroup(self)
        self.page_buttons = []
        for number, page in enumerate(self.pages):
            button = QPushButton(page.name)
            button.setCheckable(True)
            button.setAutoDefault(False)
            button.setToolTip(page.tip)
            group.addButton(button, number)
            self.page_buttons.append(button)
        self.page_buttons[0].setChecked(True)
        group.idClicked.connect(self.show_page)
        self._switch = segmented(self.page_buttons)

        self.badge = QLabel()  # of the pane followed, where there are several
        self.badge.setObjectName("PaneBadge")
        self.count_label, self.unit_label, self.name_label = QLabel(), QLabel(), QLabel()
        self.from_edit = RangeEdit(False, lambda end: self._end_typed(self.from_edit, end))
        self.to_edit = RangeEdit(True, lambda end: self._end_typed(self.to_edit, end))
        self.frequency_box = QComboBox()
        self.frequency_box.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.frequency_box.setAccessibleName("Frequency")
        self.frequency_box.setToolTip("Which images are measured and shown: those of one frequency, or all")
        self.frequency_box.activated.connect(lambda _index: self._frequency_chosen())
        self.whole_button = link_button("Whole range", lambda: self.model.choose_part(None))
        self.whole_button.setAutoDefault(False)
        self.whole_button.setToolTip("Measure and show the images of all times again (a double-click on the plot does it, too)")
        policy = self.whole_button.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self.whole_button.setSizePolicy(policy)
        self._line = QWidget()
        line = QHBoxLayout(self._line)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(SPACE_XS)
        for widget in (
            self.badge, self.count_label, self.from_edit, QLabel("–"), self.to_edit, self.unit_label,
            self.frequency_box, self.name_label, self.whole_button,
        ):
            line.addWidget(widget)
        line.insertSpacing(line.indexOf(self.whole_button), SPACE_S)
        head = self._head = QGridLayout()
        head.setHorizontalSpacing(SPACE_L)
        head.setVerticalSpacing(SPACE_M)
        head.addWidget(self._switch, 0, 0)
        head.addWidget(self._line, 0, 1, Qt.AlignLeft)
        head.setColumnStretch(1, 1)
        return head

    def _place_line(self):
        """The line is beside the pages' buttons where there is room for it,
        else under them."""
        margins = self.layout().contentsMargins()
        room = self.width() - margins.left() - margins.right()
        place = (0, 1) if self._switch.sizeHint().width() + SPACE_L + self._line.sizeHint().width() <= room else (1, 0)
        at = self._head.getItemPosition(self._head.indexOf(self._line))
        if at[:2] != place:
            self._head.removeWidget(self._line)
            self._head.addWidget(self._line, *place, 1, 2 - place[1], Qt.AlignLeft)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place_line()

    def _build_foot(self):
        """How far the measuring is, and what can be taken along."""
        foot = QHBoxLayout()
        foot.setSpacing(SPACE_S)
        self.progress = QProgressBar()
        self.progress.setObjectName("ThinProgress")
        self.progress.setTextVisible(False)
        self.progress.setFixedWidth(120)
        foot.addWidget(self.progress)
        self.said = ElidedLabel("", "Meta", mode=Qt.ElideRight)
        foot.addWidget(self.said, 1)
        self.stop_button = link_button("Stop", self._stop_or_go)
        self.stop_button.setAutoDefault(False)
        foot.addWidget(self.stop_button)
        box, buttons = button_bar(
            secondary=("Close", self.close),
            extras=[("Copy", self.copy), ("Export figure…", self.export_figure), ("Save data…", self.save_data)],
        )
        # Each with the name of what a page says of it
        self.taking = {buttons["Copy"]: "copies", buttons["Export figure…"]: "exports", buttons["Save data…"]: "saves"}
        foot.addWidget(box)
        return foot

    @property
    def page(self):
        return self.stack.currentWidget()

    def show_page(self, number):
        if self.pages[number] is not self.page:
            self.page.leave()
        self.stack.setCurrentIndex(number)
        self.page_buttons[number].setChecked(True)
        self._renew()

    # ------------------------------------------------------- what it says
    def _renew(self):
        """There may be something else to show."""
        self._told = ""
        self._show_line()
        self.page.renew()
        self.model.mark_regions()
        self._say_progress()

    def _grow(self):
        self.page.grow()
        self.model.mark_regions()
        self._say_progress()

    def _page_changed(self):
        self._told = ""
        self._say_progress()

    def _move(self):
        self.page.move()
        self.model.mark_regions()

    def _show_line(self):
        """The line that says what is measured."""
        model = self.model
        title = model.title if model.series is not None else ""
        self.setWindowTitle(f"{title} — Time series" if title else "Time series")
        self._line.setVisible(model.series is not None)
        if model.series is None:
            return
        self.whole_button.setVisible(model.part is not None)
        letter = model.pane.page.letter(model.pane) if len(model.pane.page.panes) > 1 else ""
        self.badge.setText(letter)
        self.badge.setVisible(bool(letter))
        self.badge.setToolTip(f"The images of pane {letter}: click another to have its images here")
        if self.badge.property("letter") != letter:
            self.badge.setProperty("letter", letter)
            self.badge.style().unpolish(self.badge)
            self.badge.style().polish(self.badge)
        page, tracks, count = self.page, model.tracks, images(model.count)
        low, high = model.part or model.whole
        if model.timed:
            days = [f"{utc(end):%Y-%m-%d}" for end in model.whole]
            one_day = days[0] == days[1]
            self.count_label.setText(f"{count} · {days[0]}" if one_day else f"{count} ·")
            for edit, end in ((self.from_edit, low), (self.to_edit, high)):
                day = utc(end).replace(hour=0, minute=0, second=0, microsecond=0)
                edit.show_end(page.time_text(end, dated=not one_day), day)
                edit.setToolTip(
                    f"Where the time range {'ends' if edit is self.to_edit else 'begins'}: type a time, or drag over the plot"
                )
            self.unit_label.setText("UTC ·")
        else:
            self.count_label.setText(f"{count} · from number")
            for edit, end in ((self.from_edit, np.ceil(low)), (self.to_edit, np.floor(high))):
                edit.show_end(f"{end:.0f}", None)
                edit.setToolTip("The images have no times: their numbers in the folder, or drag over the plot")
            self.unit_label.setText("·")
        names = [(track.name, track.frequency) for track in tracks]
        if len(tracks) > 1:
            known = [name for name in names if name[1] is not None]
            every = f"All {len(known)} frequencies" if len(known) == len(names) else "All images"
            names = [(every, None), *known]
        if model.beside is not None and not model.with_beside:
            names.append((f"All {len(model.beside.folders)}, in the folders beside", BESIDE))
        box = self.frequency_box
        box.setVisible(len(names) > 1)
        # (the box says which frequency it is)
        self.name_label.setText(f"· {model.facts[1]}" if len(names) > 1 else " · ".join(filter(None, model.facts)))
        if [(box.itemText(at), box.itemData(at)) for at in range(box.count())] != names:
            box.clear()
            for name, frequency in names:
                box.addItem(name, frequency)
        chosen = model.frequency if len(tracks) > 1 else tracks[0].frequency
        box.setCurrentIndex([frequency for _name, frequency in names].index(chosen))
        self._place_line()

    def _frequency_chosen(self):
        frequency = self.frequency_box.currentData()
        if frequency == BESIDE:
            self.model.take_beside()
        elif len(self.model.tracks) > 1:
            self.model.choose_frequency(frequency)

    def _end_typed(self, edit, end):
        """One end of the time range was typed (None: it is no time)."""
        low, high = self.model.part or self.model.whole
        if end is not None:
            low, high = (low, end) if edit is self.to_edit else (end, high)
        if end is None or low > high or not self.model.choose_part((low, high)):
            set_tone(edit, "error")
            return
        self._show_line()  # (a time outside becomes the first or the last)

    def _say_progress(self):
        """How far the measuring is, while it goes on; then what is missing."""
        model, measurer = self.model, self.model.measurer
        done, total = measurer.progress()
        going = measurer.reading or measurer.measuring
        self.progress.setVisible(going)
        self.progress.setRange(0, max(1, total))
        self.progress.setValue(done)
        text, tip = self._told, ""
        if measurer.reading:
            text = f"Reading the headers of {total:,} images"
        elif measurer.measuring:
            text = f"Measuring {done:,} of {total:,}"
        elif model.stopped:
            text = f"Stopped: {done:,} of {total:,} measured" if model.series is not None else "Stopped"
        elif measurer.failed:
            text = f"The images could not be measured: the log ({menu_path('messages')}) says why"
        elif model.placing:
            names = " and ".join(model.placing)
            text = f"Finding where {names} {'is' if len(model.placing) == 1 else 'are'} in the images"
        elif not text:
            text, tip = model.unmeasured(self.page.found_as())
            text = " · ".join(filter(None, (text, self.page.left_out())))
            if not text and model.subject.differs:
                text = "The images themselves are measured, not the differences shown"
        self.said.setFullText(text)
        self.said.setToolTip(tip)
        self.stop_button.setVisible(going or model.stopped)
        self.stop_button.setText("Go on" if model.stopped else "Stop")
        there = self.page.has_numbers()
        for button, says in self.taking.items():
            button.setEnabled(there)
            button.setToolTip(getattr(self.page, says) if there else "There are no numbers yet")

    def _stop_or_go(self):
        if self.model.stopped:
            self.model.go_on()
        else:
            self.model.stop()

    def _tell(self, text, tip=""):
        """Say in the foot what was just done."""
        self._told = text
        self._say_progress()
        self.said.setToolTip(tip)

    # ------------------------------------------------- what is taken along
    def copy(self):
        """The numbers shown, on the clipboard."""
        if self.page.has_numbers():
            sheet = self.page.sheet()
            QApplication.clipboard().setText(as_text(sheet))
            self._tell(f"Copied {len(sheet.columns[0].values):,} rows")

    def save_data(self):
        """The numbers as a file."""
        path, kind = self._ask("Save data", ".csv", *self.page.data_kinds)
        if path is None:
            return
        why = self.page.why_not_written_as(kind)
        if why:
            show_warning(self, "Not saved", why)
            return
        write = self.page.written_as(kind)
        self._save(path, lambda: run_in_thread(
            self, f"Saving {file_stem(path)}…", write_replacing, path, write, lambda: False,
        ))

    def export_figure(self):
        """The plot as a figure."""
        path, _kind = self._ask("Export figure", ".png", *figure_kinds("PNG"))
        if path is None:
            return
        drawing, title = self.page.drawing(), f"{self.page.name}: {self.page.sentence()}"

        def save():
            # (as the viewer's own figure: Matplotlib is not for two threads)
            with busy(f"Saving {file_stem(path)}…", self):
                write_replacing(path, lambda partial: write_figure(partial, drawing, title), lambda: False)

        self._save(path, save)

    def _ask(self, title, extension, *kinds):
        """(where to save what is shown, as which of ``kinds``), or (None, None)."""
        name = self.page.stem() + extension
        return self._viewer.ask_where_and_how(self.model.pane, title, name, *kinds, parent=self)

    def _save(self, path, save):
        said = f"Saved {path.rpartition('/')[2]}", path
        try:
            save()
        except Cancelled:
            said = "Saving cancelled", ""
        except Exception as e:
            asks = self._viewer if sip.isdeleted(self) else self
            show_error(asks, "Could not save the file", f"Nothing was written to {path}.", e)
            return
        if not sip.isdeleted(self):  # (closed while it was saved)
            self._tell(*said)

    # ------------------------------------------------------- the keys
    def keyPressEvent(self, event):
        """The keys of the timeline: along time, along frequency, and play;
        and those that undo a change to the regions or to the line, which are
        drawn on the image, but this window comes to the front after."""
        model, key = self.model, event.key()
        undoes = {Qt.ControlModifier: "undo_annotation", Qt.ControlModifier | Qt.ShiftModifier: "redo_annotation"}
        does = {
            Qt.Key_Left: lambda: model.step(-1),
            Qt.Key_Right: lambda: model.step(1),
            Qt.Key_Up: lambda: model.step_frequency(1),
            Qt.Key_Down: lambda: model.step_frequency(-1),
            Qt.Key_Home: lambda: model.go_to_end(False),
            Qt.Key_End: lambda: model.go_to_end(True),
            Qt.Key_Space: model.play,
        }.get(key)
        if event.matches(QKeySequence.Copy):
            self.copy()
        elif key == Qt.Key_Z and event.modifiers() in undoes:
            if model.pane is not None:
                getattr(model.pane, undoes[event.modifiers()])()
        elif self.page.take_key(key):
            self.page.changed.emit()
        elif does is None or event.modifiers() & ~Qt.KeypadModifier:
            super().keyPressEvent(event)
        else:
            does()

    def done(self, result):
        """It closes, by its button or by Esc."""
        self.page.leave()
        self.model.close()
        theme_manager.forget_with(self)
        super().done(result)

    def closeEvent(self, event):
        if self.isHidden():  # (as while something is drawn on the image: Qt says nothing to done() then)
            self.done(QDialog.Rejected)
        super().closeEvent(event)
