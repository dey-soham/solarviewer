"""
The choice of what is shown of the light: one track with the Stokes parameters
that the image has (I, Q, U, V) and, as its last word, what can be worked out
of them: linear polarization, the ratios and the angle, and the correlation
planes the image holds (RR, LL, XX...), in a list that says what each is.

That list is the one QComboBox the rest of the program reads and sets
(``stokes_combo``): it holds every product, under the names the program has for
them ("Vfrac"), and the letters follow it. The user reads "V/I"
(:func:`product_name`). While a letter is chosen the box just says "More", and
its list leaves out the four that are on the track.
"""

from PyQt5.QtCore import QRectF, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFontMetrics, QPainter
from PyQt5.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStyle,
    QStyleOptionComboBox,
    QStylePainter,
    QWidget,
)

from ..processing.stokes import CORRELATIONS, missing_planes
from .icons import draw_icon
from .item_delegates import NOTE_ROLE, SHOWN_ROLE
from .styles import FONT_BODY, RADIUS_S, SPACE_M, SPACE_S, text_font, theme_manager
from .widgets import segmented

BASE = ("I", "Q", "U", "V")
DERIVED = ("L", "Lfrac", "Vfrac", "Q/I", "U/I", "U/V", "PANG")
PRODUCTS = BASE + DERIVED
_NAMES = {"Lfrac": "L/I", "Vfrac": "V/I", "PANG": "Angle"}
# What each is, as its tooltip says; and, but for how it is worked out, the list
MEANINGS = {
    "I": "Stokes I: the total intensity",
    "Q": "Stokes Q: linear polarization, at 0° and 90°",
    "U": "Stokes U: linear polarization, at 45° and 135°",
    "V": "Stokes V: circular polarization",
    "L": "Linear polarization: √(Q² + U²)",
    "Lfrac": "How much of the light is linearly polarized: L / I",
    "Vfrac": "How much of the light is circularly polarized: V / I",
    "Q/I": "Stokes Q as a part of I",
    "U/I": "Stokes U as a part of I",
    "U/V": "Stokes U over V",
    "PANG": "Which way the light is polarized, in degrees: ½ arctan(U / Q)",
}


def product_name(product):
    """How the user reads the ``product`` of the Stokes parameters: "V/I" for
    Vfrac, "Angle" for PANG."""
    return _NAMES.get(product, product)


def _in_small(product):
    name, _, how = MEANINGS.get(product, f"The correlation {product} as it was measured").partition(": ")
    return how[:1].upper() + how[1:] if product in BASE else name


def offer_products(combo, available):
    """Offer, of the products in ``combo``, those the planes ``available``
    (as get_available_stokes lists them) give; the others are greyed, and
    say what they lack. Quietly: a change to the current item is a change
    of the combo's text to Qt."""
    was_blocked = combo.blockSignals(True)
    try:
        for index in range(combo.count()):
            item, name = combo.model().item(index), combo.itemText(index)
            missing = " or ".join(missing_planes(name, available))
            item.setEnabled(not missing)
            item.setToolTip(f"This image has no Stokes {missing}" if missing else MEANINGS.get(name, f"The correlation {name}"))
            item.setData(f"No Stokes {missing} in the file" if missing else _in_small(name), NOTE_ROLE)
            item.setData(product_name(name), SHOWN_ROLE)
    finally:
        combo.blockSignals(was_blocked)


def offer_correlations(combo, fixed, available):
    """Put the correlation planes among ``available`` (RR, LL, XX..., as
    get_available_stokes lists them) in ``combo`` after its ``fixed`` first
    items, in place of the previous image's. Quietly: the caller sets the
    product shown afterwards. Returns whether the items changed."""
    wanted = [label for label in available if label in CORRELATIONS]
    held = [combo.itemText(i) for i in range(fixed, combo.count())]
    if wanted == held:
        return False
    was_blocked = combo.blockSignals(True)
    try:
        for index in range(combo.count() - 1, fixed - 1, -1):
            combo.removeItem(index)
        combo.addItems(wanted)
    finally:
        combo.blockSignals(was_blocked)
    return True


class ProductCombo(QComboBox):
    """A box of the products. Its texts are the names that the program has for
    them; what is read on it and in its list are those for the user."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.addItems(list(PRODUCTS))
        offer_products(self, PRODUCTS)

    def paintEvent(self, _event):
        painter = QStylePainter(self)
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        option.currentText = product_name(option.currentText)
        painter.drawComplexControl(QStyle.CC_ComboBox, option)
        painter.drawControl(QStyle.CE_ComboBoxLabel, option)


class _More(ProductCombo):
    """The last word on the track: the product that is shown, if it has no
    letter there, or "More". ``on_set`` is called with the current text after
    every set of the current item, even one made with signals blocked (the
    loaders set the shown product that way, and the letters must still follow; a
    signal of this box's own would be blocked too)."""

    ARROW = 14

    def __init__(self, on_set, parent=None):
        super().__init__(parent)
        self._on_set = on_set
        self._open = False
        self.offers = True  # whether there is anything in its list to choose

    def setCurrentText(self, text):
        super().setCurrentText(text)
        self._on_set(self.currentText())

    def setCurrentIndex(self, index):
        super().setCurrentIndex(index)
        self._on_set(self.currentText())

    def said(self):
        return "More" if self.currentText() in BASE else product_name(self.currentText())

    def sizeHint(self):
        """As wide as its longest word, whichever is chosen."""
        font = QFontMetrics(text_font(FONT_BODY, "medium"))
        words = ["More", *(product_name(self.itemText(index)) for index in range(len(BASE), self.count()))]
        return QSize(SPACE_M + max(map(font.horizontalAdvance, words)) + 4 + self.ARROW + SPACE_S, 24)

    minimumSizeHint = sizeHint

    def showPopup(self):
        self._open = True
        super().showPopup()

    def hidePopup(self):
        super().hidePopup()
        self._open = False
        self.update()

    def keyPressEvent(self, event):
        """Up and Down open the list: one does not see what comes before "More"."""
        if event.key() in (Qt.Key_Up, Qt.Key_Down, Qt.Key_Return, Qt.Key_Enter):
            self.showPopup()
        else:
            super().keyPressEvent(event)

    def enterEvent(self, event):
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event):
        """On the track that ui.controls paints, as the letters are."""
        painter, palette = QPainter(self), theme_manager.palette
        painter.setRenderHint(QPainter.Antialiasing)
        offered, on = self.isEnabled() and self.offers, self.currentText() not in BASE
        if self._open and not on:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(palette["fill_hover"]))
            painter.drawRoundedRect(QRectF(self.rect()), RADIUS_S, RADIUS_S)
        painter.setFont(text_font(FONT_BODY, "medium"))
        painter.setPen(QColor(palette["text_off" if not offered else "text" if on or self.underMouse() or self._open else "text_2"]))
        painter.drawText(QRectF(SPACE_M, 0, self.width(), self.height()), Qt.AlignVCenter | Qt.AlignLeft, self.said())
        arrow = QRectF(self.width() - SPACE_S - self.ARROW, (self.height() - self.ARROW) / 2, self.ARROW, self.ARROW)
        draw_icon(painter, "chevron-down", arrow, palette["text_3" if offered else "text_off"])


class StokesPicker(QWidget):
    """The track. ``combo`` is the QComboBox to read and set. ``productShown``
    is emitted with the product after every set of it, quiet ones included (the
    combo's own signals are blocked while a loader sets it)."""

    productShown = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.combo = _More(self._follow)
        self.combo.setAccessibleName("More Stokes products")
        self.combo.setToolTip("What can be made of the Stokes planes: linear polarization, ratios, the polarization angle")
        # Its list is of what the letters do not offer (the items stay, for the
        # program to read and set)
        for row in range(len(BASE)):
            self.combo.view().setRowHidden(row, True)

        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._buttons = {}
        for name in BASE:
            button = QPushButton(name)
            button.setCheckable(True)
            button.setFixedWidth(button.fontMetrics().horizontalAdvance("W") + 2 * SPACE_M)
            button.clicked.connect(lambda _=False, n=name: self.combo.setCurrentText(n))
            self._group.addButton(button)
            self._buttons[name] = button
        self._track = segmented(list(self._buttons.values()))
        self._track.take_rest(self.combo, lambda: self.combo.currentText() not in BASE)
        layout.addWidget(self._track)
        self._only = QLabel()  # where there is nothing to choose from
        self._only.hide()
        layout.addWidget(self._only)

        self.combo.currentTextChanged.connect(self._follow)
        self.combo.model().dataChanged.connect(lambda *_: self._follow_enabled())
        self._follow(self.combo.currentText())
        self._follow_enabled()

    def offer_correlations(self, available):
        """The list offers the correlation planes among ``available`` after the
        products (see the module's offer_correlations)."""
        if offer_correlations(self.combo, len(PRODUCTS), available):
            self.combo.updateGeometry()
            self._follow(self.combo.currentText())

    def offer_none(self, reason):
        """Every product greyed, for ``reason`` (there is no image)."""
        was_blocked = self.combo.blockSignals(True)
        for index in range(self.combo.count()):
            item = self.combo.model().item(index)
            item.setEnabled(False)
            item.setToolTip(reason)
        self.combo.blockSignals(was_blocked)

    def _follow(self, text):
        """The letter of the current product is the one on."""
        self._group.setExclusive(False)
        for name, button in self._buttons.items():
            button.setChecked(name == text)
        self._group.setExclusive(True)
        self._track.follow()
        self._follow_enabled()
        self.productShown.emit(text)

    def _follow_enabled(self):
        """The letters of the parameters that the image has are there, and say
        what they are; so is one that is chosen all the same. Where nothing can
        be chosen all are, greyed, and say why. Of a single one it is a word."""
        model, shown = self.combo.model(), self.combo.currentText()
        offered = [self.combo.itemText(index) for index in range(self.combo.count()) if model.item(index).isEnabled()]
        for index, name in enumerate(BASE):
            button = self._buttons[name]
            button.setEnabled(name in offered)
            button.setToolTip(model.item(index).toolTip())
            button.setVisible(not offered or name in offered or name == shown)
        self.combo.offers = any(name not in BASE for name in offered)
        self.combo.update()
        single = offered == [shown]
        self._only.setText(product_name(shown))
        self._only.setToolTip(MEANINGS.get(shown, ""))
        self._only.setVisible(single)
        self._track.setVisible(not single)
