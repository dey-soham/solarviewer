"""
The card of the contours: at which levels, of which image, in which colour. The
rest of their settings is in a window (contour_settings.py), which it leads to.
"""

import logging

from PyQt5.QtWidgets import QButtonGroup, QComboBox, QHBoxLayout, QPushButton

from ..core.contours import set_words
from ..processing.contour_layers import contour_layer_settings, new_contour_layer
from ..processing.stokes import get_available_stokes
from ..ui.level_chips import LevelChips
from ..ui.stokes_picker import PRODUCTS, ProductCombo, offer_correlations, offer_products
from ..ui.styles import CONTROL_HEIGHT, SPACE_S
from ..ui.widgets import ElidedLabel, link_button, segmented
from .contour_settings import (
    FIRST_LEVELS,
    LEVEL_COLORS,
    NUMBERS_OF,
    OF_THE_IMAGE,
    ask_contour_image,
    level_of,
    level_text,
    of_another_image,
    offer_open_images,
)
from .overlay_cards import OverlayCard, _set_colour

logger = logging.getLogger(__name__)

# The levels that have a chip, drawn or not, in the numbers of the layer
USUAL_LEVELS = {
    "fraction": tuple(part / 10 for part in range(1, 10)),
    "sigma": (3, 5, 6, 10, 12, 20, 24, 50),
    "absolute": (),
}


class ContourCard(OverlayCard):
    """Of one set of contours: that of the image itself, or, where there are
    several, the one that is chosen in it."""

    key, title = "contours", "Contours"
    names = 0  # (its fields need the room)

    def add_fields(self):
        self._at = 0  # which of the sets it shows
        self._others = {}  # kind of numbers -> the levels that were set in it since the card was opened
        self._offered = {}  # kind of numbers -> all that had a chip since then

        self.set_combo = QComboBox()
        self.set_combo.setToolTip("Which of the sets of contours this is about")
        self.set_combo.currentIndexChanged.connect(self._set_chosen)
        self._set_label = self.add_row("Set", self.set_combo)

        self.same_button, self.other_button = QPushButton("This image"), QPushButton("Another image…")
        self.same_button.setToolTip("Contours of the image shown, whichever that is")
        self.other_button.setToolTip("Contours of another image, put where they belong on the Sun, or on the sky")
        self._of = self._one_of(self.same_button, self.other_button)
        self.same_button.clicked.connect(self._of_this)
        self.other_button.clicked.connect(self._of_another)
        self.add_row("Of", segmented((self.same_button, self.other_button), stretch=True))

        self.image_label = ElidedLabel(least=12)
        self.image_label.setFixedHeight(CONTROL_HEIGHT)
        self.change_button = link_button("Change…", self._of_another)
        self.change_button.setToolTip("Choose another image")
        image = QHBoxLayout()
        image.setSpacing(SPACE_S)
        image.addWidget(self.image_label, 1)
        image.addWidget(self.change_button)
        self._image_label = self.add_row("Image", image)
        self.follow_switch = self._switch(
            "The nearest in time follows",
            "As you go to other images, its contours are of the one of its folder that is the nearest in time. "
            "The key says which that is, and how far from the image shown",
        )
        self.stokes_combo = ProductCombo()
        self.stokes_combo.setToolTip("What of its image the contours are of")
        self.stokes_combo.currentIndexChanged.connect(self._chosen)
        self._stokes_label = self.add_row("Stokes", self.stokes_combo)

        self.type_buttons = {}
        for kind, (name, tip) in NUMBERS_OF.items():
            button = self.type_buttons[kind] = QPushButton(name)
            button.setToolTip(tip)
            button.clicked.connect(lambda _on, kind=kind: self._type_chosen(kind))
        self._types = self._one_of(*self.type_buttons.values())
        self.add_row("Levels", segmented(self.type_buttons.values(), stretch=True))
        self.chips = LevelChips(
            lambda level: level_text(level, self._type()), lambda number: level_of(number, self._type())
        )
        self.chips.changed.connect(self._chosen)
        self.add_wide(self.chips)
        self.negative_switch = self._switch(
            "The same below zero", "Dashed lines at these levels with a minus, too, where the image has such values"
        )
        self.color_combo = self._colour("Of the lines", LEVEL_COLORS)
        for at, name in enumerate(LEVEL_COLORS.values()):
            self.color_combo.setItemText(at, name)
        self.linewidth_spin = self._width("How wide the lines are")
        self.add_row("Line", self._beside(self.color_combo, self.linewidth_spin))
        self.note = self.add_note("")
        self.all_button = self.add_link("All settings…", self.viewer.show_contour_settings)
        self.all_button.setToolTip(
            "Several sets, levels typed in, lines below zero of their own, the noise box, the key"
        )

    def _one_of(self, *buttons):
        group = QButtonGroup(self)
        for button in buttons:
            button.setCheckable(True)
            group.addButton(button)
        return group

    # --- what it is of

    @property
    def style(self):
        """The settings of the set that is shown."""
        self._at = min(self._at, len(self.viewer.contour_layers) - 1)
        return {**new_contour_layer(), **contour_layer_settings(self.viewer.contour_layers[self._at])}

    def _type(self):
        return next(kind for kind, button in self.type_buttons.items() if button.isChecked())

    def open_beside(self, widget):
        layers = self.viewer.contour_layers
        self._at = next((at for at, layer in enumerate(layers) if layer.get("enabled", True)), 0)
        self._others, self._offered = {}, {}
        super().open_beside(widget)

    def fill(self, layer):
        layers = self.viewer.contour_layers
        for part in (self._set_label, self.set_combo):
            part.setVisible(len(layers) > 1)
        self.set_combo.clear()
        self.set_combo.addItems([set_words({**new_contour_layer(), **each}) for each in layers])
        self.set_combo.setCurrentIndex(self._at)

        other = layer["source"] != "same"
        (self.other_button if other else self.same_button).setChecked(True)
        for part in (self._image_label, self.image_label, self.change_button, self.follow_switch):
            part.setVisible(other)
        self.follow_switch.setChecked(layer["follows"])
        self._offer_stokes(layer)

        kind = layer["level_type"]
        self.type_buttons["absolute"].setText(self.viewer.contour_unit(layer) or NUMBERS_OF["absolute"][0])
        self.type_buttons[kind].setChecked(True)
        offered = self._offered.setdefault(kind, set(USUAL_LEVELS[kind]))
        offered.update(layer["pos_levels"])
        self.chips.set_levels(layer["pos_levels"], offered)
        self.negative_switch.setChecked(bool(layer["neg_levels"]))
        _set_colour(self.color_combo, layer["pos_color"])
        if self.linewidth_spin.value() != layer["pos_linewidth"]:  # (else it is being typed: "2", and then ".5")
            self.linewidth_spin.setValue(layer["pos_linewidth"])
        self.show_image()

    def _offer_stokes(self, layer):
        """Asked only of an image that has more than one of them."""
        path, available = self.viewer.imagename if layer["source"] == "same" else layer["external_image"], ["I"]
        try:
            available = get_available_stokes(path) if path else available
        except Exception as e:  # (what is wrong with the image is said where it is read)
            logger.warning(f"No Stokes of {path}: {e}")
        offer_correlations(self.stokes_combo, len(PRODUCTS), available)
        offer_products(self.stokes_combo, available)
        self.stokes_combo.setCurrentText(layer["stokes"])
        for part in (self._stokes_label, self.stokes_combo):
            part.setVisible(len(available) > 1 or layer["stokes"] != "I")

    def show_image(self):
        """What the picture has of them now: which image it is that follows, how far
        it is, and what is not drawn, and why."""
        layer, said = self.style, self.viewer.contour_note()
        if layer["source"] == "same":
            said = said or (OF_THE_IMAGE if self.viewer.compared is not None else "")
        else:
            what, apart = self.viewer.contour_image_words(layer)
            self.image_label.setFullText(what)
            self.image_label.setToolTip(layer["external_image"])
            said = said or (f"Its image was taken {apart}." if apart else "")
        self.note.setText(said)
        self.note.setVisible(bool(said))

    # --- what is chosen

    def get_settings(self):
        levels, before = self.chips.levels(), self.style
        settings = {
            "follows": self.follow_switch.isChecked() and before["source"] != "same",
            "stokes": self.stokes_combo.currentText(),
            "level_type": self._type(),
            "pos_levels": levels,
            "pos_color": self.color_combo.currentData(),
            "pos_linewidth": self.linewidth_spin.value(),
        }
        # (those below zero go with these, unless they have levels or a look of their own)
        own = before["neg_levels"] and sorted(map(abs, before["neg_levels"])) != sorted(before["pos_levels"])
        if not self.negative_switch.isChecked():
            settings["neg_levels"] = []
        elif not own:
            settings["neg_levels"] = levels
        for what in ("color", "linewidth"):
            if before[f"neg_{what}"] == before[f"pos_{what}"]:
                settings[f"neg_{what}"] = settings[f"pos_{what}"]
        return settings

    def _chosen(self, *_):
        if not self._filling:
            self._take(self.get_settings())

    def _take(self, settings):
        """Draw the set with these ``settings``; the others stay."""
        layers = [contour_layer_settings(layer) for layer in self.viewer.contour_layers]
        layers[self._at] = {**self.style, **settings}
        there = self.isVisible()
        self.viewer.set_contours(layers)
        self.show_style()
        if there and self.isHidden():  # (the window that says what is being read, if it takes long, had it go)
            self.open_again()

    def _set_chosen(self, at):
        if not self._filling and at >= 0:
            self._at, self._others, self._offered = at, {}, {}
            self.show_style()

    def _type_chosen(self, kind):
        """The numbers are of another ``kind``: those that were set for it, or the
        usual ones, as those that stand there mean something else now."""
        before = self.style
        if self._filling or kind == before["level_type"]:
            return
        self._others[before["level_type"]] = before["pos_levels"], before["neg_levels"]
        first = FIRST_LEVELS[kind] or self.viewer.round_levels(before["id"])
        above, below = self._others.get(kind, (first, first if before["neg_levels"] else []))
        self._take({"level_type": kind, "pos_levels": list(above), "neg_levels": list(below)})

    def _of_this(self):
        if not self._filling and self.style["source"] != "same":
            self._take({"source": "same", "follows": False})

    def _of_another(self):
        """Another image is asked for: one that is open elsewhere, or a file. Till there
        is one, they are of what they were."""
        self.show_style()
        under = self.change_button if self.change_button.isVisible() else self.other_button
        offer_open_images(self.viewer, under, self._take_image, self._ask_file)

    def _ask_file(self):
        path = self.ask(lambda: ask_contour_image(self.viewer, self.viewer.window(), self.style["external_image"]))
        if path:
            self._take_image(path)

    def _take_image(self, path):
        self._take(of_another_image(path, self.style, self.viewer.source_path()))

    # --- as it was

    def reset(self):
        """The look and the levels of a new set; what it is of stays."""
        new, self._others, self._offered = new_contour_layer(self._at), {}, {}
        self._take({key: new[key] for key in new if key.startswith(("pos_", "neg_")) or key in ("level_type", "show_labels")})

    def _state(self):
        viewer = self.viewer
        layers = [contour_layer_settings(layer) for layer in viewer.contour_layers]
        return layers, dict(viewer.contour_options), self.switch.isChecked()

    def _restore(self, layers, options, shown):
        self.viewer.set_contours(layers, options, shown)

    def draw(self):
        """(set_contours has drawn them)"""
