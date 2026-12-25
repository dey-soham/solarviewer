"""
The main window's image tabs: a strip of tabs at the right end of the menu
bar ("Tab 1", a "+" after them) over a stack of pages.

``DocumentTabs`` is the stack, with the QTabWidget methods the window and
its mixins use (``addTab``, ``currentWidget``, ``tabText``...); its
``strip`` is the widget that goes in the menu bar's corner.
"""

import os

from PyQt5.QtCore import QEvent, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QIcon, QResizeEvent
from PyQt5.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QInputDialog,
    QMenuBar,
    QStackedWidget,
    QTabBar,
    QToolButton,
    QWidget,
)

from .icons import themed_icon

TAB_WIDTH = 220  # at most, in pixels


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
    """The strip of tabs: flat, each outlined in the accent while open;
    double-click renames one. Each tab knows its image's name and caption
    (``describe``) and shows what tells it from the others."""

    renamed = pyqtSignal(int)  # by the user

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("DocumentTabs")
        self.setDrawBase(False)
        self.setExpanding(False)
        self.setUsesScrollButtons(True)
        self.setElideMode(Qt.ElideMiddle)
        self.setTabsClosable(True)
        self.setFocusPolicy(Qt.NoFocus)

    def mouseDoubleClickEvent(self, event):
        index = self.tabAt(event.pos())
        if index >= 0:
            # A modal dialog rather than in-place editing (which crashed)
            new_text, ok = QInputDialog.getText(
                self, "Rename tab", "Name of the tab (empty: the image's own)", text=self.name(index)
            )
            if ok:
                self.rename(index, new_text.strip())
                self.renamed.emit(index)
        super().mouseDoubleClickEvent(event)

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
        size = super().tabSizeHint(index)
        return QSize(min(size.width(), TAB_WIDTH), size.height())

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
        self.add_tab_button = QToolButton(self.strip)
        self.add_tab_button.setToolTip("New tab (Ctrl+N)")
        self.add_tab_button.setAccessibleName("New tab")
        self.add_tab_button.setFixedSize(28, 28)
        self.add_tab_button.setIconSize(QSize(22, 22))
        self.add_tab_button.setCursor(Qt.PointingHandCursor)
        layout.addWidget(self.add_tab_button)
        self._watched = None  # the strip's parent, watched for resizes
        self.refresh_theme()

        self._bar.currentChanged.connect(self._show_current)
        self._bar.tabCloseRequested.connect(self.tabCloseRequested)
        self._bar.renamed.connect(self.renamed)

    def _show_current(self, index):
        if 0 <= index < self.count():
            super().setCurrentIndex(index)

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
        tabs scroll within it), so many tabs never push the menus out."""
        if isinstance(parent, QMenuBar):
            menus_end = max(
                (parent.actionGeometry(action).right() for action in parent.actions()),
                default=0,
            )
            room = parent.width() - menus_end - 24
        else:
            room = parent.width() - 24
        least = self.add_tab_button.width() + 120  # the + and one tab
        self.strip.setMaximumWidth(max(least, room))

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
        """The add icon is a picture of the theme (the close icons come with the role)."""
        self.add_tab_button.setIcon(QIcon(themed_icon("add_tab_default.png")))
