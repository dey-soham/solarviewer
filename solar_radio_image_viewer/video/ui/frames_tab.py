"""
Frames tab: which frames make the video.
"""

import os
from collections import Counter
from contextlib import contextmanager, nullcontext

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtGui import QFontMetricsF
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QStyle,
    QStyledItemDelegate,
    QTableWidget,
    QTableWidgetItem,
)

from ...processing.composite_rules import frequency_text
from ...ui.background import wait_for
from ...ui.busy import busy
from ...ui.widgets import as_typed
from ..titles import file_name, has_tenths, time_text
from .helpers import _format_duration, enable_with_reason, form_group, hint, tab_page
from .planner import PlanSpec

TICK, TIME, IMAGE, CONTOURS, LAYERS = range(5)  # the table's columns

# What the summary says of one, and of several, that are no frames of a
# difference (see planner.PlanResult.apart)
APART = {
    "only subtracted": ("is only subtracted", "are only subtracted"),
    "none before it": ("has none before it", "have none before them"),
    "the base": ("is the base", "are the bases"),
    "without a base": ("is without a base", "are without a base"),
}


def gap_text(gap):
    """How long after an image a contour file was seen ("+3.2 s"), or before
    it ("−3.2 s")."""
    return ("−" if gap < 0 else "+") + _format_duration(abs(gap))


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


class FramesTabMixin:
    """Frames tab: which frames make the video. Mixed into VideoCreationDialog."""

    def _create_frames_tab(self):
        """Frames tab: which frames make the video. Returns its scroll area."""
        scroll, layout = tab_page()

        _, form = form_group("Which frames", layout)
        self.frame_start_edit, self.frame_end_edit = QLineEdit(), QLineEdit()
        for edit, name, end in (
            (self.frame_start_edit, "From", "first"), (self.frame_end_edit, "To", "last")
        ):
            edit.setToolTip(
                f"The {end} time in the video, in UTC: a date and a time, a date, or a time\n"
                "alone (of the day of the first image)"
            )
            form.addRow(hint(name), edit)
        self.frame_every_spinbox = QSpinBox()
        self.frame_every_spinbox.setRange(1, 1000)
        self.frame_every_spinbox.setSpecialValueText("every frame")  # (for 1)
        self.frame_every_spinbox.setPrefix("one of every ")
        self.frame_every_spinbox.setSuffix(" frames")
        self.frame_every_spinbox.setKeyboardTracking(False)
        self.frame_every_spinbox.setToolTip("All images, or fewer: every 2nd, 3rd… of them")
        form.addRow(hint("Use"), self.frame_every_spinbox)

        self.frames_summary_label = QLabel()
        self.frames_summary_label.setObjectName("SecondaryText")
        self.frames_summary_label.setWordWrap(True)
        layout.addWidget(self.frames_summary_label)

        self._excluded_frames = set()
        self._shown_frame_rows = None  # what the table holds
        self._apart = {}  # the rows that are no frames of a difference: what they are
        self._rows_in = []  # those of the video's frames
        self.frames_table = _FramesTable(0, 5)
        self.frames_table.setHorizontalHeaderLabels(["", "Time (UTC)", "Image", "Contours", "Layers"])
        for column, tip in (
            (TIME, "When the image was observed, from its header or its name"),
            (IMAGE, "The image shown in the frame"),
            (
                CONTOURS,
                "The file of each contour series that is nearest in time to the image,\n"
                "and how long after it (+) or before it (−) that was observed",
            ),
            (
                LAYERS,
                "How many of the composite's images there are at the time of the image, and\n"
                "how long after it (+) or before it (−) the furthest of them was observed",
            ),
        ):
            self.frames_table.horizontalHeaderItem(column).setToolTip(tip)
        self.frames_table.verticalHeader().setVisible(False)
        self.frames_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.frames_table.setWordWrap(False)
        self.frames_table.setTextElideMode(Qt.ElideMiddle)
        self._name_delegates = {}
        for column in (IMAGE, CONTOURS):
            self._name_delegates[column] = _NameDelegate(self.frames_table)
            self.frames_table.setItemDelegateForColumn(column, self._name_delegates[column])
        self.frames_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        header = self.frames_table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header.setMinimumSectionSize(24)  # the app style's minimum is wide
        header.setHighlightSections(False)
        header.setSectionResizeMode(TICK, QHeaderView.Fixed)
        self.frames_table.setColumnWidth(TICK, 40)
        header.setSectionResizeMode(TIME, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(IMAGE, QHeaderView.Stretch)
        header.setSectionResizeMode(CONTOURS, QHeaderView.Stretch)
        header.setSectionResizeMode(LAYERS, QHeaderView.ResizeToContents)
        header.setStretchLastSection(False)
        self.frames_table.setToolTip(
            "Click a frame to preview it. Untick it to leave it out of the video: with\n"
            "several rows selected (Shift or Ctrl and a click), a tick is that of all of them."
        )
        self.frames_table.itemChanged.connect(self._on_frame_ticked)
        self.frames_table.rowChosen.connect(self._preview_row)
        self.frames_table.setMinimumHeight(220)
        layout.addWidget(self.frames_table, 1)

        self.include_all_btn = QPushButton("Include all frames")
        self.include_all_btn.clicked.connect(self._include_all_frames)
        layout.addWidget(self.include_all_btn, 0, Qt.AlignLeft)
        self._show_no_frames("No frames yet: choose the images on the Input tab")
        return scroll

    def _plan_spec(self, options):
        """What the Input and Frames tabs say about the frames, for the
        planner (frames unticked in the Frames tab are in the plan, and left
        out of its files)."""
        return PlanSpec(
            single=self.image_single_radio.isChecked(),
            single_path=self.single_image_edit.text().strip(),
            folder=self.input_directory_edit.text().strip(),
            pattern=self.input_pattern_edit.text(),
            sort=self.sort_combo.currentText().lower(),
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
        """(files, problem): the image shown in each frame, with the frames
        unticked in the Frames tab left out and ``options["contour_layers"]``
        given each series layer's file per frame; or ([], (title, message)).
        Waits for the plan with the window drawing, so can raise Cancelled."""
        future = self._planner.plan_now(self._plan_spec(options))
        plan = wait_for(self, "Working out the frames…", future, on_cancel=future.cancel)
        return self._use_plan(plan, options)

    def _use_plan(self, plan, options):
        """``plan`` (see planner.PlanResult) as _video_files returns it."""
        if plan.plan is not None:
            self._show_frames(plan.plan, plan.apart)
        else:
            self._show_no_frames(plan.problem[1])
        if plan.problem:
            return [], plan.problem
        options.update(plan.updates)
        options["contour_layers"] = [dict(layer) for layer in plan.updates["contour_layers"]]
        chosen_in = self._region_image
        options["region_frame"] = plan.files.index(chosen_in) if chosen_in in plan.files else 0
        return plan.files, None

    # ---------- The table ----------

    def _name_ends(self, times=()):
        """From and To say, while empty, which images they stand for: at which
        of the ``times`` (None for one that is not known), also to show how a
        time is written."""
        known, tenths = [when for when in times if when is not None], has_tenths(times)
        for edit, end, at in ((self.frame_start_edit, "first", min), (self.frame_end_edit, "last", max)):
            example = time_text(at(known), tenths) if known else "a time such as 2023-03-10 13:25:00"
            edit.setPlaceholderText(f"the {end}: {example}" if known else f"the {end}, or {example}")

    def _show_no_frames(self, why):
        self._shown_frame_rows, self._apart = None, {}
        self._rows_in = []
        self.frames_table.setRowCount(0)
        self.frames_table.setColumnHidden(CONTOURS, True)
        self.frames_table.setColumnHidden(LAYERS, True)
        self._name_ends()
        self.frames_summary_label.setText(why)
        self._offer_include_all()

    def _show_frames(self, plan, apart):
        """List the frames of ``plan`` in the Frames tab; ``apart`` are those
        that are none of a difference (see planner.PlanResult)."""
        rows = list(zip(plan["driver_files"], plan["image_files"], plan["times"]))
        shown = rows, repr((plan["gaps"], plan.get("composite_files"), plan.get("composite_gaps")))
        if self._shown_frame_rows != shown:
            with busy(f"Listing {len(rows):,} frames…", self) if len(rows) > 1000 else nullcontext():
                self._fill_frames_table(plan, rows)
            self._shown_frame_rows = shown
            self._name_ends(plan["times"])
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
        tenths = has_tenths(plan["times"])
        table = self.frames_table
        table.setRowCount(len(rows))
        with self._setting_items():
            for row, (driver, image, when) in enumerate(rows):
                tick = QTableWidgetItem()
                tick.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                tick.setCheckState(Qt.Checked)
                tick.setData(Qt.UserRole, driver)
                table.setItem(row, TICK, tick)
                table.setItem(row, TIME, QTableWidgetItem(time_text(when, tenths) if when else "not known"))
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
        text = f"{len(self._rows_in):,} of {len(ticks):,} frames in the video"
        what = Counter(apart[row] for row in used if row in apart)
        if what:
            text += f" ({', '.join(f'{count:,} {APART[words][count > 1]}' for words, count in what.items())})"
        self.frames_summary_label.setText(text)
        self._offer_include_all()

    def _offer_include_all(self):
        enable_with_reason(
            self.include_all_btn,
            bool(self._excluded_frames),
            "Tick every frame again",
            "No frame is unticked",
        )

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
