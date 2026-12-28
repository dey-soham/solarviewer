"""
The panel of a profile, over the picture it is of: the plot of the values along
the cut, which follows that while it is dragged and from image to image, what
the values come to, and what can be made of them.
"""

import csv
import logging
import math

import numpy as np
from PyQt5.QtCore import QPoint, QPointF, QRect, QSettings, QSize, Qt
from PyQt5.QtGui import QColor, QPainter, QPen
from PyQt5.QtWidgets import (
    QAbstractButton,
    QApplication,
    QBoxLayout,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
)

from ..core.floating import LEAST_FOOT, Floating, covered, middle_of
from ..processing.figure_files import KINDS, write_figure
from ..processing.sky_view import position_text
from ..processing.workers import reason
from ..shape_annotations import pixel_scales_deg
from ..ui.card import Card
from ..ui.controls import Switch
from ..ui.errors import show_error
from ..ui.icons import set_icon
from ..ui.messages import toast
from ..ui.product_names import product_words
from ..ui.saving import ask_save_path
from ..ui.styles import SPACE_L, SPACE_M, SPACE_S, SPACE_XS, set_hand_cursor, set_tone, theme_manager
from ..ui.widgets import DecimalSpinBox, ElidedLabel, link_button, segmented
from ..utils.saved_settings import saved
from ..utils.whole_files import whole_file
from .measuring import PROFILE, ends_of, point_text
from .place_fields import FRAMES, PlaceFields, frame_of
from .profile import measure
from .profile_plot import Kept, ProfileCurve, number_shown, profile_figure

logger = logging.getLogger(__name__)

GAUSSIAN, SIZE, PIXELS = "profile/gaussian", "profile/size", "profile/pixels"  # settings
USUAL, LEAST = QSize(520, 330), QSize(440, 268)
LOW = QSize(620, 200)  # the least with the numbers beside the curve
BESIDE = 96  # pixels for a number there: the curve stands still while they change
LINES = 2  # pixels between the lines of its numbers
GRIP = 14  # pixels at the lower right corner that change its size
AWAY = 12  # from the edges of the pane, and what the pointer at work keeps from it
FOOT = 20  # from its lower edge, where the name of the axis is: whole under it ...
LOW_FOOT = LEAST_FOOT  # ... or hidden, all of it, by a low one, which has no room to give away

NUMBERS = (  # what the values come to
    ("Peak", "The highest value along the cut"),
    ("Mean", "Of all values along the cut"),
    ("FWHM", "The full width of the peak, halfway between the lowest and the highest value of the cut"),
    ("Lowest", "The lowest value along the cut"),
    ("Standard deviation", "Of all values along the cut"),
    ("Points", "How many values there are: they are a pixel or a little less apart"),
)


class ProfilePanel(Floating):
    """The panel of the cut of ``pane``. It stands in the corner of the picture
    where it covers the least of the cut, lower than it was made where it has to
    be, or beside a picture too small for it, until it is dragged elsewhere by its
    ground. Its lower right corner changes its size: made low it has the numbers
    beside the curve."""

    def __init__(self, pane):
        super().__init__(pane.page)
        self.setObjectName("ProfilePanel")
        self.follow(pane)
        self.profile = self.found = None
        self.kept = None  # the profile that stays in the plot, for the next ones to be compared with
        self._of = None  # what it was measured of: the image's values, and all that makes the profile
        self._more = 0  # pixels it is higher by, for the lines on the Gaussian and on the curve that is kept
        self._sizing = None  # its size and where the mouse was as that took its corner
        self._low = None  # whether its numbers are beside the curve
        self._stood_by = None  # the picture and the room in the pane as it went to its place
        self.setMouseTracking(True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE_M, SPACE_S, SPACE_M, SPACE_S)
        layout.setSpacing(SPACE_XS)
        layout.addLayout(self._build_head())
        self.curve = ProfileCurve()
        self.curve.read.connect(self._point_read)
        self._middle = QBoxLayout(QBoxLayout.TopToBottom)
        self._middle.addWidget(self.curve, 1)
        self._middle.addLayout(self._build_numbers())
        layout.addLayout(self._middle, 1)
        layout.addLayout(self._build_lines())
        layout.addLayout(self._build_foot())
        set_hand_cursor(self)
        for button in self.findChildren(QAbstractButton):
            button.setFocusPolicy(Qt.TabFocus)  # (a click leaves the keys to the picture)
        kept = QSettings("SolarViewer", "SolarViewer").value(SIZE)
        self._wanted = kept if isinstance(kept, QSize) else USUAL  # its size as it was made, without those lines
        self._stands = self._wanted  # and as it stands, which may be lower
        self._take_size(self._wanted)
        pane.destroyed.connect(self.deleteLater)

    # --------------------------------------------------------- how it is made
    def _build_head(self):
        head = QHBoxLayout()
        head.setSpacing(SPACE_XS)
        heading = QLabel("Profile")
        heading.setObjectName("Heading")
        self.caption = ElidedLabel("", "Caption", mode=Qt.ElideRight)
        self.keep_button = QPushButton("Keep")
        self.keep_button.setObjectName("GhostButton")
        self.keep_button.setCheckable(True)
        self.keep_button.setToolTip("Keep this curve in grey, to compare the next ones with it. Press again to let it go")
        self.keep_button.toggled.connect(self._keep)
        self.copy_button = QPushButton("Copy")
        self.copy_button.setObjectName("GhostButton")
        self.copy_button.setToolTip("Copy the values and where they are: a spreadsheet takes them as cells")
        self.copy_button.clicked.connect(self.copy)
        self.save_button = QPushButton("Save")
        self.save_button.setObjectName("NavButton")
        self.save_button.setProperty("opens", "true")
        self.save_button.setToolTip("Save the values as a table, or the plot as a figure")
        menu = QMenu(self.save_button)
        menu.addAction("Data…", self.save_data)
        menu.addAction("Figure…", self.save_figure)
        self.save_button.setMenu(menu)
        self.close_button = QToolButton()
        self.close_button.setObjectName("RowButton")
        self.close_button.setToolTip("Remove the profile and its line. Undo brings them back")
        self.close_button.setAccessibleName("Remove the profile")
        set_icon(self.close_button, "x", 16)
        self.close_button.clicked.connect(lambda: self.pane.remove_line(PROFILE))
        head.addWidget(heading)
        head.addSpacing(SPACE_XS)
        head.addWidget(self.caption, 1)
        for button in (self.keep_button, self.copy_button, self.save_button, self.close_button):
            head.addWidget(button)
        return head

    def _build_numbers(self):
        """What the values come to."""
        grid = self._grid = QGridLayout()
        grid.setHorizontalSpacing(SPACE_S)
        grid.setVerticalSpacing(LINES)
        self.numbers, self._keys = {}, {}
        for name, tip in NUMBERS:
            key, value = self._keys[name], self.numbers[name] = QLabel(name, self), QLabel(self)
            key.setObjectName("Caption")
            key.setToolTip(tip)
            value.setTextInteractionFlags(Qt.TextSelectableByMouse)
        return grid

    def _build_lines(self):
        """What there is to say of the Gaussian, and of the curve that is kept."""
        lines = QVBoxLayout()
        lines.setSpacing(LINES)
        self.fit_said, self.kept_said = (ElidedLabel("", "Caption", mode=Qt.ElideRight) for _ in range(2))
        for said in (self.fit_said, self.kept_said):
            said.hide()
            lines.addWidget(said)
        return lines

    def _build_foot(self):
        foot = QHBoxLayout()
        foot.setSpacing(SPACE_S)
        name = QLabel("Width")
        name.setObjectName("Label")
        self.width_box = QSpinBox()
        self.width_box.setRange(1, 199)
        self.width_box.setSuffix(" px")
        self.width_box.setToolTip("Of the cut, in pixels of the image: the values are the means across it")
        self.width_box.setValue(self.pane.profile_width)
        self.width_box.valueChanged.connect(self.pane.set_profile_width)
        name.setBuddy(self.width_box)
        self.gaussian_switch = Switch("Gaussian")
        self.gaussian_switch.setToolTip("Fit a Gaussian on a constant background to the values")
        self.gaussian_switch.setChecked(saved(GAUSSIAN, False))
        self.gaussian_switch.toggled.connect(self._gaussian_wanted)
        self.place_button = link_button("Position…", lambda: self.show_position())
        self.place_button.setToolTip("Type where the cut is")
        self.time_button = link_button("Over time…", lambda: self.pane.profile_over_time())
        self.time_button.setToolTip("The values along this line in all images of the folder: a time–distance map")
        foot.addWidget(name)
        foot.addWidget(self.width_box)
        foot.addSpacing(SPACE_S)
        foot.addWidget(self.gaussian_switch)
        foot.addStretch()
        foot.addWidget(self.place_button)
        foot.addWidget(self.time_button)
        foot.addSpacing(SPACE_S)
        return foot

    # ------------------------------------------------------------ what it shows
    def show_cut(self):
        """The cut of the pane, on the image as it is now."""
        pane, cut = self.pane, self.pane._profile_cut
        if self.parentWidget() is not pane.page._grid_host:
            self.setParent(pane.page._grid_host)  # (the pane went to another tab)
        if cut is None or not self.picture_seen():
            self.hide()
            return
        self._take_values(cut)
        if not self.isVisible():
            self.place()
            self.show()
            self.raise_()
            if pane.page.tool_card is not None:
                pane.page.tool_card.raise_()

    def picture_changed(self):
        if self.pane._nav_axes() is None:
            return  # (an image is on its way: with its plot comes the profile)
        if not self.isVisible() or not self.picture_seen():
            self.show_cut()
        if self.isVisible():
            self.place()

    def _take_values(self, cut):
        pane = self.pane
        known = (
            ends_of(cut), cut["radial"], pane.profile_width, pane.shown_title(), pane.stokes_combo.currentText(),
            pane.value_unit(),
        )
        of = pane.current_image_data, pane.current_wcs
        if self._of is not None and self._of[1] == known and all(was is now for was, now in zip(self._of[0], of)):
            return
        self._of = of, known
        self.profile = pane.make_profile(cut)
        if self.width_box.value() != pane.profile_width:  # (a session, or a script, has set it)
            self.width_box.setValue(pane.profile_width)
        self._show_values()

    def _show_values(self):
        from ..core.compare import pane_caption

        profile, found = self.profile, measure(self.profile, self.gaussian_switch.isChecked())
        self.found = found
        self.curve.show_profile(profile, found, self.kept)
        words = pane_caption(self.pane) if self.pane.shown_composite() is None else self.pane.own_label()
        self.caption.setFullText(" · ".join(filter(None, [*reversed(words.split(" · ")), product_words(profile.stokes)])))
        self.caption.setToolTip(profile.title)
        values = profile.values[np.isfinite(profile.values)]
        text = dict.fromkeys(self.numbers, "—")
        text["Points"] = f"{len(profile.values):,}"
        if len(values):
            for name, value in (
                ("Peak", values.max()), ("Lowest", values.min()), ("Mean", values.mean()),
                ("Standard deviation", values.std()),
            ):
                text[name] = number_shown(value)
        if found.peak is not None:
            text["FWHM"] = f"{number_shown(found.peak[2] - found.peak[1])} {profile.unit}"
        for name, label in self.numbers.items():
            label.setText(text[name])
        self.numbers["FWHM"].setToolTip(f"None: {found.no_peak}" if found.no_peak else "")
        self.fit_said.setVisible(self.gaussian_switch.isChecked())
        self.fit_said.setFullText(self._fit_in_words())
        self.kept_said.setVisible(self.kept is not None)
        if self.kept is not None:
            self.kept_said.setFullText(self._kept_in_words())
        self._make_room()

    def _make_room(self):
        """The lines under the numbers take nothing from the plot: the panel is
        so much higher."""
        heights = [said.sizeHint().height() + LINES for said in (self.fit_said, self.kept_said) if not said.isHidden()]
        more = sum(heights) + SPACE_XS - LINES if heights else 0
        if more == self._more:
            return
        by, self._more = more - self._more, more
        self._take_size(self._stands)
        if not self.isVisible():
            return
        up = self._free is None and self.geometry().center().y() > self._room().center().y()
        self.put(self.kept_in(self.pos() - QPoint(0, by if up else 0)))
        if self._free is not None:
            self.stay_here()

    def _take_size(self, size):
        """``size``, or the next it can have, without those lines: the numbers are
        beside the curve where they have no room under it, and there is some there."""
        low = size.height() < LEAST.height() and size.width() >= LOW.width()
        least = (LOW if low else LEAST) + QSize(0, self._more)
        self.setMinimumSize(least)
        if low is not self._low:
            self._low = low
            self._middle.setDirection(QBoxLayout.LeftToRight if low else QBoxLayout.TopToBottom)
            self._middle.setSpacing(SPACE_L if low else SPACE_XS)
            for place, name in enumerate(self.numbers):  # (in rows of three; or in one column, the pairs together)
                row, column = divmod(place, 3)
                at = (2 * column + row, 0) if low else (row, 2 * column)
                self._grid.addWidget(self._keys[name], *at)
                self._grid.addWidget(self.numbers[name], at[0], at[1] + 1)
            self._grid.setColumnMinimumWidth(1, BESIDE if low else 0)
            for column in (1, 3, 5):
                self._grid.setColumnStretch(column, 0 if low else 1)
        self.resize((size + QSize(0, self._more)).expandedTo(least))

    def _fit_in_words(self):
        gaussian, profile = self.found.gaussian, self.profile
        if gaussian is None:
            return f"No Gaussian: {self.found.no_gaussian}"
        return "Gaussian: " + ", ".join(
            f"{name} {number_shown(value)} ± {number_shown(error, 2)} {unit}".rstrip()
            for name, (value, error), unit in (
                ("FWHM", gaussian.width, ""), ("centre", gaussian.centre, profile.unit),
                ("height", gaussian.height, profile.value_unit),
            )
        )

    def _kept_in_words(self):
        """What the grey curve is of, and what its peak comes to."""
        profile, found = self.kept.profile, self.kept.found
        if not self.kept.goes_with(self.profile):
            own = profile.quantity + (f" in {profile.value_unit}" if profile.value_unit else "")
            return f"Kept, of other axes ({own}): {self.kept.words}"
        values = profile.values[np.isfinite(profile.values)]
        numbers = [f"peak {number_shown(values.max())}"] if len(values) else []
        if found.peak is not None:
            numbers.append(f"FWHM {number_shown(found.peak[2] - found.peak[1])} {profile.unit}")
        return ", ".join([f"Kept, in grey: {self.kept.words}", *numbers])

    def log_full_width(self):
        """The width measured, as a table in the log console."""
        if self.found.peak is None:
            return
        (half, left, right), values, unit = self.found.peak, self.profile.values, self.profile.unit
        print("\n" + "=" * 50)
        print("         FLUX PROFILE FWHM MEASUREMENT")
        print("=" * 50)
        for name, value in (
            ("Max Value", np.nanmax(values)), ("Min Value", np.nanmin(values)), ("Half Maximum", half),
        ):
            print(f"  {name:<20} {value:>15.6g}")
        for name, value in (("Left Position", left), ("Right Position", right), ("FWHM", right - left)):
            print(f"  {name:<20} {value:>15.3f} {unit}")
        print("=" * 50 + "\n")

    # ------------------------------------------------------- what is done with it
    def _gaussian_wanted(self, on):
        QSettings("SolarViewer", "SolarViewer").setValue(GAUSSIAN, on)
        if self.profile is not None:
            self._show_values()

    def _keep(self, on):
        """The curve as it is now stays in the plot, or no longer does."""
        self.kept = Kept(self.profile, self.found, self.caption.fullText()) if on and self.profile is not None else None
        if self.profile is not None:
            self._show_values()

    def _point_read(self, part):
        """The pointer is on the plot: the place it reads is marked on the picture."""
        self.pane.point_read = part
        if self.pane._measure_layer is not None:
            self.pane._measure_layer.refresh()

    def _columns(self):
        """The table: [(its name in a file, its title for a spreadsheet, the numbers)]."""
        profile = self.profile
        x1, y1, x2, y2 = profile.ends
        count, unit = len(profile.values), profile.value_unit
        columns = [
            (f"Distance_{profile.unit}", f"Distance ({profile.unit})", profile.distances),
            (
                "_".join(part for part in (profile.quantity.replace(" ", "_"), unit) if part),
                f"{profile.quantity} ({unit})" if unit else profile.quantity, profile.values,
            ),
            ("X_pixel", "X (pixel)", np.linspace(x1, x2, count)),
            ("Y_pixel", "Y (pixel)", np.linspace(y1, y2, count)),
        ]
        if profile.sky_ends is None:
            return columns
        try:
            sky = self.pane.sky_along(profile)
        except Exception:
            logger.info("The profile's table is without the sky: a point of the cut is off it", exc_info=True)
            return columns
        first, second, sky_unit = profile.sky_axes
        return columns + [
            (f"{name.replace(' ', '')}_{sky_unit}", f"{name} ({sky_unit})", sky[:, axis])
            for axis, name in enumerate((first, second))
        ]

    def copy(self):
        """The table, for a spreadsheet."""
        columns = self._columns()
        lines = ["\t".join(title for _name, title, _values in columns)]
        rows = zip(*(values.tolist() for _name, _title, values in columns))
        lines += ["\t".join("" if value != value else f"{value:.9g}" for value in row) for row in rows]
        QApplication.clipboard().setText("\n".join(lines) + "\n")
        self.pane.show_status_message(f"Copied the profile: {len(lines) - 1} points")

    def save_data(self):
        """The values with their distance, pixel and place on the sky, as a CSV file."""
        profile = self.profile
        path, _ = ask_save_path(self.window(), "Save the profile", f"{profile.stem}.csv", "CSV files (*.csv)", ".csv")
        if not path:
            return
        columns = self._columns()
        x1, y1, x2, y2 = profile.ends
        head = [f"Profile from ({x1:.1f}, {y1:.1f}) to ({x2:.1f}, {y2:.1f})"]
        if profile.width > 1:
            head.append(f"Means across {profile.width} pixels")
        if self.found.gaussian is not None:
            head.append(self._fit_in_words())
        try:
            with whole_file(path) as unfinished, open(unfinished, "w", newline="", encoding="utf-8") as f:
                f.writelines(f"# {line}\n" for line in head)
                writer = csv.writer(f, lineterminator="\n")
                writer.writerow([name for name, _title, _values in columns])
                writer.writerows(zip(*(values.tolist() for _name, _title, values in columns)))
        except OSError as e:
            show_error(self, "Could not save the profile", reason(e))
            return
        toast(self, "Profile saved", path=path)

    def save_figure(self):
        """The plot as a figure on white, with its title and what its marks are."""
        from ..core.pane_figure import look

        endings = {ending: kind for kind, names in KINDS.items() for ending in names}
        path, _ = ask_save_path(
            self.window(), "Save the figure", f"{self.profile.stem}.pdf",
            ";;".join(f"{kind} (*{names[0]})" for kind, names in KINDS.items()), *endings,
        )
        if not path:
            return
        kind = next(kind for ending, kind in endings.items() if path.lower().endswith(ending))
        try:
            with look(False), whole_file(path) as unfinished:
                write_figure(profile_figure(self.profile, self.found, self.kept), unfinished, kind, 1.0, 300)
        except (OSError, ValueError) as e:
            show_error(self, "Could not save the figure", reason(e))
            return
        toast(self, "Figure saved", path=path)

    def show_position(self):
        """Where the cut is, to be typed."""
        PositionCard(self).open_at(self.place_button, "above")

    # ------------------------------------------------------------ where it stands
    def _tools_card(self):
        """The card of the tool in the hand, if it stands over this picture."""
        card = self.pane.page.tool_card
        return card if card is not None and card.isVisible() and card.pane is self.pane else None

    def _room(self, foot=FOOT):
        """What there is for it in the pane, ``foot`` pixels from the lower edge of
        that on: all but the band the tool's card is in."""
        room, card = self.over_canvas(self.pane.canvas.rect()).adjusted(AWAY, AWAY, -AWAY, -foot), self._tools_card()
        if card is not None:
            if card.geometry().center().y() < room.center().y():
                room.setTop(max(room.top(), card.geometry().bottom() + SPACE_S))
            else:
                room.setBottom(min(room.bottom(), card.y() - SPACE_S))
        return room

    def place(self):
        """Where it was put; or in a corner of the picture, as large as it was made
        or as low as it has to be for what one works on to stay in sight; or beside
        a picture too small for it."""
        if self._held is not None or self._sizing is not None:
            return
        page, more = self.parentWidget().rect().adjusted(SPACE_S, SPACE_S, -SPACE_S, -SPACE_S), QSize(0, self._more)
        if self._free is not None:
            self._take_size(self._stands.boundedTo(page.size() - more))
            self.put(self.free_place())
            return
        room, lower, middle = self._room(), self._room(LOW_FOOT), middle_of(self.picture_area())
        self._stood_by = self.picture_area(), room
        most, most_low = room.size() - more, lower.size() - more
        wanted = self._wanted.boundedTo(most)
        under = lower.bottom() - max(middle.bottom(), self.cut_on_picture().bottom()) - AWAY
        low = QSize(
            min(wanted.width() + 2 * BESIDE, most.width()),
            min(max(under, LOW.height()), LEAST.height() - 1, most_low.height()),
        )
        fits = any(
            size.width() >= least.width() and size.height() >= least.height()
            for size, least in ((most, LEAST), (most_low, LOW))
        )
        beside, found = not fits, None
        ways = [(wanted, room), (QSize(wanted.width(), LEAST.height()), room), (low, lower)]
        for size, room in ways if fits else [(self._wanted.boundedTo(page.size() - more), room)]:
            self._take_size(size)
            way, corner = min(
                ((self._in_the_way(corner, beside), corner) for corner in self._corners(room, beside)),
                key=lambda one: one[0],
            )
            if found is None or 2 * way[0] < found[0]:
                found = way[0], size, corner
            if not found[0]:
                break
        self._stands = found[1]
        self._take_size(self._stands)
        self.put(found[2])

    def _corners(self, room, beside):
        """Where its upper left corner can go: for the corners of ``room``, the
        nearest to a reader's first; or for the sides of the pane."""
        width, height = self.width(), self.height()
        if beside:
            pane = self.over_canvas(self.pane.canvas.rect())
            before, after = pane.left() - AWAY - width, pane.right() + 1 + AWAY
            over, under = pane.top() - AWAY - height, pane.bottom() + 1 + AWAY
            places = [(x, y) for y in (pane.top(), pane.bottom() + 1 - height) for x in (after, before)]
            places += [(x, y) for y in (under, over) for x in (pane.left(), pane.right() + 1 - width)]
        else:
            right, foot = room.right() + 1 - width, room.bottom() + 1 - height
            places = (right, foot), (room.left(), foot), (right, room.top()), (room.left(), room.top())
        return [self.kept_in(QPoint(*place)) for place in places]

    def _in_the_way(self, corner, beside):
        """What it would cover there, in pixels: of the cut, the noise box, the middle
        of the picture and the tool's card; of the panels of other panes; and, ``beside``
        the picture, of that. (As without its lines: where it stands is not for them.)"""
        box, card, low = QRect(corner, self.size()), self._tools_card(), corner.y() > self._room().top()
        box.adjust(0, self._more if low else 0, 0, 0 if low else -self._more)
        others = [
            pane.profile_panel.geometry() for pane in self.pane.page.panes
            if pane is not self.pane and pane.profile_panel is not None and pane.profile_panel.isVisible()
        ]
        work = [
            self.cut_on_picture(), self.noise_on_picture(), middle_of(self.picture_area()),
            *([card.geometry()] if card is not None else []),
        ]
        return (
            sum(covered(box, one) for one in work), sum(covered(box, one) for one in others),
            covered(box, self.picture_area()) if beside else 0,
        )

    def picture_drawn(self):
        """The picture is as large as it is now. (What stands beside it may be wider
        by a pixel or two than with the last image: that is no other size.)"""
        if self._stood_by is None or not self.isVisible():
            return
        now = self.picture_area(), self._room()
        if any(
            abs(is_ - was) > 4 for a, b in zip(now, self._stood_by) for is_, was in zip(a.getRect(), b.getRect())
        ):
            self.place()

    def make_way(self, box):
        """What has come to stand in ``box`` is not to lie under it."""
        if self._free is None and self.isVisible() and self.geometry().intersects(box):
            self.place()

    def cut_on_picture(self):
        """The rectangle round the cut, in what the panel stands on; an empty one without."""
        cut = self.pane._profile_cut
        return QRect() if cut is None else self._on_picture(cut["x1"], cut["y1"], cut["x2"], cut["y2"])

    def noise_on_picture(self):
        """That round the noise box, while it is there to be moved."""
        noise = self.pane.noise_box
        return self._on_picture(*noise.corners(self.pane.current_rms_box)) if noise.moving else QRect()

    def _on_picture(self, x1, y1, x2, y2):
        layer = self.pane._measure_layer
        if layer is None or self.pane._nav_axes() is None:
            return QRect()
        begin, end = layer.to_widget([(x1, y1), (x2, y2)])
        return self.over_canvas(QRect(begin.toPoint(), end.toPoint()).normalized().adjusted(-8, -8, 8, 8))

    def put_back(self):
        self.place()

    def keep_clear(self, place):
        """The pointer has something in the hand at ``place``: the panel goes to
        the other side of the picture if it is in the way, a low one up or down."""
        if self._free is None and self.isVisible() and self.geometry().adjusted(-AWAY, -AWAY, AWAY, AWAY).contains(place):
            room = self._room()
            if room.width() < self.width():
                room = self.parentWidget().rect()
            middle, x, y = self.geometry().center(), self.x(), self.y()
            if self._low:
                y = room.top() if middle.y() > room.center().y() else room.bottom() + 1 - self.height()
            else:
                x = room.left() if middle.x() > room.center().x() else room.right() + 1 - self.width()
            self.put(self.kept_in(QPoint(x, y)))

    # ------------------------------------------------------------- the events
    def _in_grip(self, at):
        return at.x() > self.width() - GRIP and at.y() > self.height() - GRIP

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self._in_grip(event.pos()):
            self._sizing = self.size(), event.globalPos()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._sizing is None:
            self.setCursor(Qt.SizeFDiagCursor if self._in_grip(event.pos()) else Qt.ArrowCursor)
            super().mouseMoveEvent(event)
            return
        size, start = self._sizing
        moved, host = event.globalPos() - start, self.parentWidget()
        most = QSize(host.width() - SPACE_S - self.x(), host.height() - SPACE_S - self.y())
        self._take_size((size + QSize(moved.x(), moved.y())).boundedTo(most) - QSize(0, self._more))
        self.repaint_picture()

    def mouseReleaseEvent(self, event):
        if self._sizing is None:
            super().mouseReleaseEvent(event)
            return
        self._sizing = None
        self.stay_here()
        self._wanted = self._stands
        QSettings("SolarViewer", "SolarViewer").setValue(SIZE, self._wanted)

    def stay_here(self):
        super().stay_here()
        self._stands = self.size() - QSize(0, self._more)

    def keyPressEvent(self, event):
        if event.key() != Qt.Key_Escape:
            super().keyPressEvent(event)
        elif self.pane.tool_in_hand() == PROFILE:
            self.pane.end_tool()
        else:
            self.pane.canvas.setFocus()

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor(theme_manager.palette["text_3"]), 1))
        right, foot = self.width() - 5.5, self.height() - 5.5
        for step in (3.0, 7.0):
            painter.drawLine(QPointF(right - step, foot), QPointF(right, foot - step))
        painter.end()


class PositionCard(Card):
    """Where the cut of ``panel`` is, to be typed: in the coordinates of the axes,
    or in pixels. It goes there at once; Esc takes that back."""

    def __init__(self, panel):
        super().__init__("Position", panel, width=340)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self._panel, self._pane = panel, panel.pane
        pane = panel.pane
        self._before, self._changed = pane._profile_cut, False
        self._ends, self.radial = ends_of(self._before), self._before["radial"]
        frame, self.places, self.frame_buttons = frame_of(pane), {}, []
        self._in_pixels, self._per_pixel = frame == "pixels" or saved(PIXELS, False), None
        if frame != "pixels":
            self._per_pixel = [scale * 3600 for scale in pixel_scales_deg(pane.current_wcs)]  # (arcsec, along either side)
            for name, pixels in ((frame, False), ("pixels", True)):
                button = QPushButton(FRAMES[name])
                button.setCheckable(True)
                button.setAutoExclusive(True)
                button.setChecked(pixels == self._in_pixels)
                button.clicked.connect(lambda _on, pixels=pixels: self._give_in(pixels))
                self.frame_buttons.append(button)
            self.add_row("Given in", segmented(self.frame_buttons))
        for name, of in (
            (("Centre", "the centre"),) if self.radial else (("Begins at", "its first end"), ("Ends at", "its other end"))
        ):
            self._add_place(name, of)
        if self.radial:
            self._add_turn()
        self.note = self.add_note("")
        self._fill()

    def place_at(self, widget, side="left", apart=SPACE_S):
        """Beside the panel, whose plot goes with what is typed, and where it leaves
        the cut on the picture in sight."""
        super().place_at(widget, side, apart)
        size, room = self.size(), self._room() & self._pane.window().geometry()
        panel = QRect(self._panel.mapToGlobal(QPoint(0, 0)), self._panel.size())
        cut = self._panel.cut_on_picture().translated(panel.topLeft() - self._panel.pos())
        left, right = panel.left(), panel.right() + 1 - size.width()
        top, foot = panel.top(), panel.bottom() + 1 - size.height()
        before, after = panel.left() - apart - size.width(), panel.right() + 1 + apart
        over, under = panel.top() - apart - size.height(), panel.bottom() + 1 + apart

        def in_the_way(place):
            card = QRect(QPoint(*place), size)
            return -covered(card, room), covered(card, cut)

        places = (right, over), (left, over), (before, foot), (before, top), (after, foot), (after, top), (right, under)
        self._move_to(QPoint(*min(places, key=in_the_way)), size.height())

    # ----------------------------------------------------------- its fields
    def _add_place(self, name, of):
        """A place on the image, in both ways to give it; a cut may start off it."""
        stack = self.places[name] = QStackedWidget()
        stack.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        for pixels in (False, True):
            fields = PlaceFields(self._pane, of, pixels)
            fields.placed.connect(lambda x, y: self._go_to(name, x, y))
            fields.refused.connect(self._say)
            stack.addWidget(fields)
        self.add_row(name, stack)

    def _add_turn(self):
        """How a cut through a centre lies, and how long it is."""
        self.angle = self._spin(0, 180, "From the image's rows, anticlockwise: 90° runs up a column", self._turned)
        self.angle.setSuffix("°")
        self.angle.setSingleStep(5)
        self.angle.setWrapping(True)
        self.add_row("Angle", self.angle)
        quick = []
        for turn in (0, 45, 90, 135):
            button = QPushButton(f"{turn}°")
            button.setToolTip(f"Set the angle to {turn}°")
            button.clicked.connect(lambda _on, turn=turn: self.angle.setValue(turn))
            quick.append(button)
        self.add_row("", segmented(quick, stretch=True))
        self.reach = self._spin(0.1, 1e6, "How far the cut runs from the centre, both ways", self._reached)
        self.add_row("Reach", self.reach)

    def _spin(self, least, most, tip, changed):
        spin = DecimalSpinBox()
        spin.setRange(least, most)
        spin.setDecimals(1)
        spin.setToolTip(tip)
        spin.setKeyboardTracking(False)  # (a number half typed changes nothing)
        spin.valueChanged.connect(changed)
        return spin

    def _give_in(self, pixels):
        self._in_pixels = pixels
        QSettings("SolarViewer", "SolarViewer").setValue(PIXELS, pixels)
        self._fill()

    def _distance(self, x, y):
        """How far so many pixels along the rows and the columns are, in what the
        places are given in: arcsec, or pixels."""
        across, up = (1.0, 1.0) if self._in_pixels else self._per_pixel
        return math.hypot(x * across, y * up)

    def _fill(self):
        """Every field shows what is so."""
        x1, y1, x2, y2 = self._ends
        places = {"Centre": ((x1 + x2) / 2, (y1 + y2) / 2), "Begins at": (x1, y1), "Ends at": (x2, y2)}
        for name, stack in self.places.items():
            stack.setCurrentIndex(int(self._in_pixels))
            stack.currentWidget().show_place(*places[name])
        if self.radial:
            angle = math.degrees(math.atan2(y2 - y1, x2 - x1)) % 360
            for spin, value in (
                (self.angle, angle if angle < 180 else angle - 180), (self.reach, self._distance(x2 - x1, y2 - y1) / 2),
            ):
                spin.blockSignals(True)
                spin.setValue(value)
                spin.blockSignals(False)
            self.reach.setSuffix(" px" if self._in_pixels else "″")
        self._say()

    def _say(self, problem=""):
        """How long the cut is, and where that is in the other of the two ways; or
        what is wrong with what was typed."""
        set_tone(self.note, "error" if problem else None)
        if problem:
            self.note.setText(problem)
            return
        x1, y1, x2, y2 = self._ends
        lines = [f"Length {self._pane._distance_text(*self._ends)}"]
        if self.frame_buttons:
            wcs = self._pane._nav_axes().wcs
            first, *last = (
                (position_text(wcs, *place) or "off the sky") if self._in_pixels else f"pixel {point_text(*place)}"
                for place in ([((x1 + x2) / 2, (y1 + y2) / 2)] if self.radial else [(x1, y1), (x2, y2)])
            )
            lines += [f"Centre at {first}"] if self.radial else [f"From {first}", f"to {last[0]}"]
        self.note.setText("\n".join(lines))

    # ------------------------------------------------------------- changing
    def _go_to(self, name, x, y):
        """The place ``name`` of the cut is (x, y) on the image."""
        x1, y1, x2, y2 = self._ends
        if name == "Centre":
            dx, dy = (x2 - x1) / 2, (y2 - y1) / 2
            self._put((x - dx, y - dy, x + dx, y + dy))
        else:
            self._put((x, y, x2, y2) if name == "Begins at" else (x1, y1, x, y))

    def _turned(self, angle):
        x1, y1, x2, y2 = self._ends
        self._lie(math.radians(angle), math.hypot(x2 - x1, y2 - y1) / 2)

    def _reached(self, reach):
        x1, y1, x2, y2 = self._ends
        angle = math.atan2(y2 - y1, x2 - x1)
        self._lie(angle, reach / self._distance(math.cos(angle), math.sin(angle)))

    def _lie(self, angle, reach):
        """The cut goes ``reach`` pixels either way from its centre at that ``angle``."""
        x1, y1, x2, y2 = self._ends
        (x, y), dx, dy = ((x1 + x2) / 2, (y1 + y2) / 2), reach * math.cos(angle), reach * math.sin(angle)
        self._put((x - dx, y - dy, x + dx, y + dy))

    def _put(self, ends):
        if not self._changed:
            self._changed = True
            self._pane.remember_change("Profile", self._before)
        self._ends = ends
        self._pane.put_cut(ends, self.radial, done=False)
        self._fill()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape and self._changed:
            self._changed = False
            self._pane.restore_cut(self._before)
            self._pane.forget_change(self._before)
        super().keyPressEvent(event)  # (which puts it away)

    def hideEvent(self, event):
        super().hideEvent(event)
        if self._changed:
            self._pane.put_cut(self._ends, self.radial)
        self.deleteLater()
