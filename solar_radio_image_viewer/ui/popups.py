"""
What pops up over a page, in one dress for the whole application: a round card
with a soft shadow, which fades in. The menus (of the menu bar, of a button, of a
right click) and the lists of drop-down boxes are drawn here; the tooltips in
``ui.tooltips`` and the cards of ``ui.card`` take the ground and the shadow.

Qt makes most of them itself, a right click in a line to type in as much as the
list of a QComboBox. So nothing is dressed where it is made. The application's
style is told of every widget once, before it is first seen, and that is where
they are taken in hand: :func:`start_popups` gives the application that style,
which is Qt's Fusion in everything else.

The shadow is not part of the popup's window. It lies on the windows under it
(:class:`Shade`), as a widget that no click ever meets. In the popup's own window
it would need a clear margin all round, which takes the clicks that are meant
for what is beside the popup, keeps the menu bar from opening the next menu as
the mouse moves along it, and shifts every place that Qt works out.
"""

import ctypes
import math
from functools import lru_cache

from PyQt5 import sip
from PyQt5.QtCore import QEasingCurve, QEvent, QObject, QPoint, QPointF, QRect, QRectF, QSize, Qt, QVariantAnimation
from PyQt5.QtGui import QColor, QCursor, QIcon, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PyQt5.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QApplication,
    QDialog,
    QFrame,
    QLabel,
    QListView,
    QMainWindow,
    QMenu,
    QMenuBar,
    QPlainTextEdit,
    QProxyStyle,
    QSlider,
    QStyle,
    QStyleOptionMenuItem,
    QTextEdit,
    QWidget,
)

from . import geometry, tooltips
from .controls import SliderClicks, SplitButton
from .focus_ring import keys_in_use
from .free_dialogs import watch_window
from .item_delegates import HEADING, MARK, ROW, RULE, ListRows, draw_mark, small_ink, width_of
from .qt_exit import before_qt_exit
from .styles import FONT_CAPTION, RADIUS_LG, RADIUS_S, SPACE_L, SPACE_S, SPACE_XS, reduce_motion, text_font, theme_manager

FADE_MS = 100
RISE, RISE_MS = 4, 160  # a card comes up by so many pixels as well, and takes a little longer
INSET = 5  # pixels from the edge of a menu or a list to its rows: the line, and 4 free
ROWS = 14  # that a list shows at once, unless its box says how many
LEAST_WIDTH = 160  # of a menu
DROP, BLUR = 8, 28  # the shadow: so far below its card, and so soft


# ------------------------------------------------------------- ground and shadow


def see_through():
    """Whether a window can be clear at its corners: everywhere but on an X
    screen where no program puts the windows together (a remote desktop that
    has none)."""
    return QApplication.platformName() != "xcb" or _windows_are_blended()


@lru_cache(maxsize=1)
def _windows_are_blended():
    """Whether a program puts the windows of the X screen together: it owns the
    selection called so. (Qt can tell, but PyQt5 does not hand that on.) Asked once, over a
    connection of its own; where that cannot be had, no, which looks right everywhere."""
    try:
        x = ctypes.CDLL("libX11.so.6")
    except OSError:
        return False
    x.XOpenDisplay.restype, x.XOpenDisplay.argtypes = ctypes.c_void_p, [ctypes.c_char_p]
    x.XDefaultScreen.argtypes = x.XCloseDisplay.argtypes = [ctypes.c_void_p]
    x.XInternAtom.restype, x.XInternAtom.argtypes = ctypes.c_ulong, [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
    x.XGetSelectionOwner.restype, x.XGetSelectionOwner.argtypes = ctypes.c_ulong, [ctypes.c_void_p, ctypes.c_ulong]
    display = x.XOpenDisplay(None)
    if not display:
        return False
    try:
        called = x.XInternAtom(display, b"_NET_WM_CM_S%d" % x.XDefaultScreen(display), False)
        return bool(x.XGetSelectionOwner(display, called))
    finally:
        x.XCloseDisplay(display)


def paint_card(painter, card, round_corners=True):
    """The ground of a popup in the QRectF ``card``, with its line."""
    palette = theme_manager.palette
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(QPen(QColor(palette["line"]), 1))
    painter.setBrush(QColor(palette["overlay"]))
    radius = RADIUS_LG if round_corners else 0
    painter.drawRoundedRect(QRectF(card).adjusted(0.5, 0.5, -0.5, -0.5), radius - 0.5, radius - 0.5)


@lru_cache(maxsize=6)  # (of those that are open at once: at twice the pixels one takes up to 5 MB)
def _shadow(width, height, ratio, tint):
    """The shadow of a card ``width`` by ``height`` as a picture, BLUR pixels
    larger than the card on every side. (A shadow this soft does not show that
    the corners are round: it is one curve across times one down. Qt multiplies
    them: numpy, which the splash screen would wait for, is not needed for it.)"""
    soft = BLUR / 2 * math.sqrt(2)

    def curve(length, end):
        """How strong it is along ``length``, as a gradient to the point ``end``."""

        def seen(at):
            return 0.5 * (math.erf(at / soft) - math.erf((at - length) / soft))

        gradient, edge = QLinearGradient(QPointF(0, 0), end), seen(-BLUR)  # (it ends at nothing)
        for at in range(-BLUR, min(2 * BLUR, length + BLUR) + 1, 2):
            strength = QColor.fromRgbF(0, 0, 0, max(0.0, (seen(at) - edge) / (1 - edge)))
            for place in (at, length - at):  # (the same from both ends)
                gradient.setColorAt((place + BLUR) / (length + 2 * BLUR), strength)
        return gradient

    wide, high = (round((length + 2 * BLUR) * ratio) for length in (width, height))
    image = QImage(wide, high, QImage.Format_ARGB32_Premultiplied)
    red, green, blue, strength = tint
    image.fill(QColor(int(red), int(green), int(blue), round(255 * strength)))
    painter = QPainter(image)
    painter.setCompositionMode(QPainter.CompositionMode_DestinationIn)
    painter.fillRect(image.rect(), curve(width, QPointF(wide, 0)))
    painter.fillRect(image.rect(), curve(height, QPointF(0, high)))
    painter.end()
    pixmap = QPixmap.fromImage(image)
    pixmap.setDevicePixelRatio(ratio)
    return pixmap


def paint_shadow(painter, card):
    """The shadow of a card that lies at the QRect ``card``, all round it."""
    tint = tuple(float(part) for part in theme_manager.palette["shadow"][5:-1].split(","))
    pixmap = _shadow(card.width(), card.height(), painter.device().devicePixelRatioF(), tint)
    painter.drawPixmap(QPoint(card.x() - BLUR, card.y() - BLUR + DROP), pixmap)


class Shade(QWidget):
    """The shadow of a popup on a window under it."""

    def __init__(self, window):
        super().__init__(window)
        self.setObjectName("Shade")
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.NoFocus)
        self._card = QRect()  # where the popup is, in the coordinates of the window
        self.seen = 1.0
        self.lower = 0.0  # pixels that a card has still to rise

    def lie_under(self, card):
        """Lie round ``card``, where the popup is on the screen."""
        window = self.parentWidget()
        self._card = QRect(window.mapFromGlobal(card.topLeft()), card.size())
        self.setGeometry(self._card.adjusted(-BLUR, DROP - BLUR, BLUR, DROP + BLUR) & window.rect())
        self.raise_()
        self.setVisible(not self.geometry().isEmpty())
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setOpacity(self.seen)
        window = self.parentWidget()
        painter.translate(-self.x(), self.lower - self.y())
        if window.windowType() == Qt.Popup:  # (a card itself, round and clear at its corners)
            shape = QPainterPath()
            shape.addRoundedRect(QRectF(window.rect()), RADIUS_LG, RADIUS_LG)
            painter.setClipPath(shape)
        paint_shadow(painter, self._card)
        painter.end()


class _Open:
    """A popup that is open: how much of it is seen yet, where it came up, its
    shades, and for a tooltip the ``card`` that is painted in it."""

    def __init__(self, popup, card=None):
        self.popup, self.card, self.at, self.shades, self.seen = popup, card, popup.pos(), [], 1.0


class Popups(QObject):
    """Follows the popups of the application that are open: lays the shadow of
    each on the windows under it, and has it fade in."""

    def __init__(self, app):
        super().__init__(app)
        self.setObjectName("Popups")
        self._open = {}  # by their addresses: Qt hands us most of them, and not always as the same object
        self._coming = None  # the _Open that fades in
        self._placing = False  # a tooltip is being laid out
        self._fade = QVariantAnimation(self)
        self._fade.setDuration(FADE_MS)
        self._fade.setEasingCurve(QEasingCurve.OutCubic)
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.valueChanged.connect(self._show_more)
        before_qt_exit(self._fade.stop)

    def dress(self, popup):
        """Take ``popup`` in hand, before its window is made. (Not by
        setWindowFlags: that gives it a parent and a style anew, while the style
        sheet is busy with it.)"""
        if not popup.testAttribute(Qt.WA_WState_Created):
            flags = popup.windowFlags() | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint
            # (the mouse goes through a tooltip, which goes when it leaves the control)
            popup.overrideWindowFlags(flags | Qt.WindowTransparentForInput if _is_tip(popup) else flags)
            popup.setAttribute(Qt.WA_TranslucentBackground, see_through())
        popup.installEventFilter(self)

    def seen(self, popup):
        """How much of ``popup`` is seen, up to 1, as it fades in."""
        found = self._open.get(sip.unwrapinstance(popup))
        return 1.0 if found is None else found.seen

    def is_open(self, popup):
        return sip.unwrapinstance(popup) in self._open

    def eventFilter(self, popup, event):
        kind = event.type()
        if kind == QEvent.Show:
            self._opened(popup)
        elif kind == QEvent.Hide:
            self._closed(popup)
        elif kind in (QEvent.Move, QEvent.Resize):
            self._moved(popup, kind == QEvent.Move)
        elif kind == QEvent.Paint and (_is_list(popup) or _is_tip(popup)):
            return self._paint(popup)
        return False

    def _paint(self, popup):
        """The ground of a list or a tooltip, and what a tooltip says. (A menu is
        drawn by its style, a card paints itself.)"""
        found = self._open.get(sip.unwrapinstance(popup))
        if found is None:
            return False
        if found.card is not None and found.card.text != popup.text():  # (another one of the same size)
            found.card = self._lay_out(popup)
        painter = QPainter(popup)
        painter.setOpacity(found.seen)
        paint_card(painter, popup.rect(), popup.testAttribute(Qt.WA_TranslucentBackground))
        if found.card is not None:
            found.card.paint(painter, QRectF(popup.rect()))
        painter.end()
        return True

    def _moved(self, popup, to_another_place):
        found = self._open.get(sip.unwrapinstance(popup))
        if found is None or self._placing:
            return
        if found.card is not None:  # (Qt has put the tooltip of the next control in the same window)
            found.card = self._lay_out(popup)
            if to_another_place and popup.pos() != found.at and geometry.on_wayland():  # (it stays there where it came up)
                popup.hide()
                popup.show()
                return
            popup.update()
        for shade in found.shades:
            if not sip.isdeleted(shade):
                shade.lie_under(popup.geometry())

    def _lay_out(self, tip):
        self._placing = True
        try:
            return tooltips.lay_out(tip)
        finally:
            self._placing = False

    def _opened(self, popup):
        self._closed(popup)
        _belong(popup)
        if not _is_tip(popup):
            self._put_tips_away()
        if isinstance(popup, QMenu):
            _stand_apart(popup)
        elif _is_list(popup):
            _place_list(popup)
        opened = _Open(popup, self._lay_out(popup) if _is_tip(popup) else None)
        opened.shades = [Shade(window) for window in self._windows_under(popup)]
        self._open[sip.unwrapinstance(popup)] = opened
        for shade in opened.shades:
            shade.lie_under(popup.geometry())
        self._fade.stop()
        self._show_more(1.0)  # (the one before is all there)
        self._coming = None
        if reduce_motion() or not popup.testAttribute(Qt.WA_TranslucentBackground):
            return
        self._coming = opened
        self._show_more(0.0)
        self._fade.setDuration(RISE_MS if hasattr(popup, "come") else FADE_MS)
        self._fade.start()

    def _put_tips_away(self):
        """A tooltip goes as something else comes up, and before it does: on Wayland Qt 5
        takes everything off the screen that came up after the one that goes."""
        for found in list(self._open.values()):
            if found.card is not None and not sip.isdeleted(found.popup):
                found.popup.hide()

    def _closed(self, popup):
        found = self._open.pop(sip.unwrapinstance(popup), None)
        if found is None:
            return
        if self._coming is found:
            self._fade.stop()
            self._coming = None
        for shade in found.shades:
            if not sip.isdeleted(shade):
                shade.hide()
                shade.deleteLater()

    def _show_more(self, seen):
        found = self._coming
        if found is None or sip.isdeleted(found.popup):
            return
        found.seen, popup = seen, found.popup
        card = hasattr(popup, "come")  # (ui.card.Popover)
        for shade in found.shades:
            if not sip.isdeleted(shade):
                shade.seen, shade.lower = seen, RISE * (1 - seen) if card else 0.0
                shade.update()
        if card:
            popup.come(seen)
            return
        if _is_list(popup):
            view = popup.findChild(QAbstractItemView)
            if isinstance(view.itemDelegate(), ListRows):
                view.itemDelegate().shown = seen
                view.viewport().update()
        popup.update()

    def _windows_under(self, popup):
        """The windows of ours that the shadow of ``popup`` falls on: the one it
        came out of, and the popups that are open under it."""
        under = []
        for found in self._open.values():
            other = found.popup
            if not sip.isdeleted(other) and other.isVisible() and other.windowType() == Qt.Popup:
                under.append(other)
        window = popup.parentWidget()
        while window is not None:
            window = window.window()
            if window.windowType() != Qt.Popup:
                break
            window = window.parentWidget()
        window = window or QApplication.activeWindow()
        if window is not None and window.isVisible() and window not in under:
            under.insert(0, window)
        return under


def popups():
    """The application's :class:`Popups`, made as the first asks for them."""
    app = QApplication.instance()
    return app.findChild(Popups, "Popups", Qt.FindDirectChildrenOnly) or Popups(app)


# (two classes that Qt keeps to itself)
def _is_list(widget):
    """Whether ``widget`` is the window that the list of a QComboBox drops down in."""
    return widget.metaObject().className() == "QComboBoxPrivateContainer"


def _is_tip(widget):
    """Whether ``widget`` is the window that Qt shows tooltips in."""
    return widget.metaObject().className() == "QTipLabel"


# ------------------------------------------------------------- the lists


def _dress_list(container):
    """The rows and the inset of the list that drops down in ``container``."""
    box, view = container.parentWidget(), container.findChild(QAbstractItemView)
    if view is None:
        return
    if view.itemDelegate().metaObject().className() in ("QComboBoxDelegate", "QComboMenuDelegate"):  # (Qt's own)
        box.setItemDelegate(ListRows(box))
    container.setFrameShape(QFrame.NoFrame)
    container.layout().setContentsMargins(INSET, INSET, INSET, INSET)


def _place_list(container):
    """Below its box, a little apart, or above where there is more room: as wide
    as the box, or as its longest entry if that needs more, and as high as its
    rows, up to as many as it is to show."""
    box, view = container.parentWidget(), container.findChild(QAbstractItemView)
    delegate, model = view.itemDelegate(), box.model()
    if isinstance(delegate, ListRows):
        delegate.measure(model)
        view.doItemsLayout()
    column = box.modelColumn()
    hidden = view.isRowHidden if isinstance(view, QListView) else lambda row: False
    heights = [view.sizeHintForRow(row) for row in range(box.count()) if not hidden(row)]
    rows = min(len(heights), box.maxVisibleItems() if box.maxVisibleItems() != 10 else ROWS)  # (10 is Qt's own)
    height = sum(heights[:rows]) + 2 * INSET
    width = max(view.sizeHintForColumn(column), view.minimumWidth()) + 2 * INSET
    if rows < len(heights):
        width += view.verticalScrollBar().sizeHint().width()
    at = box.mapToGlobal(QPoint(0, 0))
    room = geometry.room_round(box)
    if width <= box.width() + SPACE_XS:  # (not wider by a hair: the rows have that much to spare)
        width = box.width()
    width = min(width, room.width())
    x = geometry.edge_along(QRect(at, box.size()), width, box.window().geometry())
    x = max(min(x, room.right() + 1 - width), room.left())
    below, above = at.y() + box.height() + SPACE_XS, at.y() - SPACE_XS
    space_below, space_above = room.bottom() + 1 - below, above - room.top()
    if height <= space_below or space_below >= space_above:
        height = min(height, space_below)
        y = below
    else:
        height = min(height, space_above)
        y = above - height
    container.setGeometry(x, y, width, height)
    container.layout().activate()
    view.scrollTo(view.currentIndex(), QAbstractItemView.PositionAtCenter)


# ------------------------------------------------------------- the menus


def note(action, words):
    """Say in a few ``words``, small beside its name, what the ``action`` of a
    menu is for."""
    action.setProperty("note", words)


def _belong(popup):
    """Tell the desktop which window the ``popup`` came out of, where Qt does not: one
    without a parent is of the window in front, and a tooltip of that of its control (Qt
    makes it for one, and shows it for the next). Wayland knows no popup that belongs to
    none: it becomes a window of its own, wherever the desktop has room for one."""
    own, is_tip = popup.windowHandle(), _is_tip(popup)
    of = tooltips.control_of(popup) if is_tip else popup.parentWidget()
    if own is None or of is not None and own.transientParent() is not None and not is_tip:
        return
    window = of.window() if of is not None else QApplication.activePopupWidget() or QApplication.activeWindow()
    if window is not None and window is not popup:
        own.setTransientParent(window.windowHandle())


def _source_of(menu):
    """What the ``menu`` came out of: another menu, the menu bar, a button. None
    if there is no such thing."""
    for source in menu.menuAction().associatedWidgets():
        if source.isVisible() and isinstance(source, (QMenu, QMenuBar, QAbstractButton)):
            return source
    # (one that a page fills anew each time is only told where to come up: at the foot of a button)
    above, pointed_at = (_widget_at(place, menu) for place in (menu.pos() + QPoint(1, -SPACE_S), QCursor.pos()))
    return next((one for one in (menu.parentWidget(), above, pointed_at) if isinstance(one, QAbstractButton)), None)


def _widget_at(place, menu):
    """The widget at ``place``. On Wayland, where Qt takes every window to be at one
    place, that of the window which the ``menu`` belongs to."""
    if not geometry.on_wayland() or menu.parentWidget() is None:
        return QApplication.widgetAt(place)
    window = menu.parentWidget().window()
    return window.childAt(window.mapFromGlobal(place))


def _part_of(source, menu):
    """Of what the ``menu`` came out of, the word of the menu bar, or the whole button."""
    if isinstance(source.parentWidget(), SplitButton):  # (its arrow opens it for both halves)
        source = source.parentWidget()
    place = source.actionGeometry(menu.menuAction()) if isinstance(source, QMenuBar) else source.rect()
    place.moveTopLeft(source.mapToGlobal(place.topLeft()))
    return place


def _held(menu):
    """Whether Qt has put the ``menu`` at the very edge of a screen, to keep it there."""
    screen, place = geometry.screen_round(menu.geometry().center()), menu.geometry()
    return (
        place.left() == screen.left() or place.right() == screen.right()
        or place.top() == screen.top() or place.bottom() == screen.bottom()
    )


def _let_go(menu):
    """A ``menu`` that Qt holds at the edge of a screen, on Wayland, where that may be
    another one than its window is on (geometry.room_round): it is put where it came
    out of, and if nothing is known of that, at the pointer."""
    wide, high = menu.width(), menu.height()
    source = None if QApplication.mouseButtons() & Qt.RightButton else _source_of(menu)
    has_keys = QApplication.focusWidget() if keys_in_use() else None
    if source is None and isinstance(has_keys, QAbstractButton):
        source = has_keys
    room = geometry.room_round(source or menu.parentWidget() or QApplication.activeWindow() or menu)
    if isinstance(source, QMenu):
        # (its first entry in line with the one that it is of, as Qt has it)
        x, y = source.x() + source.width() + 1, source.y() + source.actionGeometry(menu.menuAction()).top() - INSET
        if x + wide > room.right() + 1:
            x = source.x() - 1 - wide
    elif source is not None:
        place = _part_of(source, menu)
        x, y, above = place.left(), place.bottom() + 1 + SPACE_XS, place.top() - SPACE_XS - high
        if 0 < menu.x() - place.right() <= 2 * SPACE_S:  # (beside it, as those of the tools)
            x, y, above = menu.x(), place.top(), place.bottom() + 1 - high
        elif not isinstance(source, QMenuBar):
            x = geometry.edge_along(place, wide, geometry.window_under(source).geometry())
        if y + high > room.bottom() + 1 and above >= room.top():
            y = above
    elif has_keys is not None:  # (it was told a place of its own)
        x, y = menu.x(), menu.y()
    else:
        x, y = QCursor.pos().x(), QCursor.pos().y()
        if y + high > room.bottom() + 1 and y - high >= room.top():
            y -= high
    menu.move(max(min(x, room.right() + 1 - wide), room.left()), max(min(y, room.bottom() + 1 - high), room.top()))


def _stand_apart(menu):
    """A little space between a ``menu`` and the button, the word of the menu bar,
    or the menu at its right, that it came out of: Qt has them touch. Out of a
    button it stays over the window, if it can."""
    if geometry.on_wayland() and _held(menu):
        _let_go(menu)
        return
    x, y, source = menu.x(), menu.y(), _source_of(menu)
    room = geometry.room_round(source or menu, menu.geometry().center())
    if isinstance(source, QMenu):
        # (Qt has it far off at the left where the other one touches the right edge of the screen)
        if x < source.x() and source.x() - 1 - menu.width() >= room.left():
            x = source.x() - 1 - menu.width()
    elif source is not None:
        place = _part_of(source, menu)
        if -2 <= y - place.bottom() - 1 <= SPACE_XS:
            y = place.bottom() + 1 + SPACE_XS
        elif abs(y + menu.height() - place.top()) <= 2:
            y = place.top() - SPACE_XS - menu.height()
        else:  # (a click of the right button opened it, somewhere else)
            return
        if not isinstance(source, QMenuBar):
            x = geometry.edge_along(place, menu.width(), source.window().geometry())
            x = max(min(x, room.right() + 1 - menu.width()), room.left())
    menu.move(x, y)


def _plain(text):
    """The words of an entry as they are read, and its key."""
    words, _, key = text.partition("\t")
    return words.replace("&&", "\0").replace("&", "").replace("\0", "&"), key


def _keys_in_menus():
    """Whether the letters that open an entry are underlined: while the menus
    are used from the keyboard (Alt, F10), as nobody else looks for them."""
    return isinstance(QApplication.focusWidget(), QMenuBar)


class _MenuStyle(QProxyStyle):
    """How a menu is laid out and drawn: rows of 28 with one column for icons
    and ticks, if there are any, and the key small at the right."""

    METRICS = {
        QStyle.PM_MenuPanelWidth: 0,  # (the line is part of the margin)
        QStyle.PM_MenuHMargin: INSET,
        QStyle.PM_MenuVMargin: INSET,
        QStyle.PM_MenuDesktopFrameWidth: 0,
        QStyle.PM_SmallIconSize: MARK,
        QStyle.PM_SubMenuOverlap: INSET + 1,  # (Qt has the next menu begin so far beyond the row)
        QStyle.PM_MenuScrollerHeight: 20,
    }
    HINTS = {
        QStyle.SH_Menu_Scrollable: 1,  # (not in columns side by side, on a low screen)
        QStyle.SH_Menu_SupportsSections: 1,
    }
    SMALL_PRINT = SPACE_L  # pixels free before a key, and before a note

    def __init__(self, followed):
        super().__init__("Fusion")
        self._popups = followed

    def pixelMetric(self, metric, option=None, widget=None):
        answer = self.METRICS.get(metric)
        return super().pixelMetric(metric, option, widget) if answer is None else answer

    def styleHint(self, hint, option=None, widget=None, data=None):
        answer = self.HINTS.get(hint)
        if answer is None:
            return super().styleHint(hint, option, widget, data)
        return answer

    def polish(self, what):
        if isinstance(what, QMenu):  # (one within another has this style from it, before the application's is asked)
            self._popups.dress(what)
            whose = what.parentWidget()
            whose = whose and (whose.focusProxy() or whose)  # (of a text it is the viewport's)
            if what.objectName() == "qt_edit_menu" or isinstance(whose, (QLabel, QPlainTextEdit, QTextEdit)):
                # Qt's own, of a line to type in and of words
                for action in what.actions():
                    action.setIcon(QIcon())  # (the desktop's, of another family, and of one grey in both themes)
                    action.setText(action.text().replace("Select All", "Select all"))
        return super().polish(what)

    # --- the size of a row

    def sizeFromContents(self, kind, option, size, widget=None):
        if kind != QStyle.CT_MenuItem or not isinstance(option, QStyleOptionMenuItem):
            return super().sizeFromContents(kind, option, size, widget)
        if option.menuItemType == QStyleOptionMenuItem.Separator:
            if not option.text:
                return QSize(1, RULE)  # (one with no width is left out)
            words = width_of(option.text, text_font(FONT_CAPTION, "medium"))
            return QSize(words + 2 * SPACE_S, HEADING + (0 if self._leads(widget, option.text) else RULE))
        words, key = _plain(option.text)
        width = SPACE_S + self._column(option) + width_of(words, option.font) + SPACE_S
        said = self._notes(widget).get(option.text.partition("\t")[0])
        if said:
            names, longest = self._note_columns(widget, option.font)
            width = SPACE_S + self._column(option) + names + self.SMALL_PRINT + longest + SPACE_S
        if key:  # (Qt adds the width of the longest one itself)
            width += self.SMALL_PRINT
        if option.menuItemType == QStyleOptionMenuItem.SubMenu:
            width += self.SMALL_PRINT + MARK
        return QSize(max(width, LEAST_WIDTH - 2 * INSET), ROW)

    @staticmethod
    def _column(option):
        """The width of the column of icons and ticks, if the menu has any."""
        return MARK + SPACE_S if option.menuHasCheckableItems or option.maxIconWidth else 0

    @staticmethod
    def _leads(menu, heading):
        """Whether ``heading`` is the first thing in ``menu``: no line over it."""
        first = next((action for action in menu.actions() if action.isVisible()), None)
        return first is not None and first.isSeparator() and first.text() == heading

    @staticmethod
    def _notes(menu):
        return {action.text(): action.property("note") for action in menu.actions() if action.property("note")}

    def _note_columns(self, menu, font):
        """The width of the longest name that has a note, and of the longest note."""
        notes = self._notes(menu)
        small = text_font(FONT_CAPTION)
        return (
            max((width_of(_plain(name)[0], font) for name in notes), default=0),
            max((width_of(said, small) for said in notes.values()), default=0),
        )

    # --- how it is drawn

    def drawPrimitive(self, element, option, painter, widget=None):
        if element == QStyle.PE_PanelMenu:
            painter.save()
            painter.setOpacity(self._popups.seen(widget))
            paint_card(painter, option.rect, widget.testAttribute(Qt.WA_TranslucentBackground))
            painter.restore()
        elif element != QStyle.PE_FrameMenu:
            super().drawPrimitive(element, option, painter, widget)

    def drawControl(self, element, option, painter, widget=None):
        if element == QStyle.CE_MenuItem and isinstance(option, QStyleOptionMenuItem):
            painter.save()
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setOpacity(self._popups.seen(widget))
            if option.menuItemType == QStyleOptionMenuItem.Separator:
                self._draw_heading(option, painter, widget)
            else:
                self._draw_entry(option, painter, widget)
            painter.restore()
        elif element == QStyle.CE_MenuScroller:
            down = option.state & QStyle.State_DownArrow
            draw_mark(painter, "chevron-down" if down else "chevron-up", QRectF(option.rect), "text_2")
        elif element != QStyle.CE_MenuEmptyArea:
            super().drawControl(element, option, painter, widget)

    def _draw_heading(self, option, painter, menu):
        palette, row = theme_manager.palette, QRectF(option.rect)
        if not option.text or not self._leads(menu, option.text):
            painter.fillRect(QRectF(row.left(), row.top() + RULE // 2, row.width(), 1), QColor(palette["line"]))
        if option.text:
            painter.setFont(text_font(FONT_CAPTION, "medium"))
            painter.setPen(QColor(palette["text_3"]))
            words = QRectF(row.left() + SPACE_S, row.bottom() - HEADING + 2, row.width() - 2 * SPACE_S, HEADING - 2)
            painter.drawText(words, Qt.AlignVCenter | Qt.AlignLeft, option.text)

    def _draw_entry(self, option, painter, menu):
        palette, row = theme_manager.palette, QRectF(option.rect)
        offered = bool(option.state & QStyle.State_Enabled)
        lit = offered and bool(option.state & QStyle.State_Selected)
        quiet = small_ink(offered, lit)
        if lit:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(palette["fill_hover"]))
            painter.drawRoundedRect(row, RADIUS_S, RADIUS_S)
        left, right = row.left() + SPACE_S, row.right() - SPACE_S
        if self._column(option):
            mark = QRectF(left, row.center().y() - MARK / 2, MARK, MARK)
            if option.checkType != QStyleOptionMenuItem.NotCheckable and option.checked:
                draw_mark(painter, "check", mark, "accent_text" if offered else "text_off")
            elif not option.icon.isNull():
                option.icon.paint(painter, mark.toAlignedRect(), Qt.AlignCenter, QIcon.Normal if offered else QIcon.Disabled)
            left += self._column(option)
        if option.menuItemType == QStyleOptionMenuItem.SubMenu:
            draw_mark(painter, "chevron-right", QRectF(right - 14, row.top(), 14, row.height()), quiet, 14)
            right -= MARK + SPACE_S
        words, key = option.text.partition("\t")[::2]
        small = text_font(FONT_CAPTION)
        if key:
            painter.setFont(small)
            painter.setPen(QColor(palette[quiet]))
            painter.drawText(QRectF(left, row.top(), right - left, row.height()), Qt.AlignVCenter | Qt.AlignRight, key)
            right -= width_of(key, small) + SPACE_S
        painter.setFont(option.font)
        painter.setPen(QColor(palette["text" if offered else "text_off"]))
        letters = Qt.TextShowMnemonic if _keys_in_menus() else Qt.TextHideMnemonic
        painter.drawText(
            QRectF(left, row.top(), right - left, row.height()), Qt.AlignVCenter | Qt.AlignLeft | Qt.TextSingleLine | letters, words
        )
        said = self._notes(menu).get(words)
        if said:
            left += self._note_columns(menu, option.font)[0] + self.SMALL_PRINT
            painter.setFont(small)
            painter.setPen(QColor(palette[small_ink(True, lit)]))  # (beside a greyed name it says why)
            painter.drawText(QRectF(left, row.top(), right - left, row.height()), Qt.AlignVCenter | Qt.AlignLeft, said)


# ------------------------------------------------------------- the application's style


class _Style(QProxyStyle):
    """Qt's Fusion, which hands the popups over, has the mouse do the same on
    any slider, and answers a few questions otherwise. Python is asked only here: to
    draw it would be asked hundreds of times for one window."""

    HINTS = {
        QStyle.SH_ToolTip_WakeUpDelay: 500,
        QStyle.SH_ComboBox_Popup: 0,  # (the list under its box, not over it)
        QStyle.SH_ComboBox_AllowWheelScrolling: 0,  # (a page that is scrolled changed the box under the mouse)
    }

    def __init__(self, app):
        super().__init__("Fusion")
        self._popups = popups()
        self.menus = _MenuStyle(self._popups)
        self.menus.setParent(app)
        self._slider_clicks = SliderClicks(app)

    def styleHint(self, hint, option=None, widget=None, data=None):
        answer = self.HINTS.get(hint)
        if answer is not None:
            return answer
        if hint == QStyle.SH_UnderlineShortcut:
            return int(_keys_in_menus())
        if hint == QStyle.SH_TextControl_FocusIndicatorTextCharFormat and hasattr(widget, "part_with_keys"):
            return 0  # (the ring lies round its link: no dots as well)
        return super().styleHint(hint, option, widget, data)

    def polish(self, what):
        if isinstance(what, QMenu):
            if not what.testAttribute(Qt.WA_SetStyle):
                what.setStyle(self.menus)
        elif type(what) is QFrame and _is_list(what):
            self._popups.dress(what)
            _dress_list(what)
        elif type(what) is QLabel and _is_tip(what):
            self._popups.dress(what)
        elif isinstance(what, QSlider):
            what.installEventFilter(self._slider_clicks)
        elif isinstance(what, (QDialog, QMainWindow)):
            watch_window(what)
        return super().polish(what)


def start_popups(app):
    """Have every menu, list and tooltip of ``app`` in the dress."""
    if app.property("popups") is None:
        app.setProperty("popups", True)
        app.setStyle(_Style(app))
        for effect in (Qt.UI_FadeMenu, Qt.UI_AnimateMenu, Qt.UI_AnimateCombo, Qt.UI_FadeTooltip, Qt.UI_AnimateTooltip):
            app.setEffectEnabled(effect, False)  # (a desktop's own wish for them: Qt then shows a picture in their place)
