"""
The instruments at the left of the window with the images of the Sun: under
their observatories, each with what it shows, those with images of the day
only until all are asked for or searched. A click shows an instrument; a click
with Ctrl lays it over the one that is shown.
"""

from datetime import date
from typing import Optional

from PyQt5.QtCore import QEvent, QPoint, QRect, QRectF, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFontMetrics, QPainter
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QStyle,
    QStyledItemDelegate,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from . import helioviewer_catalog as catalog
from . import helioviewer_lwa as lwa
from .helioviewer_view import observer_name
from .noaa_events.workers import LWA_FIRST
from .ui.icons import as_search_field
from .ui.item_delegates import draw_mark
from .ui.styles import (
    FONT_BODY,
    FONT_CAPTION,
    RADIUS,
    SPACE_L,
    SPACE_M,
    SPACE_S,
    SPACE_XS,
    text_font,
    theme_manager,
    themed,
)
from .ui.widgets import link_button

WIDTH = 240  # px, of the column
ROW, HEADING = 44, 28  # px: an instrument and what it shows, an observatory
MARK = 16  # px, of the icon at a row's right
LIST_LEAST = 170  # px, the least height of the list: four instruments under two observatories
FOOT = 40  # px, the line under the list: level with the one under the picture
SOURCE_ROLE, GROUP_ROLE, DIM_ROLE = Qt.UserRole, Qt.UserRole + 1, Qt.UserRole + 2
SHOWS_ROLE, NOTE_ROLE, OVER_ROLE = Qt.UserRole + 3, Qt.UserRole + 4, Qt.UserRole + 5
HOW_TO_LAY_OVER = "Ctrl+click lays it over the instrument shown"
LWA_SHOWS = "Radio, 12 bands, 34 to 84 MHz"


def cadence_text(seconds) -> str:
    """``36 s``, ``12 min``, ``1 h``."""
    seconds = max(1, int(round(seconds)))
    if seconds < 90:
        return f"{seconds} s"
    if seconds < 90 * 60:
        return f"{round(seconds / 60):g} min"
    hours = seconds / 3600
    return f"{hours:.1f}".rstrip("0").rstrip(".") + " h"


def when_it_has(note) -> str:
    """Of an instrument without images of the day: when it has them, from the
    ``note`` of its Source ("to 2011-01-11")."""
    way, _, day = note.partition(" ")
    return {"to": f"Images until {day}", "from": f"Images since {day}"}.get(way, note)


class SourceTree(QTreeWidget):
    """The rows: an observatory, folded and unfolded by a click, and its
    instruments. A Ctrl+click on one asks for it as a second layer instead of
    selecting it."""

    overlay_picked = pyqtSignal(object)  # the item

    def mousePressEvent(self, event):
        item = self.itemAt(event.pos())
        if event.button() != Qt.LeftButton or item is None:
            super().mousePressEvent(event)
        elif item.data(0, GROUP_ROLE):
            item.setExpanded(not item.isExpanded())
        elif event.modifiers() & Qt.ControlModifier and item.data(0, SOURCE_ROLE):
            self.overlay_picked.emit(item)
        else:
            super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        self.mousePressEvent(event)  # (the second of two clicks: nothing of its own)

    def resizeEvent(self, event):
        """The row chosen stays in view when a movie's strip takes some of the room."""
        before = QRect(QPoint(0, 0), event.oldSize())
        seen = [item for item in self.selectedItems() if self.visualItemRect(item).intersects(before)]
        super().resizeEvent(event)
        for item in seen:
            self.scrollToItem(item, QAbstractItemView.EnsureVisible)


class SourceRows(QStyledItemDelegate):
    """An observatory in small, with an arrow while it is folded; an instrument
    and under its name what it shows, or when it has images."""

    def sizeHint(self, option, index):
        return QSize(1, HEADING if index.data(GROUP_ROLE) else ROW)

    def paint(self, painter, option, index):
        palette, row = theme_manager.palette, QRectF(option.rect).adjusted(SPACE_S, 0, -SPACE_S, 0)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        over = bool(option.state & QStyle.State_MouseOver)
        words = row.adjusted(SPACE_S, 0, -SPACE_S, 0)
        if index.data(GROUP_ROLE):
            painter.setFont(text_font(FONT_CAPTION, "medium"))
            painter.setPen(QColor(palette["text_2" if over else "text_3"]))
            painter.drawText(words.adjusted(0, 4, 0, 0), Qt.AlignLeft | Qt.AlignVCenter, index.data(Qt.DisplayRole))
            tree = option.widget
            if tree is not None and not tree.isExpanded(index):
                self._mark(painter, "chevron-right", words.adjusted(0, 4, 0, 0), "text_3")
            painter.restore()
            return
        dim, chosen = bool(index.data(DIM_ROLE)), bool(option.state & QStyle.State_Selected)
        if chosen or over:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(palette["accent_soft" if chosen else "fill"]))
            painter.drawRoundedRect(row.adjusted(0, 1, 0, -1), RADIUS, RADIUS)
        if index.data(OVER_ROLE):
            self._mark(painter, "combine", words, "accent_text")
            words.setRight(words.right() - MARK - SPACE_XS)
        name, shows = text_font(FONT_BODY, "medium" if chosen else "regular"), text_font(FONT_CAPTION)
        high = QFontMetrics(name).height() + QFontMetrics(shows).height()
        first = QRectF(words.left(), row.center().y() - high / 2, words.width(), QFontMetrics(name).height())
        second = QRectF(words.left(), first.bottom(), words.width(), QFontMetrics(shows).height())
        for font, token, text, where in (
            (name, "text_off" if dim else "text", index.data(Qt.DisplayRole), first),
            (shows, "text_off" if dim else "text_2" if chosen else "text_3", index.data(NOTE_ROLE) or index.data(SHOWS_ROLE), second),
        ):
            painter.setFont(font)
            painter.setPen(QColor(palette[token]))
            painter.drawText(where, Qt.AlignLeft | Qt.AlignVCenter, QFontMetrics(font).elidedText(text or "", Qt.ElideRight, int(where.width())))
        painter.restore()

    @staticmethod
    def _mark(painter, name, words, token):
        draw_mark(painter, name, QRectF(words.right() - MARK, words.top(), MARK, words.height()), token)


class InstrumentList(QFrame):
    """The column: a field to find an instrument with, the rows, and under them
    the way to those without images of the day."""

    selected = pyqtSignal()  # another instrument is the one selected
    laid_over = pyqtSignal(object)  # the Source to lay over it
    entered = pyqtSignal()  # Return in the field, or a double click: this one

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Sidebar")
        self.setFixedWidth(WIDTH)
        self._days = None  # (first, last): of the images that are looked at
        self._all = False  # those without images of these days as well
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, SPACE_S, 0, 0)
        layout.setSpacing(0)

        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Find an instrument")
        self.filter_edit.setAccessibleName("Find an instrument")
        self.filter_edit.setToolTip(
            "Words of the name, the observatory or what it shows (Ctrl+F): 171, stereo, corona.\nEnter shows the first one listed."
        )
        as_search_field(self.filter_edit)
        self.filter_edit.textChanged.connect(lambda _text: self._sift())
        self.filter_edit.returnPressed.connect(self._entered)
        field = QHBoxLayout()
        field.setContentsMargins(SPACE_M, 0, SPACE_M, SPACE_XS)
        field.addWidget(self.filter_edit)
        layout.addLayout(field)

        self.filter_note = QLabel("No instrument has these words")
        self.filter_note.setObjectName("Caption")
        self.filter_note.setContentsMargins(SPACE_L, SPACE_S, SPACE_L, 0)
        self.filter_note.hide()
        layout.addWidget(self.filter_note)

        self.tree = SourceTree()
        self.tree.setObjectName("FileList")  # (its rows are painted here)
        self.tree.setAccessibleName("Instruments")
        self.tree.setMinimumHeight(LIST_LEAST)
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(0)
        self.tree.setRootIsDecorated(False)
        self.tree.setUniformRowHeights(False)
        self.tree.setMouseTracking(True)
        self.tree.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.tree.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.tree.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tree.setItemDelegate(SourceRows(self.tree))
        self.tree.itemSelectionChanged.connect(self._selection_changed)
        self.tree.overlay_picked.connect(lambda item: self.laid_over.emit(item.data(0, SOURCE_ROLE)))
        self.tree.itemExpanded.connect(lambda _item: self.tree.viewport().update())
        layout.addWidget(self.tree, 1)
        self.note = QLabel()
        self.note.setObjectName("Caption")
        self.note.setWordWrap(True)
        self.note.setContentsMargins(SPACE_L, SPACE_S, SPACE_L, SPACE_S)
        self.note.hide()
        layout.addWidget(self.note)

        self.foot = QFrame()
        self.foot.setObjectName("Pinned")
        self.foot.setFixedHeight(FOOT)
        foot = QHBoxLayout(self.foot)
        foot.setContentsMargins(SPACE_L, 0, SPACE_L, 0)
        self.all_link = link_button("", self._toggle_all, flush=True)
        foot.addWidget(self.all_link)
        foot.addStretch()
        layout.addWidget(self.foot)
        self.lwa_group = None
        themed(self, lambda _palette: self.tree.viewport().update())

    # ------------------------------------------------------------ what is in it

    def say(self, text):
        """What there is to know of the list, under it; "" for nothing."""
        self.note.setText(text)
        self.note.setVisible(bool(text))

    def set_sources(self, sources):
        """Helioviewer's ``sources``, before OVRO-LWA's; the one selected stays."""
        kept, place = self.selected_name(), self.tree.verticalScrollBar().value()
        self.tree.blockSignals(True)
        self._clear()
        for observatory, group in catalog.group_by_observatory(sources):
            item = self._group(observer_name(observatory), catalog.OBSERVATORY_NAMES.get(observatory, observatory))
            for source in group:
                self._row(item, source, source.label, source.shows, "\n".join(filter(None, (
                    source.name if source.name != source.label else "", source.shows, source.observatory_name,
                    f"Images usually {cadence_text(source.cadence)} apart", HOW_TO_LAY_OVER,
                ))))
            place_of = self.tree.topLevelItemCount() if self.lwa_group is None else self.tree.indexOfTopLevelItem(self.lwa_group)
            self.tree.insertTopLevelItem(place_of, item)
        if self.lwa_group is None:
            self.add_lwa_group()
        self.tree.expandAll()
        if kept:
            self.select(kept)
        self.tree.blockSignals(False)
        self._date()
        self._sift()
        self.tree.verticalScrollBar().setValue(place)

    def _clear(self):
        for i in reversed(range(self.tree.topLevelItemCount())):
            if self.tree.topLevelItem(i) is not self.lwa_group:
                self.tree.takeTopLevelItem(i)

    def add_lwa_group(self):
        """OVRO-LWA's daily movie: the montage of its 12 bands, and each band."""
        if self.lwa_group is not None:
            return
        self.lwa_group = self._group(
            f"{lwa.OBSERVATORY}, its own archive",
            "Owens Valley Radio Observatory Long Wavelength Array: its daily movie, from the OVRO-LWA portal (NJIT), "
            "not from Helioviewer. Each frame shows at the time it was taken.",
        )
        for entry in lwa.entries():
            self._row(
                self.lwa_group, entry, entry[0], LWA_SHOWS if lwa.view_of(entry) == lwa.MONTAGE else "Radio, one band",
                "From OVRO-LWA's daily movie, not from Helioviewer.\nFrames come every 10 to 60 s, with gaps.",
            )
        self.tree.addTopLevelItem(self.lwa_group)
        self.lwa_group.setExpanded(True)

    @staticmethod
    def _group(name, tip):
        item = QTreeWidgetItem()
        item.setText(0, name)
        item.setToolTip(0, tip)
        item.setData(0, GROUP_ROLE, True)
        item.setFlags(Qt.ItemIsEnabled)
        return item

    @staticmethod
    def _row(group, entry, name, shows, tip):
        item = QTreeWidgetItem()
        item.setText(0, name)
        item.setData(0, SOURCE_ROLE, entry)
        item.setData(0, SHOWS_ROLE, shows)
        item.setToolTip(0, tip)
        item.setData(0, Qt.AccessibleDescriptionRole, shows)
        group.addChild(item)

    def items(self):
        """Each instrument's row, with that of its observatory."""
        for i in range(self.tree.topLevelItemCount()):
            group = self.tree.topLevelItem(i)
            for j in range(group.childCount()):
                yield group, group.child(j)

    def sources_of_the_day(self):
        """The Helioviewer instruments that have images of the days looked at."""
        return [source for _group, item in self.items() if isinstance(source := item.data(0, SOURCE_ROLE), catalog.Source) and not item.data(0, DIM_ROLE)]

    # ------------------------------------------------------------ which are shown

    def set_days(self, first: date, last: Optional[date] = None):
        """The days that the images looked at are of: an instrument without any
        of them says when it has images."""
        days = first, first if last is None else last
        if days != self._days:
            self._days = days
            self._date()
            self._sift()

    def _date(self):
        if self._days is None:
            return
        first, last = self._days
        for _group, item in self.items():
            source = item.data(0, SOURCE_ROLE)
            if isinstance(source, catalog.Source):
                # Without any only when all the days are before its first image, or after its last
                before, after = source.date_note(last), source.date_note(first)
                note = when_it_has(before if before.startswith("from") else after if after.startswith("to") else "")
            else:
                note = f"Nothing before {LWA_FIRST:%Y-%m}" if last < LWA_FIRST else ""
            item.setData(0, DIM_ROLE, bool(note))
            item.setData(0, NOTE_ROLE, note or None)

    def _sift(self):
        """The rows that have the words of the field; without any, those with
        images of the day, the one selected and, once asked for, the others."""
        words = self.filter_edit.text().lower().split()
        for i in range(self.tree.topLevelItemCount()):
            group, shown = self.tree.topLevelItem(i), 0
            for j in range(group.childCount()):
                item = group.child(j)
                text = " ".join((item.text(0), item.data(0, SHOWS_ROLE) or "", group.text(0), group.toolTip(0))).lower()
                wanted = all(word in text for word in words) if words else self._all or not item.data(0, DIM_ROLE) or item.isSelected()
                item.setHidden(not wanted)
                shown += wanted
            group.setHidden(not shown)
        self.filter_note.setVisible(bool(words) and all(item.isHidden() for _group, item in self.items()))
        self._say_all()
        self.tree.viewport().update()

    def _say_all(self):
        dim = [bool(item.data(0, DIM_ROLE)) for _group, item in self.items()]
        self.foot.setVisible(any(dim) and not self.filter_edit.text().strip())
        self.all_link.setText("Only those of this day" if self._all else f"Show all {len(dim)} instruments")
        self.all_link.setToolTip(
            "Leave out the instruments without images of this day" if self._all
            else f"The other {sum(dim)} have no images of this day; when they have some stands with them"
        )

    def _toggle_all(self):
        self._all = not self._all
        self._sift()
        self.show_selected()

    def _entered(self):
        """Return in the field: the instrument selected or, when the words leave
        it out, the first one listed that has images of the day."""
        listed = [item for _group, item in self.items() if not item.isHidden()]
        if not listed:
            return
        if not any(item.isSelected() for item in listed):
            self.tree.setCurrentItem(next((item for item in listed if not item.data(0, DIM_ROLE)), listed[0]))
        self.entered.emit()

    # ------------------------------------------------------------ the one selected

    def entry_named(self, name):
        """The row of the instrument ``name``, or None."""
        for _group, item in self.items():
            data = item.data(0, SOURCE_ROLE)
            if (data.name if isinstance(data, catalog.Source) else data[0]) == name:
                return item
        return None

    def select(self, name) -> bool:
        """Select the instrument ``name``, if it is there."""
        item = self.entry_named(name)
        if item is None:
            return False
        item.setHidden(False)
        self.tree.setCurrentItem(item)  # (selects it, and the arrow keys go on from it)
        return True

    def show_selected(self):
        for item in self.tree.selectedItems():
            self.tree.scrollToItem(item, QAbstractItemView.EnsureVisible)

    def selected_source(self):
        """The ``Source`` selected, or OVRO-LWA's entry tuple, or None."""
        # (also while the words in the field leave it out: Qt's selectedItems does not count what is hidden)
        return next((item.data(0, SOURCE_ROLE) for _group, item in self.items() if item.isSelected()), None)

    def selected_name(self) -> str:
        source = self.selected_source()
        if source is None:
            return ""
        return source.name if isinstance(source, catalog.Source) else source[0]

    def mark_laid_over(self, source):
        """``source`` (None for none) lies over the one shown: its row says so."""
        for _group, item in self.items():
            data = item.data(0, SOURCE_ROLE)
            item.setData(0, OVER_ROLE, source is not None and isinstance(data, catalog.Source) and data.source_id == source.source_id)

    def _selection_changed(self):
        if self.tree.selectedItems():
            self.selected.emit()

    def focus_field(self):
        self.filter_edit.setFocus(Qt.ShortcutFocusReason)
        self.filter_edit.selectAll()

    def clear_field(self) -> bool:
        """Esc in the field takes its words away; whether there were any."""
        if not self.filter_edit.hasFocus() or not self.filter_edit.text():
            return False
        self.filter_edit.clear()
        self.show_selected()
        return True

    def event(self, event):
        if event.type() == QEvent.FontChange:
            self.tree.viewport().update()
        return super().event(event)
