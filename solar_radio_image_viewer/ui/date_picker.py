"""A date and time picker for a text field holding "YYYY-MM-DD HH:MM:SS":
a calendar button inside the field opens a card with a month grid (the
title switches to months, then years), a time entry and Now / Done. The
field stays typeable; the card changes it as you pick."""

import calendar
from datetime import date, datetime, time, timedelta

from PyQt5.QtCore import QEvent, QObject, QPointF, QRect, QRectF, QSize, QSizeF, Qt, pyqtSignal
from PyQt5.QtGui import QIcon, QPainter, QPen
from PyQt5.QtWidgets import QAction, QHBoxLayout, QLabel, QLineEdit, QPushButton, QToolButton, QVBoxLayout, QWidget

from ..utils.typed_times import typed_time
from .card import Popover
from .controls import theme_colour
from .icons import set_icon
from .item_delegates import small_ink
from .styles import (
    FONT_BODY,
    FONT_CAPTION,
    RADIUS,
    SPACE_M,
    SPACE_S,
    SPACE_XS,
    set_tone,
    text_font,
)
from .widgets import quiet_button

TIME_FORMAT = "%Y-%m-%d %H:%M:%S"
FIRST_YEAR = 1990  # before any of the archives
CELL = QSize(40, 32)  # a day's cell
DAY, MONTH = QSize(28, 28), QSize(80, 32)  # the ground of a day in it, and of a month or a year
YEARS_PER_PAGE = 12


def _today():
    """The day in UTC, as every time here: in the archives' zone it can be
    another than this computer's."""
    return datetime.utcnow().date()


def _chosen():
    """The fill and text of the chosen day, month or year."""
    return theme_colour("accent"), theme_colour("on_accent")


def _band():
    """The shading of the days in the window, while it is shown (see ``_paint_days``)."""
    return theme_colour("accent_soft")


class _Wheel:
    """The whole steps that a mouse wheel is turned: a touchpad sends many small ones."""

    def __init__(self):
        self._turned = 0

    def steps(self, event):
        """How many are complete with ``event``; away from oneself is up."""
        self._turned += event.angleDelta().y()
        steps = int(self._turned / 120)
        self._turned -= 120 * steps
        return steps


class CalendarGrid(QWidget):
    """The painted grid: the days of a month, the months of a year or a
    page of years. Days after ``latest`` cannot be picked (no data yet; one
    that the field holds is outlined). ``band`` is the other end of a window
    of time, which is not shown for now (see ``_paint_days``)."""

    picked = pyqtSignal(object)  # a date, in the days view
    title_changed = pyqtSignal()
    keys_moved = pyqtSignal()  # to another day, month or year (ui/focus_ring.py)

    DAYS, MONTHS, YEARS = range(3)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.mode = self.DAYS
        self.selected = self.latest = _today()
        self.setAccessibleName("Calendar")
        self.shown = self.selected.replace(day=1)  # the month on screen
        self.band = None
        self._hover = None
        self._wheel = _Wheel()
        self.first_weekday = 0  # Monday
        self.setFixedSize(CELL.width() * 7, CELL.height() * 7)

    # what is on screen
    def title(self):
        if self.mode == self.DAYS:
            return self.shown.strftime("%B %Y")
        if self.mode == self.MONTHS:
            return str(self.shown.year)
        first = self._first_year()
        return f"{first} – {first + YEARS_PER_PAGE - 1}"

    def _first_year(self):
        return self.shown.year - (self.shown.year - FIRST_YEAR) % YEARS_PER_PAGE

    def set_date(self, day):
        self.selected = day
        self.setAccessibleDescription(f"{day.day} {day.strftime('%B %Y')}")
        self._look_at(day.replace(day=1), self.DAYS)

    def step(self, sign):
        """The previous (-1) or next (+1) month, year or page of years."""
        year, month = self.shown.year, self.shown.month
        if self.mode == self.DAYS:
            month += sign
            year, month = year + (month - 1) // 12, (month - 1) % 12 + 1
        elif self.mode == self.MONTHS:
            year += sign
        else:
            year += sign * YEARS_PER_PAGE
        self._look_at(self._within(date(max(year, 1), month, 1)), self.mode)

    def _within(self, month):
        """``month``, or the first or last there is (also from a day in the future)."""
        return min(max(month, date(FIRST_YEAR, 1, 1)), self.latest.replace(day=1))

    def _look_at(self, month, mode):
        """Show the days of ``month`` (its first), the months of its year or the
        years round it."""
        self.shown, self.mode, self._hover = month, mode, None
        self.update()
        self.title_changed.emit()
        self.keys_moved.emit()

    def can_step(self, sign):
        if self.mode == self.DAYS:
            first, target = FIRST_YEAR * 12, self.shown.year * 12 + self.shown.month - 1 + sign
            last = self.latest.year * 12 + self.latest.month - 1
        elif self.mode == self.MONTHS:
            first, target, last = FIRST_YEAR, self.shown.year + sign, self.latest.year
        else:
            first, target, last = FIRST_YEAR, self._first_year() + sign * YEARS_PER_PAGE, self.latest.year
        return target >= first if sign < 0 else target <= last

    def zoom_out(self):
        """Days → months → years (the title was clicked)."""
        if self.mode < self.YEARS:
            self._look_at(self.shown, self.mode + 1)

    def zoom_in(self):
        """Years → months → days (Esc, or one of them was chosen)."""
        self._look_at(self.shown, self.mode - 1)

    def part_with_keys(self):
        """Where the keys are: the day, month or year they go on from."""
        now = {self.DAYS: self._day_with_keys(), self.MONTHS: self.shown.month, self.YEARS: self.shown.year}[self.mode]
        return next(self._ground(rect).toRect() for value, rect in self._cells() if value == now)

    def _day_with_keys(self):
        """The chosen day, or in another month its first."""
        return self.selected if self.selected.replace(day=1) == self.shown else self.shown

    # the cells
    def _days(self):
        """(date, rect) for the 42 cells under the weekday names."""
        offset = (self.shown.weekday() - self.first_weekday) % 7
        start = self.shown - timedelta(days=offset)
        w, h = CELL.width(), CELL.height()
        return [(start + timedelta(days=i), QRect((i % 7) * w, (i // 7 + 1) * h, w, h)) for i in range(42)]

    def _blocks(self):
        """(value, rect) for the 12 months or years, in a 3 × 4 grid."""
        w, h = self.width() // 3, self.height() // 4
        if self.mode == self.MONTHS:
            values = range(1, 13)
        else:
            values = range(self._first_year(), self._first_year() + YEARS_PER_PAGE)
        return [(v, QRect((i % 3) * w, (i // 3) * h, w, h)) for i, v in enumerate(values)]

    def _cells(self):
        return self._days() if self.mode == self.DAYS else self._blocks()

    def _ground(self, rect):
        """What is filled of the cell ``rect`` when it is chosen."""
        ground = QRectF(QPointF(), QSizeF(DAY if self.mode == self.DAYS else MONTH))
        ground.moveCenter(QRectF(rect).center())
        return ground

    def _enabled(self, value):
        if self.mode == self.DAYS:
            return date(FIRST_YEAR, 1, 1) <= value <= self.latest
        if self.mode == self.MONTHS:
            return (self.shown.year, value) <= (self.latest.year, self.latest.month)
        return FIRST_YEAR <= value <= self.latest.year

    def _at(self, pos):
        for value, rect in self._cells():
            if rect.contains(pos):
                return value if self._enabled(value) else None
        return None

    # events
    def mouseMoveEvent(self, event):
        hover = self._at(event.pos())
        if hover != self._hover:
            self._hover = hover
            self.update()

    def leaveEvent(self, event):
        self._hover = None
        self.update()

    def mousePressEvent(self, event):
        value = self._at(event.pos())
        if value is None or event.button() != Qt.LeftButton:
            return
        if self.mode == self.DAYS:
            self._pick(value)
        else:
            if self.mode == self.MONTHS:
                self.shown = date(self.shown.year, value, 1)
            else:
                self.shown = self._within(date(value, self.shown.month, 1))
            self.zoom_in()

    def _pick(self, day):
        self.set_date(day)
        self.picked.emit(day)

    def keyPressEvent(self, event):
        steps = {Qt.Key_Left: -1, Qt.Key_Right: 1, Qt.Key_Up: -7, Qt.Key_Down: 7}
        pages = {Qt.Key_PageUp: -1, Qt.Key_PageDown: 1}
        step, page = steps.get(event.key()), pages.get(event.key())
        if self.mode != self.DAYS:
            if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
                self.zoom_in()
            elif page and self.can_step(page):
                self.step(page)
            elif step:  # (three of them are a row)
                self._go(step // 7 * 3 if abs(step) == 7 else step)
            elif not page:
                super().keyPressEvent(event)
            return
        now = self._day_with_keys()
        if step:
            day = now + timedelta(days=step)
        elif page:
            month = now.month - 1 + page
            year, month = now.year + month // 12, month % 12 + 1
            day = date(year, month, min(now.day, calendar.monthrange(year, month)[1]))
        elif event.key() == Qt.Key_Space:
            day = now
        else:
            return super().keyPressEvent(event)
        day = min(day, self.latest)  # (from a day in the future, back to the last one)
        if day != self.selected and self._enabled(day):
            self._pick(day)

    def _go(self, count):
        """``count`` months or years on."""
        year, month = self.shown.year, self.shown.month
        if self.mode == self.MONTHS:
            year, month = year + (month - 1 + count) // 12, (month - 1 + count) % 12 + 1
        else:
            year += count
        self._look_at(self._within(date(year, month, 1)), self.mode)

    def wheelEvent(self, event):
        steps = self._wheel.steps(event)
        sign = -1 if steps > 0 else 1
        if steps and self.can_step(sign):
            self.step(sign)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        if self.mode == self.DAYS:
            self._paint_days(painter)
        else:
            self._paint_blocks(painter)
        painter.end()

    def _paint_days(self, painter):
        w, h = CELL.width(), CELL.height()
        painter.setFont(text_font(FONT_CAPTION))
        painter.setPen(theme_colour("text_3"))
        for i in range(7):
            name = calendar.day_abbr[(self.first_weekday + i) % 7][:2]
            painter.drawText(QRect(i * w, 0, w, h), Qt.AlignCenter, name)
        painter.setFont(text_font(FONT_BODY))
        today = _today()
        # The window's band and the outline of its other end are off for now
        # (the user found them confusing); uncomment these lines to bring them back
        # low, high = sorted((self.band, self.selected)) if self.band else (None, None)
        for day, rect in self._days():
            inner = self._ground(rect)
            in_month = day.month == self.shown.month
            # if low is not None and low <= day <= high and low != high:
                # # the window, as a band joining the two ends
                # band = QRectF(rect).adjusted(0, 3, 0, -3)
                # if day == low:
                    # band.setLeft(inner.center().x())
                # if day == high:
                    # band.setRight(inner.center().x())
                # painter.fillRect(band, _band())
            selected = day == self.selected
            # end = self.band is not None and day == self.band
            usable = self._enabled(day)
            painter.setPen(Qt.NoPen)
            if selected and usable:
                painter.setBrush(_chosen()[0])
                painter.drawRoundedRect(inner, RADIUS, RADIUS)
            elif selected:  # typed, and in the future
                painter.setBrush(Qt.NoBrush)
                painter.setPen(QPen(theme_colour("text_off"), 1))
                painter.drawRoundedRect(inner.adjusted(0.5, 0.5, -0.5, -0.5), RADIUS, RADIUS)
            elif day == self._hover:
                painter.setBrush(theme_colour("fill_hover"))
                painter.drawRoundedRect(inner, RADIUS, RADIUS)
            # if end and not selected:
                # painter.setBrush(Qt.NoBrush)
                # painter.setPen(QPen(theme_colour("accent_text"), 1))
                # painter.drawRoundedRect(inner.adjusted(0.5, 0.5, -0.5, -0.5), RADIUS, RADIUS)
            if day == today and not selected:
                painter.setPen(Qt.NoPen)
                painter.setBrush(theme_colour("accent_text"))
                painter.drawEllipse(QRectF(inner.center().x() - 1.5, inner.bottom() - 5, 3, 3))
            if not usable:
                color = theme_colour("text_off")
            elif selected:
                color = _chosen()[1]
            elif not in_month:
                color = theme_colour(small_ink(True, day == self._hover))
            else:
                color = theme_colour("text")
            painter.setPen(color)
            painter.drawText(rect, Qt.AlignCenter, str(day.day))

    def _paint_blocks(self, painter):
        painter.setFont(text_font(FONT_BODY))
        current = self.selected.month if self.mode == self.MONTHS else self.selected.year
        same = self.mode == self.YEARS or self.selected.year == self.shown.year
        for value, rect in self._blocks():
            inner = self._ground(rect)
            chosen = same and value == current
            painter.setPen(Qt.NoPen)
            if chosen:
                painter.setBrush(_chosen()[0])
                painter.drawRoundedRect(inner, RADIUS, RADIUS)
            elif value == self._hover:
                painter.setBrush(theme_colour("fill_hover"))
                painter.drawRoundedRect(inner, RADIUS, RADIUS)
            text = calendar.month_abbr[value] if self.mode == self.MONTHS else str(value)
            if chosen:
                painter.setPen(_chosen()[1])
            else:
                painter.setPen(theme_colour("text" if self._enabled(value) else "text_off"))
            painter.drawText(rect, Qt.AlignCenter, text)


class TimeEdit(QLineEdit):
    """HH:MM:SS. The arrow keys and the wheel step the part under the
    cursor (hours, minutes or seconds), wrapping round."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setInputMask("99:99:99")
        self.setAccessibleName("Time")
        self.setAlignment(Qt.AlignCenter)
        self.setFixedWidth(self.fontMetrics().horizontalAdvance("00:00:00") + 28)
        self.setToolTip("Hours : minutes : seconds (UTC)\nThe arrow keys or the wheel step the part under the cursor")
        self._wheel = _Wheel()

    def value(self):
        try:
            h, m, s = (int(part) for part in self.text().split(":"))
            return time(h, m, s)
        except ValueError:
            return None

    def set_value(self, value):
        position = self.cursorPosition()
        self.setText(value.strftime("%H:%M:%S"))
        self.setCursorPosition(position)

    def _step(self, sign):
        value = self.value() or time(0, 0, 0)
        part = min(self.cursorPosition() // 3, 2)
        h, m, s = value.hour, value.minute, value.second
        if part == 0:
            h = (h + sign) % 24
        elif part == 1:
            m = (m + sign) % 60
        else:
            s = (s + sign) % 60
        self.set_value(time(h, m, s))
        self.textEdited.emit(self.text())

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Up, Qt.Key_Down):
            self._step(1 if event.key() == Qt.Key_Up else -1)
        else:
            super().keyPressEvent(event)

    def wheelEvent(self, event):
        steps = self._wheel.steps(event)
        if steps:
            self._step(1 if steps > 0 else -1)
        event.accept()


class DateTimePopup(Popover):
    """The popup under a field: a month header, the grid, the time and
    Now / Done. Emits ``changed`` with each pick. ``now`` is another button
    in the place of Now: its text, its tooltip and a function giving the time
    it picks."""

    changed = pyqtSignal(object)  # a datetime

    def __init__(self, parent=None, with_time=True, now=None):
        super().__init__(parent)
        self.with_time = with_time
        now_text, now_tip, self.now = now or (
            ("Now", "The current time, UTC", datetime.utcnow) if with_time else ("Today", "Today, UTC", datetime.utcnow))
        self.setAccessibleName("Date and time" if with_time else "Date")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE_M, SPACE_S, SPACE_M, SPACE_M)
        layout.setSpacing(SPACE_S)

        head = QHBoxLayout()
        head.setSpacing(0)
        self.title_button = QPushButton()  # its words, and an arrow after them
        self.title_button.setObjectName("PickerTitle")
        self.title_button.setLayoutDirection(Qt.RightToLeft)
        self.title_button.setToolTip("Choose the month or year")
        self.prev_button, self.next_button = QToolButton(), QToolButton()
        for button, name, tip in ((self.prev_button, "chevron-left", "Earlier"), (self.next_button, "chevron-right", "Later")):
            button.setObjectName("IconOnlyNBGButton")
            set_icon(button, name)
            button.setToolTip(tip)
        head.addWidget(self.title_button)
        head.addStretch()
        head.addWidget(self.prev_button)
        head.addWidget(self.next_button)
        layout.addLayout(head)

        self.grid = CalendarGrid()
        layout.addWidget(self.grid, 0, Qt.AlignHCenter)

        foot = QHBoxLayout()
        layout.addLayout(foot)  # (first: what is shown before it has its place is a window of its own for a moment)
        foot.setContentsMargins(0, SPACE_XS, 0, 0)
        foot.setSpacing(0)
        self.time_edit = TimeEdit()
        utc = QLabel("UTC")
        utc.setObjectName("Label")
        utc.setContentsMargins(SPACE_S, 0, 0, 0)
        for widget in (self.time_edit, utc):
            foot.addWidget(widget)
            widget.setVisible(with_time)
        foot.addStretch()
        self.now_button = quiet_button(now_text, self._now)
        self.now_button.setToolTip(now_tip)
        self.done_button = QPushButton("Done")
        self.done_button.setDefault(True)
        foot.addWidget(self.now_button)
        foot.addSpacing(SPACE_XS)
        foot.addWidget(self.done_button)

        self.title_button.clicked.connect(self.grid.zoom_out)
        self.prev_button.clicked.connect(lambda: self.grid.step(-1))
        self.next_button.clicked.connect(lambda: self.grid.step(1))
        self.grid.title_changed.connect(self._update_head)
        self.grid.picked.connect(self._day_picked)
        self.time_edit.textEdited.connect(self._time_typed)
        self.done_button.clicked.connect(self.close)

    def set_value(self, value, band=None):
        """Show ``value`` (a datetime), the window's other end ``band``."""
        self.grid.latest = _today()
        self.grid.band = band.date() if band is not None else None
        # (a day there are days round: the grid shows them too)
        self.grid.set_date(min(max(value.date(), date(2, 1, 1)), date(9998, 12, 31)))
        self._set_time(value.time())
        self._update_head()

    def value(self):
        return datetime.combine(self.grid.selected, self._time)

    def _set_time(self, value):
        self._time = value  # the last that was one: 24:00:00 is not
        self.time_edit.set_value(value)
        set_tone(self.time_edit, None)

    def _time_typed(self):
        value = self.time_edit.value()
        set_tone(self.time_edit, "error" if value is None else None)
        if value is not None:
            self._time = value
            self._emit()

    def _day_picked(self, day):
        self._set_time(self._time)  # (what the day is picked with, whatever was typed)
        self._emit()
        if not self.with_time:  # a date alone: one click picks it
            self.close()

    def _emit(self):
        self.changed.emit(self.value())

    def _now(self):
        """That is the whole choice, date and time: the popup has done its part."""
        self.set_value(self.now().replace(microsecond=0),
                       None if self.grid.band is None else datetime.combine(self.grid.band, time()))
        self._emit()
        self.close()

    def _update_head(self):
        further = self.grid.mode < CalendarGrid.YEARS
        self.title_button.setText(self.grid.title())
        if further:
            set_icon(self.title_button, "chevron-down", 14)
        else:
            self.title_button.setIcon(QIcon())
        self.title_button.setEnabled(further)
        self.prev_button.setEnabled(self.grid.can_step(-1))
        self.next_button.setEnabled(self.grid.can_step(1))

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.close()
        elif event.key() == Qt.Key_Escape and self.grid.mode != CalendarGrid.DAYS:
            self.grid.zoom_in()
        else:
            super().keyPressEvent(event)

    def show_under(self, field):
        """Open below ``field``, or above it where there is no room."""
        self.adjustSize()
        self.place_at(field, "below", apart=SPACE_XS)
        self.show()
        self.grid.setFocus()


class _Picker(QObject):
    """Keeps a field's calendar button: opens the card and writes the picks
    into the field."""

    def __init__(self, field, on_change, band, fmt, now, read):
        super().__init__(field)
        self.fmt = fmt
        self.read = read or self._in_the_field
        self.now = now
        self.with_time = "%H" in fmt
        self.field = field
        self.on_change = on_change
        self.band = band
        self.popup = None
        what = "a date and time" if self.with_time else "a date"
        self.action = QAction(f"Choose {what}", field)
        set_icon(self.action, "calendar", ink="text_3")
        self.action.setToolTip(f"Choose {what} (Alt+Down)")
        self.action.triggered.connect(self.open)
        field.addAction(self.action, QLineEdit.TrailingPosition)
        field.installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.KeyPress and event.key() == Qt.Key_Down and event.modifiers() & Qt.AltModifier:
            self.open()
            return True
        return False

    def open(self):
        if self.popup is None:
            self.popup = DateTimePopup(self.field, with_time=self.with_time, now=self.now)
            self.popup.changed.connect(self._picked)
        value = self.read(self.field.text())
        if value is None:
            value = datetime.utcnow().replace(minute=0, second=0, microsecond=0)
        self.popup.set_value(value, self.band() if self.band else None)
        self.popup.show_under(self.field)

    @staticmethod
    def _in_the_field(text):
        typed = typed_time(text)
        return typed and typed.on()

    def _picked(self, value):
        text = value.strftime(self.fmt)
        if text != self.field.text():
            self.field.setText(text)
            self.field.setCursorPosition(0)  # (a narrow field shows its beginning)
            self.on_change(text)


def attach_date_picker(field, on_change, band=None, fmt=TIME_FORMAT, now=None, read=None):
    """Give ``field`` (a QLineEdit of ``fmt`` text, a date and time unless
    ``fmt`` has no hours: then a date, picked with one click) a calendar
    button.
    Each pick sets its text and calls ``on_change(text)``, as typing calls
    a textEdited slot. ``band()`` returns the other end of the window (a
    datetime or None), which is not shown for now; ``now`` replaces the button
    Now (see DateTimePopup). ``read(text)`` is the datetime in a field that knows
    the day of a time without one, or None."""
    return _Picker(field, on_change, band, fmt, now, read)
