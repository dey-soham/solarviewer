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
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..core.floating import Floating
from ..dialogs.form import readable_number
from ..processing.figure_files import KINDS, write_figure
from ..processing.sky_view import position_text
from ..ui.card import Card
from ..ui.controls import Switch
from ..ui.errors import show_error
from ..ui.icons import set_icon
from ..ui.messages import toast
from ..ui.saving import ask_save_path
from ..ui.styles import SPACE_M, SPACE_S, SPACE_XS, set_hand_cursor, theme_manager
from ..ui.widgets import DecimalSpinBox, ElidedLabel, link_button, segmented
from ..utils.saved_settings import saved
from ..utils.whole_files import whole_file
from .measuring import PROFILE, ends_of
from .profile import measure
from .profile_plot import ProfileCurve, profile_figure

logger = logging.getLogger(__name__)

GAUSSIAN, SIZE = "profile/gaussian", "profile/size"  # settings
USUAL, LEAST = QSize(520, 330), QSize(440, 268)
GRIP = 14  # pixels at the lower right corner that change its size
AWAY = 12  # from the edges of the picture, and what the pointer at work keeps from it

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
    that is farthest from the cut, until it is dragged elsewhere by its ground;
    its lower right corner changes its size."""

    def __init__(self, pane):
        super().__init__(pane.page)
        self.setObjectName("ProfilePanel")
        self.follow(pane)
        self.profile = self.found = None
        self._of = None  # what it was measured of: the image's values, and all that makes the profile
        self._sizing = None  # its size and where the mouse was as that took its corner
        self.setMouseTracking(True)
        self.setMinimumSize(LEAST)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACE_M, SPACE_S, SPACE_M, SPACE_S)
        layout.setSpacing(SPACE_XS)
        layout.addLayout(self._build_head())
        self.curve = ProfileCurve()
        self.curve.read.connect(self._point_read)
        layout.addWidget(self.curve, 1)
        layout.addLayout(self._build_numbers())
        layout.addLayout(self._build_foot())
        set_hand_cursor(self)
        for button in self.findChildren(QAbstractButton):
            button.setFocusPolicy(Qt.TabFocus)  # (a click leaves the keys to the picture)
        kept = QSettings("SolarViewer", "SolarViewer").value(SIZE)
        self.resize((kept if isinstance(kept, QSize) else USUAL).expandedTo(LEAST))
        pane.destroyed.connect(self.deleteLater)

    # --------------------------------------------------------- how it is made
    def _build_head(self):
        head = QHBoxLayout()
        head.setSpacing(SPACE_XS)
        heading = QLabel("Profile")
        heading.setObjectName("Heading")
        self.caption = ElidedLabel("", "Caption", mode=Qt.ElideRight)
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
        for button in (self.copy_button, self.save_button, self.close_button):
            head.addWidget(button)
        return head

    def _build_numbers(self):
        """What the values come to, three beside one another."""
        grid = QGridLayout()
        grid.setHorizontalSpacing(SPACE_S)
        grid.setVerticalSpacing(2)
        self.numbers = {}
        for place, (name, tip) in enumerate(NUMBERS):
            key, value = QLabel(name), QLabel()
            key.setObjectName("Caption")
            key.setToolTip(tip)
            value.setTextInteractionFlags(Qt.TextSelectableByMouse)
            grid.addWidget(key, place // 3, 2 * (place % 3))
            grid.addWidget(value, place // 3, 2 * (place % 3) + 1)
            self.numbers[name] = value
        for column in (1, 3, 5):
            grid.setColumnStretch(column, 1)
        self.fit_said = ElidedLabel("", "Caption", mode=Qt.ElideRight)
        self.fit_said.hide()
        grid.addWidget(self.fit_said, 2, 0, 1, 6)
        return grid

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
        self.gaussian_switch.setToolTip("Fit a Gaussian over an even ground to the values")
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
        self.curve.show_profile(profile, found)
        words = pane_caption(self.pane) if self.pane.shown_composite() is None else self.pane.own_label()
        self.caption.setFullText(" · ".join(filter(None, [*reversed(words.split(" · ")), f"Stokes {profile.stokes}"])))
        self.caption.setToolTip(profile.title)
        values = profile.values[np.isfinite(profile.values)]
        text = dict.fromkeys(self.numbers, "—")
        text["Points"] = f"{len(profile.values):,}"
        if len(values):
            for name, value in (
                ("Peak", values.max()), ("Lowest", values.min()), ("Mean", values.mean()),
                ("Standard deviation", values.std()),
            ):
                text[name] = readable_number(value)
        if found.peak is not None:
            text["FWHM"] = f"{readable_number(found.peak[2] - found.peak[1])} {profile.unit}"
        for name, label in self.numbers.items():
            label.setText(text[name])
        self.numbers["FWHM"].setToolTip(f"None: {found.no_peak}" if found.no_peak else "")
        self.fit_said.setVisible(self.gaussian_switch.isChecked())
        self.fit_said.setFullText(self._fit_in_words())

    def _fit_in_words(self):
        gaussian, profile = self.found.gaussian, self.profile
        if gaussian is None:
            return f"No Gaussian: {self.found.no_gaussian}"
        return "Gaussian: " + ", ".join(
            f"{name} {readable_number(value)} ± {readable_number(error, 2)} {unit}".rstrip()
            for name, (value, error), unit in (
                ("FWHM", gaussian.width, ""), ("centre", gaussian.centre, profile.unit),
                ("height", gaussian.height, profile.value_unit),
            )
        )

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
            show_error(self, "Save failed", f"Could not save the profile:\n{e}")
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
                write_figure(profile_figure(self.profile, self.found), unfinished, kind, 1.0, 300)
        except (OSError, ValueError) as e:
            show_error(self, "Save failed", f"Could not save the figure:\n{e}")
            return
        toast(self, "Figure saved", path=path)

    def show_position(self):
        """Where the cut is, to be typed."""
        PositionCard(self.pane, self).open_at(self.place_button, "above")

    # ------------------------------------------------------------ where it stands
    def _room(self):
        """What there is for it: the pane, but for the band the tool's card is in."""
        host = self.parentWidget().rect()
        room = self.over_canvas(self.pane.canvas.rect()).adjusted(AWAY, AWAY, -AWAY, -AWAY)
        card = self.pane.page.tool_card
        if card is not None and card.isVisible() and card.pane is self.pane:
            if card.geometry().center().y() < room.center().y():
                room.setTop(max(room.top(), card.geometry().bottom() + SPACE_S))
            else:
                room.setBottom(min(room.bottom(), card.y() - SPACE_S))
        return room if room.width() >= self.width() else QRect(SPACE_S, room.top(), host.width() - 2 * SPACE_S, room.height())

    def place(self):
        """Where it was put, or in the corner where it covers least of the cut."""
        if self._held is not None or self._sizing is not None:
            return
        room = self._room()
        if self.height() > room.height():
            self.resize(self.width(), max(room.height(), LEAST.height()))
        if self._free is not None:
            self.put(self.free_place())
            return
        line, layer, cut = QRect(), self.pane._measure_layer, self.pane._profile_cut
        if cut is not None and layer is not None and self.pane._nav_axes() is not None:
            begin, end = layer.to_widget([(cut["x1"], cut["y1"]), (cut["x2"], cut["y2"])])
            line = self.over_canvas(QRect(begin.toPoint(), end.toPoint()).normalized().adjusted(-8, -8, 8, 8))

        def corner(right, low):
            return self.kept_in(QPoint(
                room.right() + 1 - self.width() if right else room.left(),
                room.bottom() + 1 - self.height() if low else room.top(),
            ))

        def covered(place):
            both = QRect(corner(*place), self.size()) & line
            return max(both.width(), 0) * max(both.height(), 0)

        self.put(corner(*min(((True, True), (False, True), (True, False), (False, False)), key=covered)))

    def put_back(self):
        self.place()

    def keep_clear(self, place):
        """The pointer has something in the hand at ``place``: the panel goes to
        the other side of the picture if it is in the way."""
        if self._free is None and self.isVisible() and self.geometry().adjusted(-AWAY, -AWAY, AWAY, AWAY).contains(place):
            room = self._room()
            left = self.geometry().center().x() > room.center().x()
            self.put(self.kept_in(QPoint(room.left() if left else room.right() + 1 - self.width(), self.y())))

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
        self.resize((size + QSize(moved.x(), moved.y())).boundedTo(most).expandedTo(LEAST))
        self.repaint_picture()

    def mouseReleaseEvent(self, event):
        if self._sizing is None:
            super().mouseReleaseEvent(event)
            return
        self._sizing = None
        QSettings("SolarViewer", "SolarViewer").setValue(SIZE, self.size())
        self.stay_here()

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


class PositionCard(Card):
    """Where the cut is, in pixels of the image, to be typed: it goes there at once."""

    def __init__(self, pane, parent):
        super().__init__("Position", parent, width=308)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self._pane = pane
        self._before, self._changed = dict(pane._profile_cut), False
        self.radial = self._before["radial"]
        x1, y1, x2, y2 = ends_of(self._before)
        self.spins, self._places = [], []
        if self.radial:
            self._pair("Centre", (x1 + x2) / 2, (y1 + y2) / 2)
            angle = math.degrees(math.atan2(y2 - y1, x2 - x1)) % 360
            self.angle = self._spin(angle if angle <= 180 else angle - 180, 0, 180, "°")
            self.angle.setToolTip("From the image's rows, anticlockwise: 90° runs up a column")
            self.add_row("Angle", self.angle)
            quick = []
            for turn in (0, 45, 90, 135):
                button = QPushButton(f"{turn}°")
                button.setToolTip(f"Set the angle to {turn}°")
                button.clicked.connect(lambda _on, turn=turn: self.angle.setValue(turn))
                quick.append(button)
            self.add_row("", segmented(quick, stretch=True))
            self.reach = self._spin(math.hypot(x2 - x1, y2 - y1) / 2, 1, 100000, " px")
            self.reach.setToolTip("How far the cut runs from the centre, both ways")
            self.add_row("Reach", self.reach)
        else:
            self._pair("Begins at", x1, y1)
            self._pair("Ends at", x2, y2)
        self.note = QLabel()
        self.note.setObjectName("Caption")
        self.note.setWordWrap(True)
        self.body.addWidget(self.note)
        self._say()

    def _spin(self, value, least, most, suffix="", prefix=""):
        spin = DecimalSpinBox()
        spin.setRange(least, most)
        spin.setDecimals(1)
        spin.setValue(value)
        spin.setPrefix(prefix)
        spin.setSuffix(suffix)
        spin.valueChanged.connect(self._typed)
        self.spins.append(spin)
        return spin

    def _pair(self, name, x, y):
        """A place on the image; a cut may start off it."""
        row = QHBoxLayout()
        row.setSpacing(SPACE_S)
        pair = [self._spin(value, -100000, 100000, prefix=prefix) for value, prefix in ((x, "X "), (y, "Y "))]
        for spin in pair:
            spin.setToolTip("In pixels of the image")
            row.addWidget(spin, 1)
        holder = QWidget()
        holder.setLayout(row)
        row.setContentsMargins(0, 0, 0, 0)
        self.add_row(name, holder)
        self._places.append(pair)

    def ends(self):
        """Both ends of the cut, as typed."""
        places = [tuple(spin.value() for spin in pair) for pair in self._places]
        if not self.radial:
            return (*places[0], *places[1])
        (x, y), angle, reach = places[0], math.radians(self.angle.value()), self.reach.value()
        dx, dy = reach * math.cos(angle), reach * math.sin(angle)
        return x - dx, y - dy, x + dx, y + dy

    def _typed(self, _value):
        if not self._changed:
            self._changed = True
            self._pane.remember_change("Profile", self._before)
        self._pane.put_cut(self.ends(), self.radial, done=False)
        self._say()

    def _say(self):
        """How long the cut is, and where its places are on the sky."""
        x1, y1, x2, y2 = self.ends()
        lines = [f"Length {self._pane._distance_text(x1, y1, x2, y2)}"]
        wcs, places = self._pane.current_wcs, [((x1 + x2) / 2, (y1 + y2) / 2)] if self.radial else [(x1, y1), (x2, y2)]
        if wcs is not None:
            try:
                sky = [position_text(wcs, *place) for place in places]
                lines += [f"Centre at {sky[0]}"] if self.radial else [f"From {sky[0]}", f"to {sky[1]}"]
            except Exception:
                logger.debug("A place of the cut is off the sky", exc_info=True)
        self.note.setText("\n".join(lines))

    def hideEvent(self, event):
        super().hideEvent(event)
        if self._changed:
            self._pane.put_cut(self.ends(), self.radial)
        self.deleteLater()
