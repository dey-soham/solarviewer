"""
The labels of a time ruler: how far apart they stand, and what they say. For
the bands of Images of the Sun (helioviewer_timeline.py) and Solar Activity
(noaa_events/day_axis.py), and the timeline under an image (ui/timeline.py).
Times are in hours.
"""

TICK_STEPS = (1 / 60, 1 / 30, 1 / 12, 1 / 6, 0.25, 0.5, 1, 2, 3, 4, 6, 12)
LABEL_ROOM = 56  # px between tick labels


def clock(hours):
    """``16:14:57``: the clock time of ``hours``, past midnight wrapped."""
    seconds = int(round(hours * 3600)) % 86400
    return f"{seconds // 3600:02d}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"


def tick_step(hours, width, steps=TICK_STEPS, room=LABEL_ROOM):
    """The first of ``steps`` with room for its labels, if ``hours`` take
    ``width`` pixels."""
    for step in steps:
        if step / hours * width >= room:
            return step
    return steps[-1]
