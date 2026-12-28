"""
What Undo and Redo are about, in words for the menu: "delete region", "draw
arrow". What a pane keeps of a change is how things were before it
(tools/annotations.py): what was done shows in what is otherwise since.
"""

from functools import partial

from ..tools.annotation_model import SHAPE
from ..tools.measuring import PROFILE, RULER

# What a change to a line is called, by what the history calls it: (the name, the line now)
LINES = {
    "Line": ("line", lambda pane: pane.distance_line),
    "Ruler": ("ruler", lambda pane: pane._measured_line(RULER)),
    "Profile": ("profile", lambda pane: pane._measured_line(PROFILE)),
}
SHAPES = {"rectangle": "box", "square": "box", "ellipse": "oval", "circle": "circle"}


def deed(pane, back=True):
    """What was done last on ``pane``, which Undo takes back; or, without
    ``back``, what was taken back last, which Redo does again. "" for nothing."""
    source, change = pane._last_change("_annot_undo" if back else "_annot_redo")
    if change is None:
        return ""
    if change.what == "Region":
        words, now = _of_regions, source._regions_as_they_are(change.kept[0])
    elif change.what in LINES:
        name, line_of = LINES[change.what]
        words, now = partial(_of_line, name), line_of(source)
    else:
        words, now = _of_annotations, source.annotation_lists()
    return words(change.kept, now) if back else words(now, change.kept)


def _some(verb, count, one):
    return f"{verb} {one}" if count == 1 else f"{verb} {count:,} {one}s"


def _of_regions(before, after):
    """``before`` and ``after``: ({key: a Region, None for one there was not}, which was selected)."""
    pairs = [(before[0][key], after[0][key]) for key in before[0]]
    drawn = sum(was is None and now is not None for was, now in pairs)
    gone = sum(was is not None and now is None for was, now in pairs)
    if drawn or gone:
        return _some("draw", drawn, "region") if drawn else _some("delete", gone, "region")
    there = [(was, now) for was, now in pairs if was is not None and now is not None]
    if any(was.name != now.name for was, now in there):
        return "rename region"
    moved = all(was.box[2:] == now.box[2:] for was, now in there)
    return "move region" if moved else "change region"


def _of_line(name, before, after):
    return f"{'draw' if before is None else 'delete' if after is None else 'change'} {name}"


def _name(kind, annotation):
    """What an annotation is called: "text", "arrow", "box", "oval", "circle"."""
    return SHAPES.get(annotation.get("type"), "shape") if kind == SHAPE else kind


def _of_annotations(before, after):
    """``before`` and ``after``: {kind: the annotations of it}."""
    for verb, less, more in (("draw", before, after), ("delete", after, before)):
        extra = {kind: len(more[kind]) - len(less[kind]) for kind in more}
        count = sum(number for number in extra.values() if number > 0)
        if count == 1:
            kind = next(kind for kind, number in extra.items() if number > 0)
            return f"{verb} {_name(kind, next(item for item in more[kind] if item not in less[kind]))}"
        if count:
            return _some(verb, count, "annotation")
    for kind in after:
        for was, now in zip(before[kind], after[kind]):
            if was != now:
                return f"change {_name(kind, now)}"
    return "change annotation"
