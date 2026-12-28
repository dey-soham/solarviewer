"""
The main window's image tabs: a strip of tabs at the right end of the menu
bar, a "+" after them, over a stack of pages. One tab alone needs no strip: the
window's header says what is in it.

``DocumentTabs`` is the stack, with the QTabWidget methods the window and
its mixins use (``addTab``, ``currentWidget``, ``tabText``...); its
``strip`` is the widget that goes in the menu bar's corner. What else belongs
there stands after the tabs (``put_beside``).

Where the tabs have no room beside the menus, first the frequency goes that is
that of all of them, then the words of what stands at the end; after that they
scroll, and there is a list of all.
"""

import os
import re

from PyQt5.QtCore import QEvent, QPoint, QRect, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QLinearGradient, QPainter, QResizeEvent
from PyQt5.QtWidgets import (
    QActionGroup,
    QApplication,
    QHBoxLayout,
    QMenu,
    QMenuBar,
    QStackedWidget,
    QTabBar,
    QToolButton,
    QWidget,
)

from .errors import ask_text
from .icons import set_icon
from .styles import SPACE_M, SPACE_XS, themed
from .widgets import with_widest_digits

STRIP_HEIGHT = 28  # that of the menus beside it
TAB_WIDTH = 220  # at most, in pixels
FADE = 28  # of a tab cut off by an end of the strip
TIMED = re.compile(r"(\d\d:\d\d\S*) · (.+)")  # what is written on the tab of an image with a time


def tab_labels(names, captions):
    """What to write on tabs of images called ``names``: the image's caption
    (its time and frequency: the names of a series are long, and alike for all
    that can be read of them), the name of one without, and where two captions
    are the same, the name from where they part."""
    short = [caption or name for name, caption in zip(names, captions)]
    labels = []
    for name, label in zip(names, short):
        alike = {other for other, its_label in zip(names, short) if its_label == label}
        labels.append(own_parts(alike)[name] if label != name and len(alike) > 1 else label)
    return labels


def own_parts(names):
    """What each of the ``names`` of files has from where they part: {name: "…uniform.fits"}."""
    shared = os.path.commonprefix(sorted(names))
    start = max(shared.rfind(mark) for mark in "_-. ") + 1
    return {name: "…" + name[start:] if start > 1 else name for name in names}


def shorter_frequency(text):
    """"110.74 MHz" in less room, "111 MHz", as in all of ``text``."""
    return re.sub(
        r"(\d+\.\d+) (MHz|GHz|kHz)",
        lambda found: f"{float(found[1]):.{1 if found[2] == 'GHz' else 0}f} {found[2]}", text,
    )


def in_brief(labels):
    """``labels`` in fewer words: a frequency that is that of all images, or a
    time, tells none from the others; else the frequencies are rounded, if the
    images can still be told apart."""
    timed = [TIMED.fullmatch(label) for label in labels]
    clocks, frequencies = ({match[part] for match in timed if match} for part in (1, 2))
    if len(frequencies) == 1:
        return [match[1] if match else label for match, label in zip(timed, labels)]
    if len(clocks) == 1:
        return [match[2] if match else label for match, label in zip(timed, labels)]
    rounded = [shorter_frequency(label) for label in labels]
    return rounded if len(set(rounded)) == len(set(labels)) else labels


class DocumentTabBar(QTabBar):
    """The strip of tabs, the open one on a ground of its own. They can be
    dragged into another order; a double-click renames one, a middle click
    closes it. Each tab knows its image's name and caption (``describe``) and
    shows what tells it from the others."""

    renamed = pyqtSignal(int)  # by the user

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("DocumentTabs")
        self.setDrawBase(False)
        self.setExpanding(False)
        self.setUsesScrollButtons(True)
        self.setElideMode(Qt.ElideMiddle)
        self.setTabsClosable(True)
        self.setMovable(True)
        self.setFocusPolicy(Qt.NoFocus)
        self.setMouseTracking(True)
        self._pointed_at = -1  # the tab under the pointer
        self._middle_pressed = -1  # the one the middle button went down on
        self._dragged = False  # into another place, since the button went down
        self._brief = False  # in fewer words, for want of room
        self._settled = QTimer(self, singleShot=True, interval=300)  # (Qt lets a dropped tab glide for 250)
        self._settled.timeout.connect(self._scroll_to_open)
        self._paper, self._line = QColor(), QColor()
        themed(self, self._take_colours)
        self.currentChanged.connect(self._show_crosses)
        self.tabMoved.connect(self._take_drag)

    def _take_colours(self, palette):
        self._paper, self._line = QColor(palette["window"]), QColor(palette["edge"])  # (it lies on the menu bar)
        self.update()

    # ----------------------------------------------------- the pointer
    def mousePressEvent(self, event):
        self._middle_pressed = self.tabAt(event.pos()) if event.button() == Qt.MiddleButton else -1
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if event.button() == Qt.LeftButton and self._dragged:
            self._dragged = False
            self._settled.start()
        index, self._middle_pressed = self._middle_pressed, -1
        if event.button() == Qt.MiddleButton and index >= 0 and index == self.tabAt(event.pos()):
            self.tabCloseRequested.emit(index)

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        self._point_at(self.tabAt(event.pos()))

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self._point_at(-1)

    def mouseDoubleClickEvent(self, event):
        index = self.tabAt(event.pos())
        if index >= 0 and event.button() == Qt.LeftButton:
            self.ask_name(index)
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event):
        index = self.tabAt(event.pos())
        if index >= 0:
            menu = self.menu_of(index)
            menu.setAttribute(Qt.WA_DeleteOnClose)
            menu.popup(event.globalPos())

    def menu_of(self, index):
        """What a right-click on the tab offers."""
        menu = QMenu(self)
        menu.addAction("Rename tab…").triggered.connect(lambda: self.ask_name(index))
        menu.addSeparator()
        menu.addAction("Close tab").triggered.connect(lambda: self.tabCloseRequested.emit(index))
        others = menu.addAction("Close the other tabs")
        others.setEnabled(self.count() > 1)
        others.triggered.connect(lambda: self.close_others(index))
        return menu

    def close_others(self, index):
        self.setCurrentIndex(index)
        for other in reversed(range(self.count())):
            if other != index:
                self.tabCloseRequested.emit(other)

    def ask_name(self, index):
        """Ask what to call the tab."""
        # A modal dialog rather than in-place editing (which crashed)
        own = self._known(index)["name"]
        given = ask_text(
            self, "Rename tab", "It keeps the name, whatever image it shows. Empty, it is called after its image.",
            "Name of the tab", self.name(index), "Rename", empty=own,
        )
        if given is not None:
            self.rename(index, "" if given == own else given)
            self.renamed.emit(index)

    def _take_drag(self, *_):
        self._dragged = True
        self._show_crosses()

    def _scroll_to_open(self):
        """Scroll the open tab into view, as a resize does (to make it the
        open one again does not)."""
        QApplication.sendEvent(self, QResizeEvent(self.size(), self.size()))

    def _point_at(self, index):
        if index != self._pointed_at:
            self._pointed_at = index
            self._show_crosses()

    def _show_crosses(self, *_):
        """The cross that closes a tab, on the open one and on that under the
        pointer: a row of them was louder than the names."""
        for index in range(self.count()):
            cross = self.tabButton(index, QTabBar.RightSide) or self.tabButton(index, QTabBar.LeftSide)
            if cross is not None:
                cross.setVisible(index in (self.currentIndex(), self._pointed_at))
                cross.setToolTip("Close this tab (Ctrl+W)" if index == self.currentIndex() else "Close this tab")

    def tabInserted(self, index):
        super().tabInserted(index)
        cross = self.tabButton(index, QTabBar.RightSide) or self.tabButton(index, QTabBar.LeftSide)
        if cross is not None:
            cross.setAccessibleName("Close tab")
        self._show_crosses()

    def tabRemoved(self, index):
        super().tabRemoved(index)
        self._show_crosses()

    def paintEvent(self, event):
        """Two tabs of which neither stands out have a line between them. A tab
        that an end of the strip cuts off fades out towards it."""
        super().paintEvent(event)
        apart = {self.currentIndex(), self._pointed_at}
        painter = QPainter(self)
        for index in range(self.count() - 1):
            if not self._dragged and apart.isdisjoint((index, index + 1)):
                right = self.tabRect(index).right()
                painter.fillRect(QRect(right, self.height() // 2 - 6, 1, 14), self._line)
        last = self.width() - 1
        clear = QColor(self._paper)
        clear.setAlpha(0)
        for edge, inwards in ((0, 1), (last, -1)):
            tab = self.tabRect(self.tabAt(QPoint(edge, self.height() // 2)))
            cut = -tab.left() if edge == 0 else tab.right() - last
            if tab.isValid() and cut > 2:  # (more than the space beside a tab)
                fade = QLinearGradient(edge, 0, edge + inwards * FADE, 0)
                fade.setColorAt(0, self._paper)
                fade.setColorAt(0.4, self._paper)  # (a sliver of a letter looks like dirt)
                fade.setColorAt(1, clear)
                left = 0 if edge == 0 else self.width() - FADE
                painter.fillRect(QRect(left, 0, FADE, self.height()), fade)
        painter.end()

    # ------------------------------------------------------------ names
    def _known(self, index):
        return dict(self.tabData(index) or {"name": self.tabText(index), "caption": "", "given": ""})

    def name(self, index):
        """The whole name of the tab: the one the user gave it, else its
        image's."""
        known = self._known(index)
        return known["given"] or known["name"]

    def given_name(self, index):
        """The name the user gave the tab, "" if none."""
        return self._known(index)["given"]

    def describe(self, index, name, caption=""):
        """The tab shows the image ``name``, told from others by ``caption``."""
        self._keep(index, name=name, caption=caption)

    def rename(self, index, given):
        """The user calls the tab ``given``, whatever image it shows; with
        "" it is called after its image again."""
        self._keep(index, given=given)

    def _keep(self, index, **what):
        if not 0 <= index < self.count():
            return
        known = self._known(index)
        if {**known, **what} != known:
            self.setTabData(index, {**known, **what})
            self.refresh_labels()

    def labels(self, brief=False):
        """What to write on each tab, with everything or ``in_brief``."""
        known = [self._known(index) for index in range(self.count())]
        labels = tab_labels([k["name"] for k in known], [k["caption"] for k in known])
        labels = in_brief(labels) if brief else labels
        return [(k["given"] or label).replace("&", "&&") for k, label in zip(known, labels)]  # (not a mnemonic)

    def refresh_labels(self):
        for index, label in enumerate(self.labels(self._brief)):
            if label != self.tabText(index):
                self.setTabText(index, label)
            known = self._known(index)
            words = [known["name"], known["caption"] if known["caption"] != known["name"] else ""]
            self.setTabToolTip(index, "\n".join(word for word in words if word))

    def show_brief(self, brief):
        """The tabs say less, or everything again."""
        if brief != self._brief:
            self._brief = brief
            self.refresh_labels()

    def width_for(self, brief):
        """What the tabs need for all they say, or for less."""
        return sum(self._size_with(index, label).width() for index, label in enumerate(self.labels(brief)))

    def _size_with(self, index, text):
        size, metrics = super().tabSizeHint(index), self.fontMetrics()
        shown, own, widest = (
            metrics.size(Qt.TextShowMnemonic, words).width()
            for words in (self.tabText(index), text, with_widest_digits(metrics, text))
        )
        # (its own can be the wider: a letter draws some digits closer to it, "T4" more than "T2")
        return QSize(min(size.width() - shown + max(own, widest), TAB_WIDTH), size.height())

    def tabSizeHint(self, index):
        return self._size_with(index, self.tabText(index))

    def minimumTabSizeHint(self, index):
        # Tabs are never squeezed to "Ta…": past the room, they scroll
        return self.tabSizeHint(index)

    def minimumSizeHint(self):
        # No room kept for the scroll buttons while the tabs all fit (it
        # left a gap between the last tab and the + button)
        least = super().minimumSizeHint()
        return QSize(min(least.width(), self.sizeHint().width()), least.height())


class _Strip(QWidget):
    """The strip's size hint keeps within its maximum width: a menu bar
    places its corner widget by the hint, so a wider one would be put
    over the menus. And it is as high without tabs as with them: the menu bar
    takes its height from it, and what is under that must not move."""

    def sizeHint(self):
        hint = super().sizeHint()
        return QSize(min(hint.width(), self.maximumWidth()), STRIP_HEIGHT)

    def minimumSizeHint(self):
        return QSize(super().minimumSizeHint().width(), STRIP_HEIGHT)


class DocumentTabs(QStackedWidget):
    """The pages, one per image tab, under the tab strip."""

    tabCloseRequested = pyqtSignal(int)
    renamed = pyqtSignal(int)
    moved = pyqtSignal(int, int)  # a tab, and its page: from where, to where
    # The strip's parent, watched for resizes (of the class: Qt can still ask
    # eventFilter while Python takes the object apart)
    _watched = None

    def __init__(self, parent=None):
        super().__init__(parent)
        self.strip = _Strip()
        self.strip.setFixedHeight(STRIP_HEIGHT)
        self._other = None  # what else stands at the right end
        layout = self._row = QHBoxLayout(self.strip)
        layout.setContentsMargins(0, 0, SPACE_XS, 0)
        layout.setSpacing(2)
        # The tabs keep to the right, against the + (a strip wider than
        # its tabs, as at the start, leaves its spare room on the left)
        layout.addStretch()
        self._bar = DocumentTabBar(self.strip)
        layout.addWidget(self._bar, 0, Qt.AlignVCenter)
        self.all_tabs_button = self._button("All open tabs", "All open tabs", "chevron-down")
        self.all_tabs_button.clicked.connect(self._show_all_tabs)
        self.all_tabs_button.hide()  # (while they fit)
        self.add_tab_button = self._button("New tab", "New tab (Ctrl+N)", "plus")
        layout.addWidget(self.all_tabs_button)
        layout.addWidget(self.add_tab_button)
        self._show_strip()

        self._bar.currentChanged.connect(self._show_current)
        self._bar.tabCloseRequested.connect(self.tabCloseRequested)
        self._bar.renamed.connect(self.renamed)
        self._bar.tabMoved.connect(self._move_page)

    def _button(self, name, tip, icon):
        button = QToolButton(self.strip)
        button.setObjectName("RowButton")
        button.setToolTip(tip)
        button.setAccessibleName(name)
        button.setFixedSize(26, 24)
        set_icon(button, icon, 16)
        return button

    def put_beside(self, widget):
        """``widget`` at the right end of the strip, after the tabs, also while
        there are none. It has two widths (``width_for(brief)``) and can go
        from the one to the other (``show_brief(brief)``)."""
        self._row.addSpacing(SPACE_M)
        self._row.addWidget(widget)
        widget.show()  # (a layout does so later, and the strip is placed once)
        self._other = widget
        self._show_strip()
        self._relayout()

    def _several(self):
        return self._bar.count() > 1

    def _show_strip(self):
        """The tabs are there from two on."""
        several = self._several()
        self._bar.setVisible(several)
        self.add_tab_button.setVisible(several)
        self.strip.setVisible(several or self._other is not None)

    def _show_current(self, index):
        if 0 <= index < self.count():
            super().setCurrentIndex(index)

    def _move_page(self, start, end):
        """The tab at ``start`` was dragged to ``end``: its page goes along.
        The open page is never taken out (it would be hidden, and drawn
        again): its neighbours go round it."""
        step = 1 if end > start else -1
        for place in range(start, end, step):
            goes = place + step if self.widget(place) is self.currentPage() else place
            page = self.widget(goes)
            self.removeWidget(page)
            self.insertWidget(2 * place + step - goes, page)
        self.moved.emit(start, end)

    def all_tabs_menu(self):
        """The open tabs by what is written on each, and its whole name."""
        menu = QMenu(self.strip)
        group = QActionGroup(menu)
        for index, label in enumerate(self._bar.labels()):
            name = self.tabText(index).replace("&", "&&")
            action = menu.addAction(label if label == name else f"{label}\t{name}")
            action.setCheckable(True)
            action.setChecked(index == self._bar.currentIndex())
            action.triggered.connect(lambda _=False, i=index: self.setCurrentIndex(i))
            group.addAction(action)
        return menu

    def _show_all_tabs(self):
        menu = self.all_tabs_menu()
        menu.setAttribute(Qt.WA_DeleteOnClose)
        menu.popup(self.all_tabs_button.mapToGlobal(QPoint(0, self.all_tabs_button.height())))

    # ---------------------------------------------------- QTabWidget's API
    def tabBar(self):
        return self._bar

    def addTab(self, page, text):
        index = self.addWidget(page)
        self._bar.addTab(text)
        self._relayout()
        return index

    def insertTab(self, index, page, text):
        """A tab before the one at ``index``; the current one stays."""
        self.insertWidget(index, page)
        self._bar.insertTab(index, text)
        self._relayout()

    def removeTab(self, index):
        page = self.widget(index)
        if page is not None:
            self.removeWidget(page)
        self._bar.removeTab(index)
        self._bar.refresh_labels()
        self._relayout()

    def _relayout(self):
        """Give the strip the width its tabs now need. A menu bar places
        its corner widget only when it is resized, so a strip that grew
        (a tab opened, a name changed) was cut off until the window was
        resized; sizing the bar to its hint makes it place the strip."""
        self._show_strip()
        parent = self.strip.parentWidget()
        if parent is None:
            return
        if not isinstance(parent, QMenuBar):
            parent.setHidden(self.strip.isHidden())  # (a row for the strip alone)
        if parent is not self._watched:
            parent.installEventFilter(self)
            self._watched = parent
        self._fit_strip(parent)
        if isinstance(parent, QMenuBar):
            # A resize event makes the bar place its corner widgets; not
            # adjustSize, which shrank the bar to its hint for a frame
            # and sent the strip left until the window laid it out again
            QApplication.sendEvent(parent, QResizeEvent(parent.size(), parent.size()))
        else:
            parent.updateGeometry()

    def _fit_strip(self, parent):
        """The strip takes no more than the room right of the menus (the
        tabs scroll within it), so many tabs never push the menus out: those
        that do not fit are in the list of all."""
        if isinstance(parent, QMenuBar):
            menus_end = max(
                (parent.actionGeometry(action).right() for action in parent.actions()),
                default=0,
            )
            room = parent.width() - menus_end - 24
        else:
            room = parent.width() - 24
        for brief, small in ((False, False), (True, False), (True, True)):
            others = self._width_of_others(small)
            fits = not self._several() or self._bar.width_for(brief) + others <= room
            if fits:
                break
        self._bar.show_brief(brief)
        if self._other is not None:
            self._other.show_brief(small)
        self.all_tabs_button.setVisible(not fits)
        self.strip.setMaximumWidth(max(room, others + 120))  # (one tab at least)

    def _width_of_others(self, brief):
        """What the strip has besides the tabs, but for the list of them."""
        own = self._row.contentsMargins().right() + self._row.spacing()
        plus = self.add_tab_button.width() + self._row.spacing() if self._several() else 0
        other = 0 if self._other is None else SPACE_M + self._other.width_for(brief) + self._row.spacing()
        return own + plus + other

    def eventFilter(self, watched, event):
        if watched is self._watched and event.type() == QEvent.Resize:
            self._fit_strip(watched)
        return super().eventFilter(watched, event)

    def currentWidget(self):
        """The current page's active pane (see core.compare.ImagePage),
        which the window's actions work on; ``currentPage`` is the page."""
        page = super().currentWidget()
        return getattr(page, "active_pane", page)

    def currentPage(self):
        return super().currentWidget()

    def setCurrentIndex(self, index):
        self._bar.setCurrentIndex(index)

    def setCurrentWidget(self, page):
        self.setCurrentIndex(self.indexOf(page))

    def tabText(self, index):
        """The tab's whole name (what is written on it may be shorter)."""
        return self._bar.name(index)

    def setTabText(self, index, text, caption=""):
        """The tab is of the image ``text``; ``caption`` ("13:25:00 ·
        110.74 MHz") stands for a name too long for it."""
        before = [self._bar.tabText(i) for i in range(self._bar.count())]
        self._bar.describe(index, text, caption)
        if self._several() and [self._bar.tabText(i) for i in range(self._bar.count())] != before:  # (one is not seen)
            self._relayout()

    def setTabToolTip(self, index, text):
        self._bar.setTabToolTip(index, text)

    def setTabsClosable(self, closable):
        self._bar.setTabsClosable(closable)
