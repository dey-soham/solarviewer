"""
Window sizes that fit the screen they open on, where on it what pops up may stand, and
a window in front of the others.

Wayland tells no program where its windows stand. Qt 5 takes each of them to begin at
the corner of all screens together, which may be on another screen than the one it is on.
"""

import os

from PyQt5.QtCore import QEvent, QPoint, QSize, Qt
from PyQt5.QtWidgets import QApplication, QLayout, QWidget

# Desktops whose window manager (GNOME's, and those built on it) fastens a
# modal dialog to the window it was opened from
_FASTENING = ("gnome", "cinnamon", "pantheon")
LAYOUTS_DEEP = 10  # one in another, from what changed up to the window


def available_size(widget=None):
    """The free area of the screen ``widget`` (or its window) is on, or of
    the primary screen."""
    screen = None
    if widget is not None:
        window = widget.window()
        parent = window.parentWidget()
        anchor = parent.window() if parent is not None else window
        try:
            screen = anchor.screen()
        except AttributeError:  # older Qt
            screen = None
    if screen is None:
        screen = QApplication.primaryScreen()
    if screen is None:  # no display at all
        return QSize(1280, 800)
    return screen.availableGeometry().size()


def edge_along(place, width, window):
    """Where something ``width`` wide begins that opens below or above ``place``
    (a control, in pixels of the screen): at its left edge, or with their right
    edges in line, where it would stand out of its ``window`` otherwise."""
    if place.left() + width > window.right() + 1 and place.right() + 1 - width >= window.left():
        return place.right() + 1 - width
    return place.left()


def window_under(widget):
    """The window that ``widget`` is in; if that is a popup, the one it is over."""
    window = widget.window()
    while window.windowType() == Qt.Popup and window.parentWidget() is not None:
        window = window.parentWidget().window()
    return window


COVERED = "covered"  # a property of a widget: how many pixels of its foot something comes over


def uncovered(widget):
    """The part of ``widget`` that nothing comes over: on the full screen the
    strip lies over the foot of the pictures while the pointer is there."""
    free, around = widget.rect(), widget
    while around is not None:
        foot = around.property(COVERED)
        if foot:
            room = around.rect().adjusted(0, 0, 0, -foot)
            free &= room.translated(widget.mapFrom(around, QPoint(0, 0)))
        around = None if around.isWindow() else around.parentWidget()
    return free


def screen_round(point):
    """The free area of the screen that ``point`` is on, a QRect: what pops up
    there keeps within it."""
    return (QApplication.screenAt(point) or QApplication.primaryScreen()).availableGeometry()


def on_wayland():
    return QApplication.platformName() == "wayland"


def room_round(widget, point=None):
    """Where what pops up out of ``widget`` keeps within, a QRect: the free area of the
    screen that it is on (or that ``point`` is on). On Wayland that is its window if it
    fills the screen, and else as much round it as if it stood in the middle."""
    if not on_wayland():
        return screen_round(widget.mapToGlobal(widget.rect().center()) if point is None else point)
    window = window_under(widget)
    here, screen = window.geometry(), available_size(window)
    if window.isMaximized() or window.isFullScreen():
        return here
    wide, high = (max(0, all_ - its) // 2 for all_, its in (
        (screen.width(), here.width()), (screen.height(), here.height())))
    return here.adjusted(-wide, -high, wide, high)


def bring_forward(window, stays=False):
    """Show ``window`` in front of the others, with the keys: open already or minimized,
    too. On Wayland no program can raise a window that is there; but one that comes is in
    front. So it goes for a moment and comes again, at a place that the desktop chooses:
    not one that ``stays`` (the main window, as a tool shows an image in it), nor one that
    others belong to, which would be left behind."""
    if window.isMinimized():
        window.setWindowState(window.windowState() & ~Qt.WindowMinimized)
    if (
        on_wayland() and not stays and window.isVisible() and not window.isActiveWindow()
        and not window.isModal() and not _has_windows(window)
    ):
        window.hide()
    window.show()
    window.raise_()
    window.activateWindow()


def go_aside(window):
    """Hide ``window``, to be shown again where it stands: a dialog that was moved with the
    mouse alone would come back over the middle of the window that it belongs to."""
    window.move(window.pos())
    window.hide()


def _has_windows(window):
    """Whether one that belongs to ``window`` is open."""
    for one in QApplication.topLevelWidgets():
        owner = one.parentWidget() if one.isVisible() else None
        while owner is not None:
            if owner.window() is window:
                return True
            owner = owner.window().parentWidget()
    return False


def fit_to_screen(window, width, height, fraction=0.9):
    """Size ``window`` to ``width`` x ``height``, or to ``fraction`` of the
    free screen area if that is smaller: a window laid out for a big
    monitor opens no larger than a laptop screen. A minimum size the
    window set that would not fit is lowered too, so it can still be
    shrunk to fit."""
    free = available_size(window)
    max_w = int(free.width() * fraction)
    max_h = int(free.height() * fraction)
    minimum = window.minimumSize()
    if minimum.width() > max_w or minimum.height() > max_h:
        window.setMinimumSize(min(minimum.width(), max_w), min(minimum.height(), max_h))
    window.resize(min(width, max_w), min(height, max_h))


def stand_beside(window, main_window, down=88):
    """Have ``window``, about to be shown, open at the right of the ``main_window``,
    ``down`` from its top: beside it if the screen has the room, else over its right
    part, so that as much as can be of the picture at its left stays in sight."""
    round_, room = main_window.frameGeometry(), screen_round(main_window.frameGeometry().center())
    x = min(round_.right() + 1, room.right() + 1 - window.width())
    y = min(round_.top() + down, room.bottom() + 1 - window.height())
    window.move(max(x, room.left()), max(y, room.top()))


def needed_height(widget, width):
    """How tall ``widget`` has to be to show all its text at ``width``. (A
    size hint goes by the width a wrapped text would like, and such a text is
    then cut.)"""
    for child in widget.findChildren(QWidget):
        child.ensurePolished()  # (one not shown yet has the font it was made with)
        child.updateGeometry()  # (what changed inside a block is news to the layout around it)
    for layout in widget.findChildren(QLayout):
        layout.invalidate()  # (and a layout in a layout hears of it last)
    return widget.layout().totalHeightForWidth(width)


def lay_out_first():
    """All that changed in the windows has its place now, before it is painted. (Qt hands
    the news on from a layout to the one around it with a painting in between each time: a
    page that comes into sight would move about, and be painted several times.)"""
    for _ in range(LAYOUTS_DEEP):
        QApplication.sendPostedEvents(None, QEvent.LayoutRequest)


def fit_width_to_text(widget, sample):
    """Give ``widget`` (a line edit or label) the width of ``sample`` in its
    font, plus room for the frame: a field sized for "0.000" rather than
    a pixel count that is wrong at another font size."""
    from PyQt5.QtWidgets import QAbstractSpinBox

    extra = 44 if isinstance(widget, QAbstractSpinBox) else 24  # frame, buttons and the room the sheet leaves
    widget.setFixedWidth(widget.fontMetrics().horizontalAdvance(sample) + extra)


def fastens_dialogs(platform=None, env=None):
    """Whether this desktop fastens a modal dialog to the window it was
    opened from, so that it cannot be moved by itself: dragging it drags
    that window (GNOME's "attach modal dialogs"). Only on X11: there Qt
    tells the desktop that a dialog is modal; on Wayland Qt 5 does not, and
    the dialog moves freely."""
    if platform is None:
        platform = QApplication.platformName()
    if platform != "xcb":
        return False
    env = os.environ if env is None else env
    desktops = (env.get("XDG_CURRENT_DESKTOP", "") + ":" + env.get("XDG_SESSION_DESKTOP", "")).lower()
    return any(name in desktops for name in _FASTENING)


def move_alone(dialog):
    """Let the modal ``dialog``, about to be shown, be moved by itself
    where the desktop would fasten it to the window it was opened from
    (``fastens_dialogs``): X11 is told of no such window. The dialog is
    then modal for the whole application: it stays above all its windows,
    which take no input meanwhile, as before. Its Qt parent is kept (it
    still opens over it). For a window worked in for a while, like a file
    browser; call it from ``setVisible``, before the dialog shows."""
    if not fastens_dialogs():
        return
    dialog.winId()  # (its window exists from here on)
    handle = dialog.windowHandle()
    if handle is not None and handle.transientParent() is not None:
        handle.setTransientParent(None)
