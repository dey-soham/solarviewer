"""
The main window's image tabs: a strip of tabs at the right end of the menu
bar ("Tab 1", a "+" after them) over a stack of pages.

``DocumentTabs`` is the stack, with the QTabWidget methods the window and
its mixins use (``addTab``, ``currentWidget``, ``tabText``...); its
``strip`` is the widget that goes in the menu bar's corner.
"""

import os

from PyQt5.QtCore import QEvent, QPoint, QRect, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QIcon, QLinearGradient, QPainter, QResizeEvent
from PyQt5.QtWidgets import (
    QActionGroup,
    QApplication,
    QHBoxLayout,
    QInputDialog,
    QMenu,
    QMenuBar,
    QStackedWidget,
    QTabBar,
    QToolButton,
    QWidget,
)

from .icons import themed_icon
from .styles import themed
from .widgets import with_widest_digits

TAB_WIDTH = 220  # at most, in pixels
FADE = 28  # of a tab cut off by an end of the strip


def tab_labels(names, captions, fits):
    """What to write on tabs of images called ``names``: the name where it
    ``fits``, else the image's caption (its time and frequency: the names of
    a series are long, and alike for all that can be read of them), else,
    where two captions are the same, the name from where they part."""
    short = [name if fits(name) or not caption else caption for name, caption in zip(names, captions)]
    labels = []
    for name, label in zip(names, short):
        alike = {other for other, its_label in zip(names, short) if its_label == label}
        if label != name and len(alike) > 1:
            shared = os.path.commonprefix(sorted(alike))
            start = max(shared.rfind(mark) for mark in "_-. ") + 1
            label = "…" + name[start:] if start > 1 else name
        labels.append(label)
    return labels


class DocumentTabBar(QTabBar):
    """The strip of tabs: flat, the open one outlined in the accent. They can
    be dragged into another order; a double-click renames one, a middle click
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
        self._settled = QTimer(self, singleShot=True, interval=300)  # (Qt lets a dropped tab glide for 250)
        self._settled.timeout.connect(self._scroll_to_open)
        self._paper = QColor()
        themed(self, self._take_colours)
        self.currentChanged.connect(self._show_crosses)
        self.tabMoved.connect(self._take_drag)

    def _take_colours(self, palette):
        self._paper = QColor(palette["surface"])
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
        menu.addAction("Rename…").triggered.connect(lambda: self.ask_name(index))
        menu.addSeparator()
        menu.addAction("Close").triggered.connect(lambda: self.tabCloseRequested.emit(index))
        others = menu.addAction("Close the others")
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
        new_text, ok = QInputDialog.getText(
            self, "Rename tab", "Name of the tab (empty: the image's own)", text=self.name(index)
        )
        if ok:
            self.rename(index, new_text.strip())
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

    def tabInserted(self, index):
        super().tabInserted(index)
        cross = self.tabButton(index, QTabBar.RightSide) or self.tabButton(index, QTabBar.LeftSide)
        if cross is not None:
            cross.setAccessibleName("Close tab")
            cross.setToolTip("Close this tab (Ctrl+W: the one shown)")
        self._show_crosses()

    def tabRemoved(self, index):
        super().tabRemoved(index)
        self._show_crosses()

    def paintEvent(self, event):
        """A tab that an end of the strip cuts off fades out towards it."""
        super().paintEvent(event)
        last = self.width() - 1
        clear = QColor(self._paper)
        clear.setAlpha(0)
        for edge, inwards in ((0, 1), (last, -1)):
            tab = self.tabRect(self.tabAt(QPoint(edge, self.height() // 2)))
            cut = -tab.left() if edge == 0 else tab.right() - last
            if tab.isValid() and cut > 2:  # (more than the space beside a tab)
                fade = QLinearGradient(edge, 0, edge + inwards * FADE, 0)
                fade.setColorAt(0, self._paper)
                fade.setColorAt(1, clear)
                left = 0 if edge == 0 else self.width() - FADE
                QPainter(self).fillRect(QRect(left, 0, FADE, self.height()), fade)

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

    def refresh_labels(self):
        room = TAB_WIDTH - 60  # (the paddings and the close button)
        fits = lambda text: self.fontMetrics().horizontalAdvance(text) <= room  # noqa: E731
        known = [self._known(index) for index in range(self.count())]
        labels = tab_labels([k["name"] for k in known], [k["caption"] for k in known], fits)
        for index, (k, label) in enumerate(zip(known, labels)):
            label = (k["given"] or label).replace("&", "&&")  # (not a mnemonic)
            if label != self.tabText(index):
                self.setTabText(index, label)
            words = [k["name"], k["caption"] if k["caption"] != k["name"] else ""]
            self.setTabToolTip(index, "\n".join(word for word in words if word))

    def tabSizeHint(self, index):
        size, metrics, text = super().tabSizeHint(index), self.fontMetrics(), self.tabText(index)
        own, widest = (metrics.size(Qt.TextShowMnemonic, words).width() for words in (text, with_widest_digits(metrics, text)))
        # (its own can be the wider: a letter draws some digits closer to it, "T4" more than "T2")
        return QSize(min(size.width() + max(0, widest - own), TAB_WIDTH), size.height())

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
    over the menus."""

    def sizeHint(self):
        hint = super().sizeHint()
        return QSize(min(hint.width(), self.maximumWidth()), hint.height())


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
        layout = QHBoxLayout(self.strip)
        layout.setContentsMargins(0, 0, 4, 0)
        layout.setSpacing(2)
        # The tabs keep to the right, against the + (a strip wider than
        # its tabs, as at the start, leaves its spare room on the left)
        layout.addStretch()
        self._bar = DocumentTabBar(self.strip)
        layout.addWidget(self._bar)
        self.all_tabs_button = self._button("All open tabs", "All open tabs", 16)
        self.all_tabs_button.clicked.connect(self._show_all_tabs)
        self.all_tabs_button.hide()  # (while they fit)
        self.add_tab_button = self._button("New tab", "New tab (Ctrl+N)", 22)
        layout.addWidget(self.all_tabs_button)
        layout.addWidget(self.add_tab_button)
        self.refresh_theme()

        self._bar.currentChanged.connect(self._show_current)
        self._bar.tabCloseRequested.connect(self.tabCloseRequested)
        self._bar.renamed.connect(self.renamed)
        self._bar.tabMoved.connect(self._move_page)

    def _button(self, name, tip, icon):
        button = QToolButton(self.strip)
        button.setToolTip(tip)
        button.setAccessibleName(name)
        button.setFixedSize(28, 28)
        button.setIconSize(QSize(icon, icon))
        button.setCursor(Qt.PointingHandCursor)
        return button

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
        for index in range(self._bar.count()):
            label, name = self._bar.tabText(index), self.tabText(index).replace("&", "&&")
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
        parent = self.strip.parentWidget()
        if parent is None:
            return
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
        least = self.add_tab_button.width() + 120  # the + and one tab
        room = max(least, room)
        needs = self._bar.sizeHint().width() + self.add_tab_button.width() + 6  # (the strip's own margins)
        self.all_tabs_button.setVisible(needs > room)
        self.strip.setMaximumWidth(room)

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
        if [self._bar.tabText(i) for i in range(self._bar.count())] != before:
            self._relayout()

    def setTabToolTip(self, index, text):
        self._bar.setTabToolTip(index, text)

    def setTabsClosable(self, closable):
        self._bar.setTabsClosable(closable)

    def refresh_theme(self):
        """The icons of the buttons are pictures of the theme (the crosses come with the role)."""
        self.add_tab_button.setIcon(QIcon(themed_icon("add_tab_default.png")))
        self.all_tabs_button.setIcon(QIcon(themed_icon("tab_list.svg")))
