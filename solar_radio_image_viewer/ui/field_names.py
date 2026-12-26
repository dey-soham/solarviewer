"""
What a field is called to who does not see it: the words in front of it, as
everyone else reads them. ui/focus_ring.py asks for them when the keys come to
a field that was given no name (``setAccessibleName``), so that a window only
names the fields that stand without words, or under a sign.
"""

from PyQt5.QtCore import QPoint, QRect, Qt
from PyQt5.QtWidgets import QAbstractSlider, QAbstractSpinBox, QComboBox, QLabel, QLineEdit

FIELDS = (QLineEdit, QAbstractSpinBox, QComboBox, QAbstractSlider)
OVER = 24  # pixels at most from a field up to the words that stand over it


def _place(widget):
    return QRect(widget.mapTo(widget.window(), QPoint(0, 0)), widget.size())


def words_for(field):
    """The words to the left of ``field`` in its row ("Line width"), with
    those before them if they only go on from there ("X range to"). Without
    any, or if they are another field's, what stands in it while it is empty
    ("Search"), or else the words right over it."""
    here = _place(field)
    before, over = [], []
    for label in field.window().findChildren(QLabel):
        words = label.text().strip()
        if not label.isVisible() or not any(map(str.isalpha, words)) or Qt.mightBeRichText(words):
            continue
        there = _place(label)
        if there.right() <= here.left() and there.top() <= here.center().y() <= there.bottom():
            before.append((there.right(), words))
        elif 0 <= here.top() - there.bottom() <= OVER and abs(there.left() - here.left()) <= OVER:
            over.append((there.bottom(), words))
    inside = field.placeholderText().rstrip("…") if isinstance(field, QLineEdit) else ""
    if before:
        *others, (edge, words) = sorted(before)
        between = QRect(QPoint(edge, here.top()), here.bottomLeft())
        if not inside or not any(
            other.isVisible() and _place(other).intersects(between)
            for other in field.window().findChildren(FIELDS) if other is not field
        ):
            return f"{others[-1][1]} {words}" if words == "to" and others else words
    return inside or (max(over)[1] if over else "")


def name_field(field):
    """Have ``field`` called by the words for it, unless it has a name."""
    if isinstance(field, FIELDS) and (not field.accessibleName() or field.property("namedByItsWords")):
        field.setAccessibleName(words_for(field))
        field.setProperty("namedByItsWords", True)
