"""
The splash screen: a card in the window's look that says what the start is at, until the
window can be used. It is not kept over the windows of other programs.

The thread that loads says its steps by ``show_message`` and ``set_progress``, the window
that is being built by ``step``. Where something outside holds a step up, as CASA does
when it looks for newer data of its own, ``set_waiting`` says what, and since when.
"""

import time

from PyQt5.QtCore import QRect, QRectF, QSize, Qt, QTimer
from PyQt5.QtGui import QColor, QFontMetricsF, QLinearGradient, QPainter, QPixmap
from PyQt5.QtWidgets import QSplashScreen, QWidget

from .ui.icons import logo_pixmap
from .ui.popups import BLUR, DROP, paint_card, paint_shadow, see_through
from .ui.styles import (
    FONT_BODY,
    FONT_CAPTION,
    FONT_TITLE,
    SPACE_L,
    SPACE_M,
    SPACE_S,
    SPACE_XL,
    reduce_motion,
    text_font,
    theme_manager,
)

FRAME_S = 0.03  # between two frames of what moves
WAIT_SHOWN_S = 2.0  # a wait that has lasted this long shows its time and its hint
WAIT_GAP_S = 0.5  # waits that follow each other closer than this count as one
GLINT_S = 1.6  # the glint runs along the bar once in this time, while waiting

CARD = QSize(440, 196)
PAD = SPACE_XL
LOGO = 64
LINE = 18  # the height of the line that says what it does
BAR = 3


class ModernSplashScreen(QSplashScreen):
    """The logo, the name, what the start is at and a thin bar for how far it is."""

    def __init__(self, version="1.0.0"):
        self._clear = see_through()  # (else no shadow, and square corners)
        around = (BLUR, BLUR, BLUR, BLUR + DROP) if self._clear else (0, 0, 0, 0)
        self.card = QRect(around[0], around[1], CARD.width(), CARD.height())
        window = QPixmap(self.card.right() + 1 + around[2], self.card.bottom() + 1 + around[3])
        window.fill(Qt.transparent)
        super().__init__(window)
        if self._clear:
            self.setAttribute(Qt.WA_TranslucentBackground)
        self.version = version
        self._logo = logo_pixmap(LOGO, self.devicePixelRatioF())

        self.loading_text = "Starting…"
        self._target_progress = 0  # percent
        self.progress = 0.0  # what the bar shows of it: it glides there

        # What holds a step up from outside (a download), see set_waiting
        self._wait_reason = ""
        self._wait_detail = ""
        self._wait_hint = ""
        self._wait_since = 0.0
        self._wait_ended = float("-inf")

        self._last_frame = time.monotonic()
        self._frames = QTimer(self, interval=int(FRAME_S * 1000), timeout=self._animate)
        self._frames.start()

    # ------------------------------------------------------------- what it is told
    def show_message(self, message):
        """The step it is at."""
        self.loading_text = message
        self._show_step()

    def set_progress(self, value):
        """How far the start is, 0 to 100. It only goes forward, whatever order the
        steps report in."""
        self._target_progress = max(self._target_progress, min(100, value))

    def set_waiting(self, reason, detail="", hint=""):
        """Something outside holds the step up (CASA downloading its data). ``reason``
        shows in place of the step, with ``detail`` (how far it is); once it has
        lasted a while the time it has taken shows too, and ``hint`` above it (why,
        and what can be done about it). A glint runs along the bar, which stands still
        meanwhile. An empty ``reason`` ends it; waits that follow each other at once
        count as one."""
        now = time.monotonic()
        if reason and not self._wait_reason and now - self._wait_ended > WAIT_GAP_S:
            self._wait_since = now
        if self._wait_reason and not reason:
            self._wait_ended = now
        self._wait_reason, self._wait_detail, self._wait_hint = reason, detail, hint
        self._show_step()

    def step(self, message, value):
        """Say what the window's thread does next, on screen before it does: no timer
        runs meanwhile, so these steps are all that moves the splash while the window
        is built. (Not by processEvents, as QSplashScreen's own repaint() does: that
        would run what is queued for a window still being built.)"""
        self.show_message(message)
        self.set_progress(value)
        self._advance()
        QWidget.repaint(self)

    def finish(self, widget):
        """The window is up: the bar is full, and the splash goes as soon as the window
        is on screen (QSplashScreen waits for that, up to a second, so ``widget`` must
        be shown first)."""
        self._frames.stop()
        self.set_waiting("")
        self._target_progress = self.progress = 100
        QWidget.repaint(self)
        super().finish(widget)

    # ------------------------------------------------------------------ what it says
    def waited(self):
        """Seconds the wait shown has lasted (0 with none)."""
        return time.monotonic() - self._wait_since if self._wait_reason else 0.0

    def status_text(self):
        """The line above the bar: the step, or what holds it up, how far that is and
        how long it has taken."""
        if not self._wait_reason:
            return self.loading_text
        parts = [self._wait_detail] if self._wait_detail else []
        waited = int(self.waited())
        if waited >= WAIT_SHOWN_S:
            parts.append(f"{waited // 60}:{waited % 60:02d}")
        if not parts:
            return self._wait_reason
        return " · ".join([self._wait_reason.rstrip("…")] + parts)

    def hint_text(self):
        """The hint of a wait that has lasted a while ("" otherwise)."""
        return self._wait_hint if self._wait_reason and self.waited() >= WAIT_SHOWN_S else ""

    # ---------------------------------------------------------------- what moves in it
    def _advance(self):
        """Move the bar on by the time gone since the last frame."""
        now = time.monotonic()
        frames = max(1, round((now - self._last_frame) / FRAME_S))
        self._last_frame = now
        for _ in range(min(frames, 100)):
            left = self._target_progress - self.progress
            if left <= 0:
                break
            self.progress = min(self._target_progress, self.progress + max(0.2, left * 0.1))

    def _animate(self):
        """The next frame, if anything moves."""
        moves = self.progress < self._target_progress
        self._advance()
        if self._wait_reason:
            self._show_step()
        elif moves:
            self.update(self.bar_rect())

    def _show_step(self):
        """Paint again what is under the name."""
        self.update(self.card.adjusted(1, PAD + LOGO, -1, -1))

    # ------------------------------------------------------------------ where it is
    def bar_rect(self):
        inside = self.card.adjusted(PAD, PAD, -PAD, -PAD)
        return QRect(inside.left(), inside.bottom() + 1 - BAR, inside.width(), BAR)

    def status_rect(self):
        bar = self.bar_rect()
        return QRect(bar.left(), bar.top() - SPACE_S - LINE, bar.width(), LINE)

    def hint_layout(self):
        """``(font, room, fits)`` to draw the hint with: the room between the logo and
        the status line, and the largest of the small sizes at which the hint, wrapped,
        fits there."""
        status, top = self.status_rect(), self.card.top() + PAD + LOGO + SPACE_M
        room = QRectF(status.left(), top, status.width(), status.top() - SPACE_S - top)
        for size in (FONT_CAPTION, FONT_CAPTION - 1):
            font = text_font(size)
            needed = QFontMetricsF(font).boundingRect(
                QRectF(0, 0, room.width(), 1000), Qt.TextWordWrap, self._whole_paths(self._wait_hint)
            )
            if needed.height() <= room.height():
                return font, room, True
        return font, room, False

    @staticmethod
    def _whole_paths(text):
        """``text`` to draw wrapped, with no line ending inside a path (after one of its
        slashes)."""
        return text.replace("/", "/\u2060")

    # ------------------------------------------------------------------- how it looks
    def paintEvent(self, _event):
        palette, painter = theme_manager.palette, QPainter(self)
        if self._clear:
            paint_shadow(painter, self.card)
        paint_card(painter, self.card, round_corners=self._clear)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        left, top = self.card.left() + PAD, self.card.top() + PAD
        painter.drawPixmap(left, top, self._logo)

        beside = left + LOGO + SPACE_L
        for text, y, high, font, ink in (
            ("SolarViewer", top + 6, 30, text_font(FONT_TITLE, "semibold"), "text"),
            (f"Version {self.version}", top + 38, 18, text_font(FONT_CAPTION), "text_3"),
        ):
            painter.setFont(font)
            painter.setPen(QColor(palette[ink]))
            painter.drawText(QRect(beside, y, self.card.right() - PAD - beside, high), Qt.AlignVCenter, text)
        self._paint_hint(painter)

        painter.setFont(text_font(FONT_BODY))
        painter.setPen(QColor(palette["text_2"]))
        status = self.status_rect()
        said = painter.fontMetrics().elidedText(self.status_text(), Qt.ElideRight, status.width())
        painter.drawText(status, Qt.AlignVCenter, said)
        self._paint_bar(painter)

    def _paint_hint(self, painter):
        """Why the start waits and what can be done about it, small and wrapped."""
        hint = self.hint_text()
        if not hint:
            return
        font, room, fits = self.hint_layout()
        painter.save()
        painter.setClipRect(room)
        painter.setFont(font)
        painter.setPen(QColor(theme_manager.palette["text_3"]))
        painter.drawText(room, Qt.TextWordWrap | (Qt.AlignBottom if fits else Qt.AlignTop), self._whole_paths(hint))
        painter.restore()

    def _paint_bar(self, painter):
        palette, bar = theme_manager.palette, QRectF(self.bar_rect())
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(palette["fill_press"]))
        painter.drawRoundedRect(bar, BAR / 2, BAR / 2)
        full = QRectF(bar)
        full.setWidth(bar.width() * self.progress / 100)
        if full.width() > 1:
            painter.setBrush(QColor(palette["accent_text"]))
            painter.drawRoundedRect(full, BAR / 2, BAR / 2)
        # Waiting, the bar stands still: a glint runs along it, to show that the start
        # has not hung (the time it takes does too, where nothing is to move)
        if self._wait_reason and not reduce_motion():
            at = (time.monotonic() - self._wait_since) % GLINT_S / GLINT_S
            wide = bar.width() * 0.22
            left = bar.left() - wide + (bar.width() + wide) * at
            glint = QLinearGradient(left, 0, left + wide, 0)
            for place, strength in ((0, 0), (0.5, 200), (1, 0)):
                ink = QColor(palette["text"])
                ink.setAlpha(strength)
                glint.setColorAt(place, ink)
            painter.setClipRect(bar)
            painter.fillRect(QRectF(left, bar.top(), wide, BAR), glint)
