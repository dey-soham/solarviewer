"""
Which images are frames of the video: from when to when, every how many, and
those that are left out.
"""

import os
from collections import Counter
from contextlib import contextmanager, nullcontext

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtGui import QFontMetricsF
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QGridLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QSpinBox,
    QStyle,
    QStyledItemDelegate,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from ...processing.composite_rules import frequency_text
from ...processing.image_meta import offset_text
from ...ui.background import wait_for
from ...ui.busy import busy
from ...ui.styles import CONTROL_HEIGHT, SPACE_S, SPACE_XS, set_tone
from ...ui.widgets import as_typed, quiet_button
from ...utils.words import counted
from ..titles import file_name, has_tenths, of_one_day, time_text
from .helpers import word
from .planner import PlanSpec, is_time

TABLE_ROWS = 8  # of its images to be seen at a time, at most
TICK, TIME, IMAGE, CONTOURS, LAYERS = range(5)  # the table's columns

# What the summary says of one, and of several, that are no frames of a
# difference (see planner.PlanResult.apart)
APART = {
    "only subtracted": ("is only subtracted", "are only subtracted"),
    "none before it": ("has none before it", "have none before them"),
    "the others divided by it": ("is what the others are divided by", "are what the others are divided by"),
    "nothing to compare with": ("has nothing to compare with", "have nothing to compare with"),
}


def gap_text(gap):
    """How long after an image a contour file was seen ("+3.2 s"), or before
    it ("−3.2 s")."""
    return offset_text(gap) or "+0.0 s"


def layers_text(composite, files, gaps):
    """Of the images that a frame has of the ``composite`` (as composite.as_saved
    gives it), their ``files`` and how many seconds after it each was seen: ("5 of 6
    (+0.7 s)": how many there are, and how far off the furthest; each of them)."""

    def away(gap):
        return f" ({gap_text(gap)})" if gap and abs(gap) >= 0.05 else ""

    there, lines = [], []
    for image, path, gap in zip((*composite["layers"], *composite["pictures"]), files, gaps):
        if not image["shown"]:
            continue
        name = f"{frequency_text(image['frequency'])}: " if image.get("frequency") else ""
        if path:
            there.append(gap or 0)
        lines.append(name + (file_name(path) + away(gap) if path else "no image at this time"))
    return f"{len(there):,} of {len(lines):,}{away(max(there, key=abs, default=0))}", "\n".join(lines)


class _NameDelegate(QStyledItemDelegate):
    """The names of a column of the table. One that does not fit is shortened
    where all are alike, so that those of a series are still told apart."""

    def __init__(self, parent):
        super().__init__(parent)
        self._alike = None  # how many letters all share at their start and at their end

    def tell_apart(self, names):
        """``names`` are those of the column."""
        names = list(set(names))
        self._alike = len(names) > 1 and (
            len(os.path.commonprefix(names)), len(os.path.commonprefix([name[::-1] for name in names]))
        )

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        style = option.widget.style()
        margin = style.pixelMetric(QStyle.PM_FocusFrameHMargin, option, option.widget) + 1
        room = style.subElementRect(QStyle.SE_ItemViewItemText, option, option.widget).width() - 2 * margin
        if room > 0 and self._alike:
            # (measured to parts of a pixel, as Qt does: it cuts a name that is a
            # little too wide again, in the middle, where they differ)
            option.text = self._shortened(option.text, QFontMetricsF(option.fontMetrics), room)

    def _shortened(self, name, metrics, room):
        def part(first, last):
            return ("…" if first else "") + name[first:last] + ("…" if last < len(name) else "")

        def fits(first, last):
            return first >= 0 and last <= len(name) and metrics.horizontalAdvance(part(first, last)) <= room

        if fits(0, len(name)):
            return name
        # What tells it apart, and as much as fits of what stands before and after
        first = self._alike[0]
        last = max(first, len(name) - self._alike[1])
        if not fits(first, last):
            cut = "…" if first else ""
            room -= metrics.horizontalAdvance(cut)
            return cut + metrics.elidedText(name[first:last], Qt.ElideMiddle, room)
        while True:
            if fits(first - 1, last):
                first -= 1
            elif not fits(first, last + 1):
                return part(first, last)
            if fits(first, last + 1):
                last += 1


class _FramesTable(QTableWidget):
    """The frames and their ticks: Space changes that of the current row (a
    click in a row makes another cell of it current). ``rowChosen`` is of a
    row clicked beside its tick, or gone to with the keys."""

    rowChosen = pyqtSignal(int)

    def __init__(self, *args):
        super().__init__(*args)
        self.setTabKeyNavigation(False)  # (Tab goes on to the next control, not from cell to cell)
        self.cellClicked.connect(lambda row, column: column != TICK and self.rowChosen.emit(row))

    def keyPressEvent(self, event):
        row = self.currentRow()
        tick = self.item(row, TICK)
        if event.key() == Qt.Key_Space and tick is not None:
            tick.setCheckState(Qt.Unchecked if tick.checkState() == Qt.Checked else Qt.Checked)
            return
        super().keyPressEvent(event)
        if self.currentRow() != row:
            self.rowChosen.emit(self.currentRow())


class TimesFields(QWidget):
    """From when to when, ``edits`` of two times, in a line, or one under the
    other where they are longer than a time of the day; under them ``every``, how
    many of the images between."""

    def __init__(self, every):
        super().__init__()
        self.edits, self._every = (QLineEdit(), QLineEdit()), every
        self._long = None
        self._word = word("to")
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(SPACE_S)
        self._grid.setVerticalSpacing(SPACE_XS)
        self.set_long(False)

    def set_long(self, long):
        """Whether the times have their dates."""
        if long == self._long:
            return
        self._long = long
        first, last = self.edits
        for widget in (first, self._word, last, self._every):
            self._grid.removeWidget(widget)
        if long:
            self._word.hide()
            self._grid.addWidget(first, 0, 0, 1, 3)
            self._grid.addWidget(last, 1, 0, 1, 3)
        else:
            for column, widget in enumerate((first, self._word, last)):
                self._grid.addWidget(widget, 0, column)
            self._grid.setColumnStretch(0, 1)
            self._grid.setColumnStretch(2, 1)
            self._word.show()
        self._grid.addWidget(self._every, 2, 0, 1, 3)


class FramesMixin:
    """Which images are frames of the video. Mixed into VideoCreationDialog."""

    def _make_times_row(self):
        self.frame_every_spinbox = QSpinBox()
        self.frame_every_spinbox.setRange(1, 1000)
        self.frame_every_spinbox.setSpecialValueText("Every image")  # (for 1)
        self.frame_every_spinbox.setPrefix("One of every ")
        self.frame_every_spinbox.setSuffix(" images")
        self.frame_every_spinbox.setKeyboardTracking(False)
        self.frame_every_spinbox.setAccessibleName("Every how many images")
        self.frame_every_spinbox.setToolTip("All images, or fewer: every 2nd, 3rd… of them")
        self.times_fields = TimesFields(self.frame_every_spinbox)
        self.frame_start_edit, self.frame_end_edit = self.times_fields.edits
        for edit, name, end in ((self.frame_start_edit, "From", "first"), (self.frame_end_edit, "To", "last")):
            edit.setAccessibleName(name)
            edit.setToolTip(
                f"The {end} time in the video, in UTC: a date and a time, a date, or a time\n"
                f"alone (of the day of the first image). Empty: that of the {end} image"
            )
        words = self.add_row("Times", self.times_fields)
        words.setBuddy(self.frame_start_edit)
        words.setFixedHeight(CONTROL_HEIGHT)
        self._rows.setAlignment(words, Qt.AlignTop)

    def _make_frames_block(self):
        """The table of the frames, to leave some out."""
        block = self._frames_block = self.add_block("Leave out images", "frames")
        self.frames_summary_label = QLabel()
        self.frames_summary_label.setObjectName("Hint")
        self.frames_summary_label.setWordWrap(True)
        block.body.addWidget(self.frames_summary_label)

        self._excluded_frames = set()
        self._shown_frame_rows = None  # what the table holds
        self._apart = {}  # the rows that are no frames of a difference: what they are
        self._rows_in = []  # those of the video's frames
        table = self.frames_table = _FramesTable(0, 5)
        table.setHorizontalHeaderLabels(["", "Time (UTC)", "Image", "Contours", "Composite"])
        for column, tip in (
            (TIME, "When the image was observed, from its header or its name"),
            (IMAGE, "The image shown in the frame"),
            (
                CONTOURS,
                "The file of each set of contours that is nearest in time to the image,\n"
                "and how long after it (+) or before it (−) that was observed",
            ),
            (
                LAYERS,
                "How many of the composite's images there are at the time of the image, and\n"
                "how long after it (+) or before it (−) the furthest of them was observed",
            ),
        ):
            table.horizontalHeaderItem(column).setToolTip(tip)
        table.verticalHeader().setVisible(False)
        table.verticalHeader().setDefaultSectionSize(CONTROL_HEIGHT)
        table.setShowGrid(False)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setWordWrap(False)
        table.setTextElideMode(Qt.ElideMiddle)
        self._name_delegates = {}
        for column in (IMAGE, CONTOURS):
            self._name_delegates[column] = _NameDelegate(table)
            table.setItemDelegateForColumn(column, self._name_delegates[column])
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        header = table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header.setMinimumSectionSize(24)  # the app style's minimum is wide
        header.setHighlightSections(False)
        header.setSectionResizeMode(TICK, QHeaderView.Fixed)
        table.setColumnWidth(TICK, 36)
        header.setSectionResizeMode(TIME, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(IMAGE, QHeaderView.Stretch)
        header.setSectionResizeMode(CONTOURS, QHeaderView.Stretch)
        header.setSectionResizeMode(LAYERS, QHeaderView.ResizeToContents)
        header.setStretchLastSection(False)
        table.setAccessibleName("Images of the video")
        table.setToolTip(
            "Click an image to see it. Untick it to leave it out of the video (Space): with\n"
            "several rows selected (Shift or Ctrl and a click), a tick is that of all of them."
        )
        table.itemChanged.connect(self._on_frame_ticked)
        table.rowChosen.connect(self._preview_row)
        block.body.addWidget(table)

        self.include_all_btn = quiet_button("Take all again", self._include_all_frames)
        self.include_all_btn.setToolTip("Tick every image again")
        block.body.addWidget(self.include_all_btn, 0, Qt.AlignLeft)
        self._show_no_frames("")

    def _plan_spec(self, options):
        """What is chosen about the frames, for the planner (those unticked in
        the table are in the plan, and left out of its files)."""
        return PlanSpec(
            single=self.image_single_radio.isChecked(),
            single_path=self.single_image_edit.text().strip(),
            folder=self.input_directory_edit.text().strip(),
            pattern=self.input_pattern_edit.text(),
            sort=self.sort_combo.currentData(),
            start=self.frame_start_edit.text().strip(),
            end=self.frame_end_edit.text().strip(),
            every=self.frame_every_spinbox.value(),
            layers=options.get("contour_layers", []),
            excluded=frozenset(self._excluded_frames),
            difference=options.get("difference", "none"),
            remote=self.remote,
            stokes=options["stokes"],
            coordinates=options["coordinates"],
            unit=options["unit"],
            composite=options.get("composite"),
            composite_folder=self.viewer_composite["folder"] if options.get("composite") else None,
            plane=self.viewer_plane,
            **{name: options[name] for name in PlanSpec._fields if name in options and name.startswith("difference_")},
        )

    def _video_files(self, options):
        """(files, problem): the image shown in each frame, with those that
        are unticked left out and ``options["contour_layers"]``
        given each series layer's file per frame; or ([], (title, message)).
        Waits for the plan with the window drawing, so can raise Cancelled."""
        future = self._planner.plan_now(self._plan_spec(options))
        plan = wait_for(self, "Working out the frames…", future, on_cancel=future.cancel)
        self._on_scanned(plan)
        return self._use_plan(plan, options)

    def _use_plan(self, plan, options):
        """``plan`` (see planner.PlanResult) as _video_files returns it."""
        for edit in self.times_fields.edits:
            tone = None if is_time(edit.text()) else "error"
            if edit.property("tone") != tone:
                set_tone(edit, tone)
        if plan.plan is not None:
            self._show_frames(plan.plan, plan.apart)
        else:
            self._show_no_frames(plan.problem[1], plan.span)
        if plan.problem:
            return [], plan.problem
        options.update(plan.updates)
        options["contour_layers"] = [dict(layer) for layer in plan.updates["contour_layers"]]
        return plan.files, None

    # ---------- The table ----------

    def _name_ends(self, times=(), used=()):
        """From and To say, while empty, which images they stand for: at which
        of the ``times`` (None for one that is not known), or of those ``used``,
        also to show how a time is written: without the date where that is one
        for all."""
        known, tenths, one_day = [when for when in used or times if when is not None], has_tenths(times), of_one_day(times)
        ends = [time_text(at(known), tenths) for at in (min, max)] if known else ["first", "last"]
        self.times_fields.set_long(bool(known) and not one_day)
        for edit, text in zip((self.frame_start_edit, self.frame_end_edit), ends):
            edit.setPlaceholderText(text[11:] if one_day else text)

    def _show_no_frames(self, why, span=()):
        """No frames, and ``why``; the images there are, if any, are of the ``span``."""
        self._shown_frame_rows, self._apart = None, {}
        self._rows_in = []
        self.frames_table.setRowCount(0)
        self.frames_table.hide()
        self.frames_table.setColumnHidden(CONTOURS, True)
        self.frames_table.setColumnHidden(LAYERS, True)
        self._name_ends(span)
        self.frames_summary_label.setText(why)
        self._frames_block.set_aside("")
        self._offer_include_all()

    def _show_frames(self, plan, apart):
        """List the frames of ``plan``; ``apart`` are those that are none of a
        difference (see planner.PlanResult)."""
        rows = list(zip(plan["driver_files"], plan["image_files"], plan["times"]))
        shown = rows, repr((plan["gaps"], plan.get("composite_files"), plan.get("composite_gaps")))
        if self._shown_frame_rows != shown:
            with busy(f"Listing {len(rows):,} images…", self) if len(rows) > 1000 else nullcontext():
                self._fill_frames_table(plan, rows)
            self._shown_frame_rows = shown
        self._show_which_are_in(apart)

    @contextmanager
    def _setting_items(self):
        """While many of the table's items are set: its view hears of them
        once, at the end. Of each, it measures the times' column anew, which
        makes a window with thousands of frames stand still."""
        table, model = self.frames_table, self.frames_table.model()
        table.blockSignals(True)
        model.blockSignals(True)
        try:
            yield
        finally:
            model.blockSignals(False)
            if table.rowCount():
                last = model.index(table.rowCount() - 1, table.columnCount() - 1)
                model.dataChanged.emit(model.index(0, 0), last)
            table.blockSignals(False)

    def _fill_frames_table(self, plan, rows):
        series = [
            layer for layer in plan["layers"] if layer.get("enabled", True) and "frame_files" in layer
        ]
        composite = self.viewer_composite["composite"] if "composite_files" in plan else None
        tenths, one_day = has_tenths(plan["times"]), of_one_day(plan["times"])
        table = self.frames_table
        table.setRowCount(len(rows))
        edges = table.horizontalHeader().sizeHint().height() + 2 * table.frameWidth()
        table.setFixedHeight(edges + min(TABLE_ROWS, len(rows)) * CONTROL_HEIGHT)
        table.show()
        with self._setting_items():
            for row, (driver, image, when) in enumerate(rows):
                tick = QTableWidgetItem()
                tick.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                tick.setCheckState(Qt.Checked)
                tick.setData(Qt.UserRole, driver)
                table.setItem(row, TICK, tick)
                time = time_text(when, tenths) if when else "not known"
                table.setItem(row, TIME, QTableWidgetItem(time[11:] if when and one_day else time))
                name = QTableWidgetItem(file_name(image))
                name.setToolTip(as_typed(image))
                table.setItem(row, IMAGE, name)
                pairs = []
                for layer in series:
                    gap = plan["gaps"].get(layer.get("id"), [None] * len(rows))[row]
                    pairs.append(
                        file_name(layer["frame_files"][row]) + (f" ({gap_text(gap)})" if gap else "")
                    )
                contours = QTableWidgetItem(", ".join(pairs))
                contours.setToolTip("\n".join(pairs))
                table.setItem(row, CONTOURS, contours)
                if composite:
                    text, each = layers_text(composite, plan["composite_files"][row], plan["composite_gaps"][row])
                    layers = QTableWidgetItem(text)
                    layers.setToolTip(each)
                    table.setItem(row, LAYERS, layers)
        table.setColumnHidden(CONTOURS, not series)  # contours with their own files only
        table.setColumnHidden(LAYERS, not composite)
        self._apart = {}

    def _preview_row(self, row):
        """Show the frame of the table's ``row`` in the preview, if it is one."""
        if row in self._rows_in:
            self.preview_panel.slider.setValue(self._rows_in.index(row))

    def _show_which_are_in(self, apart):
        """Tick the frames that are in the video, say what those ``apart`` are,
        and count them."""
        table = self.frames_table
        ticks = [table.item(row, TICK) for row in range(table.rowCount())]
        used = []
        with self._setting_items():
            for row, tick in enumerate(ticks):
                out = tick.data(Qt.UserRole) in self._excluded_frames
                state = Qt.Unchecked if out else Qt.Checked
                if tick.checkState() != state:
                    tick.setCheckState(state)
                if not out:
                    used.append(row)
            for row in self._apart.keys() | apart.keys():
                if self._apart.get(row) != apart.get(row):
                    name = file_name(self._shown_frame_rows[0][row][1])
                    table.item(row, IMAGE).setText(f"{name} ({apart[row]})" if row in apart else name)
            self._apart = apart
            for column, delegate in self._name_delegates.items():
                delegate.tell_apart(table.item(row, column).text() for row in range(table.rowCount()))
        self._rows_in = [row for row in used if row not in apart]
        times = [when for _driver, _image, when in self._shown_frame_rows[0]]
        self._name_ends(times, [times[row] for row in used])
        out = len(ticks) - len(used)
        text = f"{len(self._rows_in):,} of {counted(len(ticks), 'image')} in the video"
        what = Counter(apart[row] for row in used if row in apart)
        if what:
            text += f" ({', '.join(counted(count, *APART[words]) for words, count in what.items())})"
        self.frames_summary_label.setText(f"{text}.\nUntick an image to leave it out")
        self._frames_block.set_aside(f"{out:,} left out" if out else "none")
        self._offer_include_all()

    def _offer_include_all(self):
        self.include_all_btn.setVisible(bool(self._excluded_frames))

    def _on_frame_ticked(self, item):
        """A frame ticked or unticked, and with it the others selected."""
        if item.column() != TICK:
            return
        table = self.frames_table
        rows = {index.row() for index in table.selectionModel().selectedRows()}
        for row in rows if item.row() in rows else {item.row()}:
            path = table.item(row, TICK).data(Qt.UserRole)
            if item.checkState() == Qt.Checked:
                self._excluded_frames.discard(path)
            else:
                self._excluded_frames.add(path)
        self._show_which_are_in(self._apart)
        self.schedule_preview()

    def _include_all_frames(self):
        self._excluded_frames.clear()
        self.schedule_preview()
