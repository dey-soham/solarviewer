"""
The busy pill, and the small process that keeps it moving.

A Qt window paints on its GUI thread, so when that thread is busy (a
Matplotlib draw, building a window) every spinner in it stops, and no other
thread may paint a widget. This file also runs as a process of its own: its
one window sits over the application's, drawn exactly like the pill the
application draws for itself, and takes over while the application cannot
paint. ``ui.activity`` starts it and tells it what is going on down a pipe;
the application's heartbeat stopping is what tells it to step in, so a stall
nobody announced gets a pill too.

The painting here is shared by both sides, so the hand-over does not show.
This file imports nothing but PyQt5: the package's own imports are far too
heavy for a process that has to be up in a moment.
"""

import json
import math
import os
import select
import signal
import sys
import time

from PyQt5.QtCore import QRect, QRectF, Qt, QTimer
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen, QWindow

TURN_S = 1.4  # one turn of a spinner's arc

PILL_HEIGHT = 36
PILL_MARGIN = 12  # inside the pill, left and right
PILL_RING = 16  # its spinner's diameter
PILL_GAP = 8  # between the spinner and the text
PILL_APART = 12  # between what is done, how far it is, and Stop
PILL_ABOVE_BOTTOM = 56  # clear of a status bar
PILL_ABOVE_LABELS = 72  # over an image: clear of the labels along its foot
PILL_ABOVE_NOTICE = 8
PILL_MIN_WIDTH = 120
PILL_MAX_WIDTH = 560
PILL_BESIDE = 24  # least room kept at each side of the window
STOP = "Stop"  # the word on its button, which is
STOP_HEIGHT = 24
STOP_MARGIN = 10  # inside it, left and right

SHOW_AFTER_S = 0.2  # work shorter than this shows nothing
HEARTBEAT_S = 0.1  # how often the application says it is alive
STALL_S = 0.3  # no heartbeat for this long: it is not painting
WATCHDOG_S = 0.8  # how long an unannounced stall goes before a pill shows
STEADY_S = 0.3  # heartbeats this regular for this long: it paints again
HOLD_S = 0.25  # a pill stays up at least this long, so that it never flashes
FADE_S = 0.1

TELLS_AFTER_S = 2.0  # how long some work is watched before how long it takes still is said

DEFAULT_COLOURS = {
    "ground": "#25272d",
    "line": "#2f3238",
    "text": "#eceef1",
    "text_2": "#b6bac4",
    "accent": "#aea4ff",
    "track": "#353941",
    "button": "#353941",
}


def spin_now():
    """How far through its turn a spinner is, from the clock: so that every
    spinner agrees, and one that was held up carries on from the right place."""
    return (time.monotonic() / TURN_S) % 1.0


def paint_ring(painter, rect, spin, accent, track, width):
    """A slim ring in ``rect``, an arc of the accent running round it, its
    length breathing as it goes."""
    painter.setBrush(Qt.NoBrush)
    painter.setPen(QPen(track, width, Qt.SolidLine, Qt.RoundCap))
    painter.drawEllipse(rect)
    # Qt arcs: degrees from 3 o'clock, anticlockwise, in sixteenths
    head = -spin * 360
    span = 50 + 130 * (0.5 - 0.5 * math.cos(spin * 2 * math.pi * 2))
    painter.setPen(QPen(accent, width, Qt.SolidLine, Qt.RoundCap))
    painter.drawArc(rect, int(head * 16), int(-span * 16))


def pill_count(done, total):
    """How far some work is, in words."""
    return f"{min(done or 0, total):,} of {total:,}" if total else ""


def pill_text(label, done=None, total=None, left=""):
    """All that a pill says."""
    return "  ".join(filter(None, (label, " · ".join(filter(None, (pill_count(done, total), left))))))


class Pace:
    """How fast some work goes, and so how long it still takes."""

    def __init__(self):
        self._first = self._last = None  # when it was how far

    def note(self, done, now):
        """It is at ``done`` now."""
        if self._first is None or done < self._last[1]:
            self._first = self._last = now, done  # (it begins, or begins again)
        elif done != self._last[1]:
            self._last = now, done

    def left(self, total, now):
        """About how long it takes to ``total``, in words. "" for as long as
        there is little to go by, and once it is there."""
        if self._first is None or not total:
            return ""
        (began, start), (when, done) = self._first, self._last
        if when - began < TELLS_AFTER_S or done >= total:
            return ""
        return in_words((when - began) / (done - start) * (total - done) - (now - when))


def in_words(seconds):
    """``seconds`` still to wait, as roughly as they are known."""
    if seconds < 5:
        return "a few seconds left"
    if seconds <= 55:
        return f"about {math.ceil(seconds / 5) * 5} s left"
    minutes = round(seconds / 60)
    if minutes < 60:
        return f"about {minutes} min left"
    hours, minutes = divmod(round(minutes / 10) * 10, 60)
    return f"about {hours} h {f'{minutes} min ' if minutes else ''}left"


def stop_width(font):
    """How wide the button is that stops the work."""
    return QFontMetrics(font).horizontalAdvance(STOP) + 1 + 2 * STOP_MARGIN


def pill_width(text, font, stops=False):
    """How wide the pill is that says the whole of ``text``; ``stops``: with its button."""
    wide = (
        QFontMetrics(font).horizontalAdvance(text) + 3  # (it rounds down, as for each of its parts: one would be shortened)
        + 2 * PILL_MARGIN
        + PILL_RING
        + PILL_GAP
    )
    if stops:
        wide += PILL_APART + stop_width(font) - (PILL_MARGIN - (PILL_HEIGHT - STOP_HEIGHT) // 2)
    return wide


def pill_rect(window, text, font, above=PILL_ABOVE_BOTTOM, stops=False):
    """Where the pill saying ``text`` goes in a window (or a part of one) of
    size ``window`` (width, height): in the middle, and ``above`` its foot.
    ``stops``: with its button."""
    room = max(PILL_MIN_WIDTH, min(PILL_MAX_WIDTH, window[0] - 2 * PILL_BESIDE))
    width = max(PILL_MIN_WIDTH, min(room, pill_width(text, font, stops)))
    return QRect(
        (window[0] - width) // 2,
        max(0, window[1] - PILL_HEIGHT - above),
        width,
        PILL_HEIGHT,
    )


def stop_rect(width, font):
    """Where the button is on a pill of ``width``: as far from its end as from
    its edge above and below."""
    beside = (PILL_HEIGHT - STOP_HEIGHT) // 2
    wide = stop_width(font)
    return QRect(width - beside - wide, beside, wide, STOP_HEIGHT)


class PillWords:
    """What a pill says, and the room that takes: the same in the application
    as in the process that draws it meanwhile."""

    def __init__(self):
        self.label = self.far = self._count = ""
        self.fraction = None
        self.stops = False  # whether its button is there
        self._widest = ""  # (the figures change, and the pill stays where it is)

    def say(self, label, done=None, total=None, left="", stops=False):
        if label != self.label:
            self._widest = ""
        self.label, self.stops = label, stops
        self.far, self._count = pill_text("", done, total, left), pill_text("", done, total)
        self.fraction = (done or 0) / total if total else None
        self._widest = max(self._widest, pill_text("", total, total, left), key=len)

    @property
    def text(self):
        return "  ".join(filter(None, (self.label, self.far)))

    @property
    def _longest(self):
        return "  ".join(filter(None, (self.label, self._widest)))

    def place(self, room, font, above):
        """Where the pill goes in ``room``, a (width, height): see pill_rect."""
        return pill_rect(room, self._longest, font, above, self.stops)

    def paint(self, painter, width, font, colours, stop, opacity):
        """(In a narrow place how long it still takes is left out before what goes on is shortened.)"""
        far = self.far if pill_width(self._longest, font, self.stops) <= width else self._count
        paint_pill(painter, width, self.label, far, font, spin_now(), colours, self.fraction, stop, opacity)


def paint_pill(painter, width, label, far, font, spin, colours, fraction=None, stop="", opacity=1.0):
    """A pill of ``width`` at (0, 0): spinner, ``label``, how ``far`` it is,
    and along its foot a line ``fraction`` of the way across (if that is
    known). ``stop``: "" without a button, "drawn" with one, "room" with the
    place for the application's own, which can be pressed."""
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setOpacity(opacity)
    body = QRectF(0.5, 0.5, width - 1, PILL_HEIGHT - 1)
    radius = body.height() / 2
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(colours["ground"]))
    painter.drawRoundedRect(body, radius, radius)
    if fraction is not None:
        # Cut off by the round ends, as the pill itself
        shape = QPainterPath()
        shape.addRoundedRect(body, radius, radius)
        painter.save()
        painter.setClipPath(shape)
        foot = QRectF(0, PILL_HEIGHT - 3, width, 3)
        painter.fillRect(foot, QColor(colours["track"]))
        foot.setWidth(width * min(max(fraction, 0.0), 1.0))
        painter.fillRect(foot, QColor(colours["accent"]))
        painter.restore()
    painter.setPen(QPen(QColor(colours["line"]), 1))
    painter.setBrush(Qt.NoBrush)
    painter.drawRoundedRect(body, radius, radius)

    ring = QRectF(PILL_MARGIN, (PILL_HEIGHT - PILL_RING) / 2, PILL_RING, PILL_RING).adjusted(1, 1, -1, -1)
    paint_ring(painter, ring, spin, QColor(colours["accent"]), QColor(colours["track"]), 2)

    metrics = QFontMetrics(font)
    painter.setFont(font)
    end = width - PILL_MARGIN
    if stop:
        button = stop_rect(width, font)
        if stop == "drawn":
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(colours["button"]))
            painter.drawRoundedRect(QRectF(button), STOP_HEIGHT / 2, STOP_HEIGHT / 2)
            painter.setPen(QColor(colours["text"]))
            painter.drawText(button, Qt.AlignCenter, STOP)
        end = button.x() - PILL_APART
    left = PILL_MARGIN + PILL_RING + PILL_GAP
    if far:
        wide = metrics.horizontalAdvance(far) + 1
        painter.setPen(QColor(colours["text_2"]))
        painter.drawText(QRect(end - wide, 0, wide, PILL_HEIGHT), Qt.AlignVCenter | Qt.AlignRight, far)
        end -= wide + metrics.horizontalAdvance("  ")
    painter.setPen(QColor(colours["text"]))
    shown = metrics.elidedText(label, Qt.ElideMiddle, end - left)
    painter.drawText(QRect(left, 0, end - left, PILL_HEIGHT), Qt.AlignVCenter | Qt.AlignLeft, shown)


class Monitor:
    """What the application has said, and from that what to show: no Qt, so
    that the decision can be tested on its own."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.activities = {}  # id -> {"label", "done", "total", "begun", "pace", "stops"}
        self.anchor = None  # {"wid", "geometry", "active"}: its current window
        self.hint = None  # what the application last said it was doing
        self.last_pulse = None
        self.steady_since = None
        self.shown_at = None

    def handle(self, message):
        """Take in one message from the application."""
        kind = message.get("t")
        now = self.clock()
        if kind == "pulse":
            if self.last_pulse is None or now - self.last_pulse > STALL_S:
                self.steady_since = now
            self.last_pulse = now
            self.anchor = message.get("anchor")
        elif kind == "begin":
            self.activities[message["id"]] = {
                "label": message["label"],
                "done": None,
                "total": None,
                "begun": now,
                "pace": Pace(),
                "stops": message.get("stops", False),
            }
            if message.get("anchor"):
                self.anchor = message["anchor"]
        elif kind == "update":
            activity = self.activities.get(message["id"])
            if activity is not None:
                for key in ("label", "done", "total", "stops"):
                    if message.get(key) is not None:
                        activity[key] = message[key]
                if message.get("done") is not None:
                    activity["pace"].note(message["done"], now)
        elif kind == "end":
            self.activities.pop(message["id"], None)
        elif kind == "hint":
            self.hint = message.get("text")

    def wanted(self):
        """The activity to show (a dict with a ``label``), or None."""
        if self.last_pulse is None or self.anchor is None:
            return None
        now = self.clock()
        gap = now - self.last_pulse
        if gap <= STALL_S:
            return None
        if self.activities:
            running = list(self.activities.values())
            latest = running[-1]
            if now - latest["begun"] < SHOW_AFTER_S:
                return None
            if not latest["total"]:
                # A step of a batch: the count of the batch stays in view
                for outer in reversed(running):
                    if outer["total"]:
                        return dict(latest, **{key: outer[key] for key in ("done", "total", "pace")})
            return latest
        if gap >= WATCHDOG_S and self.anchor.get("active"):
            return {"label": self.hint or "Working…"}
        return None

    def may_hide(self):
        """Whether a pill now showing can go: the application paints again
        (and has been painting steadily, if it is still at something, so that
        work that only sometimes lets it paint does not make the pill blink)."""
        now = self.clock()
        if self.shown_at is not None and now - self.shown_at < HOLD_S:
            return False
        if self.last_pulse is None or now - self.last_pulse > STALL_S:
            return False
        if not self.activities:
            return True
        return self.steady_since is not None and now - self.steady_since >= STEADY_S


def _main():
    from PyQt5.QtWidgets import QApplication, QWidget

    # Same scaling as the application (its QT_SCALE_FACTOR is passed in the environment)
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    policy = getattr(Qt, "HighDpiScaleFactorRoundingPolicy", None)
    if policy is not None:
        QApplication.setHighDpiScaleFactorRoundingPolicy(policy.PassThrough)
    app = QApplication(sys.argv[:1])
    app.setQuitOnLastWindowClosed(False)

    class Hud(QWidget):
        def __init__(self):
            super().__init__(
                None,
                Qt.Tool
                | Qt.FramelessWindowHint
                | Qt.WindowDoesNotAcceptFocus
                | Qt.WindowTransparentForInput,
            )
            self.setAttribute(Qt.WA_TranslucentBackground)
            self.setAttribute(Qt.WA_ShowWithoutActivating)
            self.colours = dict(DEFAULT_COLOURS)
            self.pill_font = QFont()
            self.words = PillWords()
            self.foreign = None

        def present(self, monitor, activity):
            done, total, pace = (activity.get(key) for key in ("done", "total", "pace"))
            left = pace.left(total, monitor.clock()) if pace is not None else ""
            self.words.say(activity["label"], done, total, left, activity.get("stops", False))
            x, y, width, height = monitor.anchor["geometry"]
            place = self.words.place((width, height), self.pill_font, monitor.anchor.get("above", PILL_ABOVE_BOTTOM))
            self.setGeometry(x + place.x(), y + place.y(), place.width(), place.height())
            if not self.isVisible():
                self._follow(monitor.anchor.get("wid"))
                monitor.shown_at = monitor.clock()
                self.show()
                self.raise_()
            self.update()

        def _follow(self, wid):
            """Stay with the application's window, not over everything."""
            if not wid:
                return
            self.winId()
            self.foreign = QWindow.fromWinId(wid)
            self.windowHandle().setTransientParent(self.foreign)

        def paintEvent(self, _event):
            shown = time.monotonic() - (monitor.shown_at or 0)
            painter = QPainter(self)
            stop = "drawn" if self.words.stops else ""
            self.words.paint(painter, self.width(), self.pill_font, self.colours, stop, min(shown / FADE_S, 1.0))
            painter.end()

    hud = Hud()
    monitor = Monitor()
    pending = bytearray()

    def read_messages():
        """Everything waiting in the pipe. False once the application has
        gone: this process has no reason to outlive it."""
        while select.select([0], [], [], 0)[0]:
            chunk = os.read(0, 65536)
            if not chunk:
                return False
            pending.extend(chunk)
        while True:
            end = pending.find(b"\n")
            if end < 0:
                return True
            line = bytes(pending[:end])
            del pending[: end + 1]
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if message.get("t") == "style":
                hud.colours.update(message.get("colours") or {})
                if message.get("font"):
                    hud.pill_font.fromString(message["font"])
            else:
                monitor.handle(message)

    application = os.getppid()

    def tick():
        # A child of the application can hold the pipe open after it has gone
        if not read_messages() or os.getppid() != application:
            app.quit()
            return
        activity = monitor.wanted()
        if activity is not None:
            hud.present(monitor, activity)
        elif hud.isVisible() and monitor.may_hide():
            hud.hide()
        ticker.setInterval(16 if hud.isVisible() else 50)

    ticker = QTimer()
    ticker.timeout.connect(tick)
    ticker.start(50)
    sys.exit(app.exec_())


if __name__ == "__main__":
    # Run as a script, this folder heads the import path: its modules are the
    # package's, and must not stand in for anything PyQt5 imports
    sys.path.pop(0)
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # Ctrl+C is for the application
    _main()
