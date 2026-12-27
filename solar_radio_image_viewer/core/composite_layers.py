"""
The Layers block of a pane's inspector (ui/layer_list.py): it says what is in
the pane's composite (core/composite.py) and has it changed.

Every change is a new Composite for ``set_composite``. While the wheel turns,
only the picture is drawn, and the whole figure once it rests. What works on the
colours of one image, which would change nothing on screen, is greyed as long as
the composite is there in its place.
"""

import os

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import QColorDialog, QMenu

from ..dialogs.form import swatch_icon
from ..processing.stokes import product_title
from ..tools.geometry import pixel_at
from ..ui.errors import ONE_IMAGE_NEEDED
from ..ui.layer_list import LayersBlock, Line
from ..ui.styles import themed
from .loading import BEAM_TIP, NO_BEAM

COLOURS = "Red", "Vermilion", "Amber", "Yellow", "Green", "Cyan", "Azure", "Blue"  # colour_mixing.PALETTE[8]


class CompositeLayersMixin:
    """The images of a pane's composite in its inspector.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_available_stokes``, ``canvas``, ``cmap_combo``, ``composite``,
    ``composite_files``, ``_composite_stays``, ``composite_images``,
    ``current_image_data``, ``facts_on_screen``,
    ``fetch_image``, ``_fetching``,
    ``fetching_words``, ``go_to_file``, ``go_to_plane``, ``image_summary_meta``,
    ``intensity_block``, ``_is_remote_mode``, ``layer_files``, ``leave_image``,
    ``numbers_of_label``, ``offer_composites``, ``own_name``, ``page``, ``painted_composite``,
    ``passing``, ``plane``, ``planes``, ``psf``,
    ``_server_image``, ``set_composite``, ``show_beam_checkbox``, ``show_composite``,
    ``show_status_message``, ``shown_composite``, ``_sky_view``, ``source_path``,
    ``stokes_combo``, ``stokes_picker``, ``stretch_combo``, ``_threshold_controls``,
    ``turn_composite``, ``_update_stokes_combo_state``, ``_view_asked``, ``_view_kind``, ``window``
    """

    layers_block = None
    _image_size = ""  # what the Image block says of the size of the image
    _stokes_held = False  # the Stokes products are greyed for the composite
    _composite_state = False, False, False  # is there one, is it on screen, in the place of the image: as last told
    _beam_lent = False  # the Beam switch works for the beams of the composite alone

    def setup_layers_block(self):
        block = self.layers_block = LayersBlock()
        block.hide()
        block.composite_wanted.connect(self.show_composite)
        block.image_wanted.connect(self.go_to_layer)
        block.eye_clicked.connect(self.hide_layer)
        block.colour_wanted.connect(self._offer_colours)
        block.menu_wanted.connect(self._offer_layer_menu)
        block.remove_wanted.connect(self.remove_layer)
        block.stop_wanted.connect(self.leave_image)
        block.add_wanted.connect(self.offer_composites)
        block.reset_wanted.connect(self.reset_composite)
        block.changed.connect(self._draw_layers_otherwise)
        return block

    # ------------------------------------------------------- what it says
    def show_layers(self):
        """The block, and what else of the inspector depends on it, as the
        composite and what is on screen are now: after every drawing."""
        if self.layers_block is None:
            return
        drawing, painted = self.shown_composite(), self.painted_composite() is not None
        self.layers_block.setVisible(self.composite is not None)
        self.intensity_block.setVisible(not painted)
        self._grey_the_colours(painted)
        self._offer_the_beam(drawing)
        self.name_own_image()
        if self.composite is not None:
            self.layers_block.show_which(drawing is not None)
        if drawing is not None:
            self._show_drawing(drawing)
        state = self.composite is not None, drawing is not None, painted
        if state != self._composite_state:
            begun = state[0] and not self._composite_state[0]
            self._composite_state = state
            if self.page.active_pane is self:
                self.page.refresh_pages()
                if begun:
                    self.page.show_page("Layers")
            self.window().refresh_commands()
            self.page.player.changed.emit()  # (which leaves a composite alone)

    def _show_drawing(self, drawing):
        from ..processing.composite import MOST_COLOURS
        from ..processing.composite_rules import (
            ABOVE_NOISE,
            COLOUR_FROM,
            COLOUR_FROM_OVER,
            LEVELS,
            LEVELS_OF_ONE,
            STOKES_I_FROM,
            why_not_one_scale,
        )
        from ..processing.composite_words import column_text, title

        composite, facts = drawing.composite, drawing.facts
        of_v = composite.kind == "polarization"
        # (under contours alone the block of the image's range is there too)
        folded = "" if drawing.paints else title(facts._replace(time=None))
        self.layers_block.show_layers(self._layer_lines(), column_text(facts, self._in_kelvin()), folded)
        floor, levels = composite.floor, composite.levels
        if composite.kind == "channels" or not any(drawn.radio for drawn in facts.layers):
            floor = None  # (each on a range of its own, which nothing here changes)
        elif floor is None and facts.under and not of_v:
            floor = COLOUR_FROM_OVER
        elif floor is None:
            floor = {"polarization": STOKES_I_FROM, "times": 0}.get(composite.kind, COLOUR_FROM)
        if levels is None and of_v:
            levels = (ABOVE_NOISE,)
        elif levels is None:
            levels = LEVELS_OF_ONE if sum(layer.shown for layer in composite.layers) == 1 else LEVELS
        many = len(composite.layers) > MOST_COLOURS
        self.layers_block.show_drawing(
            composite, floor, levels,
            why_no_colour=f"At most {MOST_COLOURS} images can be told apart by colour" if many else "",
            why_one=why_not_one_scale(composite, self.composite_images),
            as_made=composite == self._as_made(composite),
        )

    def _layer_lines(self):
        """The Line of each image, from the top down: the highest frequency
        first, as in the key, and the pictures last."""
        from ..processing.composite_words import layer_row, picture_row

        facts, kelvin, own = self.shown_composite().facts, self._in_kelvin(), self.own_number()
        composite, lines = facts.composite, []
        for i, layer in enumerate(composite.layers):
            lines.append(self._line_of(i, layer, layer_row(facts, i, kelvin), facts.layers[i], own))
        if composite.kind == "frequencies":
            lines.reverse()
        for i, picture in enumerate(composite.pictures):
            number, row = len(composite.layers) + i, picture_row(facts, i)
            lines.append(self._line_of(number, picture, row, facts.pictures[i], own))
        return lines

    def _line_of(self, number, image, row, drawn, own):
        """The Line of an ``image``, a layer or a picture: what is said of it in
        the key, ``row``, and how it is ``drawn``; ``own``: which is the pane's."""
        from ..processing.companions import of_channels
        from ..processing.composite_rules import CLEAR
        from ..processing.composite_words import value_tip

        layers, value, busy = self.composite.layers, row.value, False
        name = os.path.basename(image.path)
        if number < len(layers) and of_channels(layers):
            name += f", {self.planes()[image.plane].name}"
        waits = self.fetching_words(image)
        if waits is not None:
            value, tip, busy = waits
        elif drawn.error:
            tip = f"{name}\n{drawn.error}" if name else drawn.error
        elif number == own:
            tip = f"{name}\nThe image of this tab: the cursor, the statistics and the regions are of it"
            if self.own_product():
                tip += f", in {self.own_product()}"
        else:
            tip = f"{name}\nClick to have it as the image of this tab"
        facts = self.shown_composite().facts
        if number in facts.lineless:
            tip += f"\nNo contour: at its level it is less than {CLEAR} σ above the noise"
        colours, given = self._colours_given(number)
        return Line(
            number, row.name, row.offset, value, "" if colours else image.colour, colours, given,
            image.shown, row.drawn, row.far, own=number == own, busy=busy, tip=tip,
            value_tip=value_tip(facts, number) if row.drawn else "",
        )

    def _colours_given(self, number):
        """(the colours of an image from its faintest to its brightest, what
        they say); (() and "") of one that has a colour of its own."""
        from ..processing.colour_mixing import MINUS, PLUS, UNPOLARIZED

        facts = self.shown_composite().facts
        composite, count = facts.composite, len(facts.layers)
        if number < count:
            if composite.kind != "polarization":
                return (), ""
            if composite.layers[number].stokes == "I":
                return ("#000000", UNPOLARIZED), "Its light, which has the colour of Stokes V"
            return (MINUS, "#000000", PLUS), "Red where it is above 0, blue where it is below"
        if facts.coloured:
            return ("#000000", "#dddddd"), "Grey under the colours of the others"
        from matplotlib.colors import to_hex

        from ..processing.colormaps import named_or_grey

        colormap = named_or_grey(facts.pictures[number - count].colormap)
        return tuple(to_hex(colormap(part / 4)) for part in range(5)), "The colours of its instrument"

    def own_number(self):
        """The number of the image of the composite, its layers before its
        pictures, that is the one of the pane; None if none is."""
        composite, plane, product = self.composite, self.plane, self.stokes_combo.currentText()
        of_v = composite.kind == "polarization"  # (whose two images are of one file)
        images = [(layer.path, layer.plane, layer.stokes if of_v else product) for layer in composite.layers]
        images += [(picture.path, plane, product) for picture in composite.pictures]
        own = os.path.abspath(self.source_path()), plane, product
        there = (n for n, (path, *of) in enumerate(images) if path and (os.path.abspath(path), *of) == own)
        return next(there, None)

    def own_product(self):
        """The Stokes product the pane shows of its image where the composite
        has that image in another: "Stokes V" beside colours that are of Stokes
        I; "" where it is the same."""
        number, layers, product = self.own_number(), self.composite.layers, self.stokes_combo.currentText()
        there = layers[number].stokes if number is not None and number < len(layers) else "I"
        return "" if product == there else product_title(product) or "Stokes I"

    def _in_kelvin(self):
        return self._view_kind()[1] == "k"

    def show_layer_values(self, x=None, y=None):
        """The rows say what each image is at the pixel (x, y) of the one shown,
        and with none their peaks again."""
        drawing = self.shown_composite()
        if drawing is None or self.layers_block is None or self.passing is not None:
            return
        if x is None:
            self.layers_block.show_values()
            return
        from ..processing.composite_words import column_text, pointer_text

        facts, kelvin, values = drawing.facts, self._in_kelvin(), drawing.values_at(x, y)
        own, pixel = self.own_number(), pixel_at(x, y, self.current_image_data.shape)
        if own is not None and pixel is not None and values[own] is not None and not self.own_product():
            # (what the readout says of it, too: turned to solar north or loaded
            # fast, the pane's image has other pixels than its file)
            value, factor = float(self.current_image_data[pixel]), (*facts.layers, *facts.pictures)[own].kelvin
            values[own] = value / factor if kelvin and factor else value
        texts = [pointer_text(facts, i, value, kelvin) for i, value in enumerate(values)]
        self.layers_block.show_values(texts, column_text(facts, kelvin, pointer=True))

    def layer_numbers(self):
        """(the labels of the rows with the values, those with the times and
        with whose the numbers are): what they say is of the images they name,
        and not of others that pass on the screen."""
        if self.shown_composite() is None:
            return [], []
        rows, whose = self.layers_block.rows, (self.numbers_of_label, self.image_summary_meta)
        return [row.value for row in rows], [*(row.offset for row in rows), *whose]

    def name_layers(self):
        """The rows of the same at several times have these as their names: those
        on the screen, also while other images pass there."""
        facts = self.facts_on_screen()
        if facts is None or facts.composite.kind != "times":
            return
        from ..processing.composite_words import layer_row

        for row in self.layers_block.rows:
            if row.line.number < len(facts.layers):
                row.name.setText(layer_row(facts, row.line.number).name)

    def own_label(self, product=True):
        """What the pane's image, whose numbers all are, is called among those
        of the composite on screen: "110.7 MHz", "13:26:01.2", "Stokes V"; ""
        while it is shown by itself. With the Stokes ``product`` it is shown in,
        where the composite has another: "110.7 MHz · Stokes V"."""
        from ..processing.composite_words import layer_row, picture_row

        drawing = self.shown_composite()
        if drawing is None:
            return ""
        number, count = self.own_number(), len(drawing.facts.layers)
        if number is None:  # (it is shown another way than the composite has it: Stokes Q beside I and V)
            name = self.own_name()
        else:
            row = layer_row(drawing.facts, number) if number < count else picture_row(drawing.facts, number - count)
            name = row.name
        return " · ".join(filter(None, [name, self.own_product() if product else ""]))

    def name_own_image(self):
        """Beside a composite the inspector says of which image the numbers are."""
        name, size = self.own_label(), self._image_size
        # (which image it is, the list over it marks: there is no room for both)
        short = (self.own_product() or name) if name else ""
        self.image_summary_meta.setText(f"{short} · {size}" if short and size else size)
        self.numbers_of_label.setText(f"Of {name} alone, not of the composite" if name else "")
        self.numbers_of_label.setVisible(bool(name))

    def _grey_the_colours(self, painted):
        """What changes the colours of the pane's image, or which of its Stokes
        products is shown, greyed while the composite is there in its place.
        (Each new drawing offers them first: show_image_context.)"""
        if painted:
            for control in (
                self.stokes_combo, self.stretch_combo, self.cmap_combo, self.cmap_combo.search_button,
                *self._threshold_controls,
            ):
                control.setEnabled(False)
                control.setToolTip(ONE_IMAGE_NEEDED)
            self.stokes_picker.offer_none(ONE_IMAGE_NEEDED)
        elif self._stokes_held:
            self._update_stokes_combo_state(self._available_stokes)
        self._stokes_held = painted

    def _offer_the_beam(self, drawing):
        """The Beam switch is there too where the image of the pane has no beam
        but others of its composite have."""
        lent = drawing is not None and not self.psf and any(drawn.beam for drawn in drawing.facts.layers)
        if lent or self._beam_lent:
            self._beam_lent = lent
            self.show_beam_checkbox.setEnabled(lent or bool(self.psf))
            self.show_beam_checkbox.setToolTip(BEAM_TIP if lent or self.psf else NO_BEAM)

    def why_no_colours(self):
        """Why the colours of the image cannot be changed, "" if they can."""
        return ONE_IMAGE_NEEDED if self.painted_composite() is not None else ""

    # ---------------------------------------------------------- the images
    def go_to_layer(self, number):
        """The image of a row is that of the pane from now on. The composite
        stays as it is: only what is measured is another image. One that is still
        to come from Helioviewer is asked for."""
        self.canvas.setFocus()
        composite, own = self.composite, self.own_number()
        image, of_layers = (*composite.layers, *composite.pictures)[number], number < len(composite.layers)
        path = self.layer_files()[number] if of_layers else image.path
        if number == own or image.source in self._fetching:
            return
        if not path and image.source:
            self.fetch_image(image.source)
        elif not path:
            self.show_status_message(f"{self.layer_name(number)}: no image at this time")
        elif path == self.composite_files()[1]:  # (another channel of the cube, or V beside I)
            self._show_part_of(composite, image)
        elif self._is_remote_mode and not (of_layers and not image.like):
            self.show_status_message(
                f"{self.layer_name(number)} is on this computer, and the images of this tab on a server: "
                "its menu opens it in a new tab"
            )
        else:
            self._composite_stays, self._view_asked = True, self._sky_view()
            try:
                self.go_to_file(path, None if self._is_remote_mode else self._view_for(path, of_layers))
            finally:
                self._composite_stays, self._view_asked = False, None
            if of_layers and self.composite_files()[1] == path:
                self._show_part_of(composite, image)

    def _show_part_of(self, composite, layer):
        """The channel of the cube, or the Stokes parameter, that a ``layer`` of
        the file shown is of."""
        if composite.kind == "polarization":
            self.stokes_combo.setCurrentText(layer.stokes)
        elif layer.plane != self.plane:
            self.go_to_plane(layer.plane)

    def _view_for(self, path, of_layers):
        """The (sky frame, unit) that the image ``path`` of the composite is
        converted to, for the pane to stay in its own: None each where the file
        is in that."""
        from ..processing.image_meta import sky_frame

        frame, unit = self._view_kind()
        return None if frame == sky_frame(path) else frame, unit if of_layers and unit == "k" else None

    def layer_name(self, number):
        return next((line.name for line in self._layer_lines() if line.number == number), "")

    def hide_layer(self, number, alone=False):
        """Hide an image or show it again; ``alone``: show no other one, or
        all of them again."""
        composite = self.composite
        images = [*composite.layers, *composite.pictures]
        count = len(composite.layers)
        # (a picture stays under a layer that is shown alone, and the other way round)
        beside = range(count) if number < count else range(count, len(images))
        shown = [image.shown for image in images]
        if alone:
            others = any(shown[i] for i in beside if i != number)
            for i in beside:
                shown[i] = i == number or not others
        else:
            shown[number] = not shown[number]
        if not any(shown):
            self.show_status_message("One of the images has to be seen: C shows the image of the tab alone")
            return
        images = [image._replace(shown=on) for image, on in zip(images, shown)]
        self.set_composite(composite._replace(layers=tuple(images[:count]), pictures=tuple(images[count:])))

    def colour_layer(self, number, colour):
        """An image in another ``colour`` ("#rrggbb")."""
        layers = list(self.composite.layers)
        layers[number] = layers[number]._replace(colour=colour)
        self.set_composite(self.composite._replace(layers=tuple(layers)))

    def remove_layer(self, number):
        """Take an image out. That of the pane can only be hidden, and one
        alone is no composite."""
        composite = self.composite
        images, count = [*composite.layers, *composite.pictures], len(composite.layers)
        why = self._why_it_stays(number)
        if why:
            self.show_status_message(f"{why}: hide it with its eye instead")
            return
        name = self.layer_name(number)
        images[number] = None
        layers = tuple(image for image in images[:count] if image)
        pictures = tuple(image for image in images[count:] if image)
        if len(layers) + len(pictures) < 2:
            self.set_composite(None)
            self.show_status_message(f"{name} taken out: one image is left")
        elif self.set_composite(
            composite._replace(layers=layers, pictures=pictures, every=composite.every and number >= count)
        ):
            self.show_status_message(f"{name} taken out")

    def _why_it_stays(self, number):
        """Why an image cannot be taken out, "" if it can."""
        if self.composite.kind == "polarization":
            return "Stokes I and V are of one image"
        return "The image of this tab is always in its composite" if number == self.own_number() else ""

    def reset_composite(self):
        """All images shown, in the colours and at the levels they had when it
        was made."""
        self.set_composite(self._as_made(self.composite))

    @staticmethod
    def _as_made(composite):
        """The ``composite`` with nothing of what a user can set."""
        from ..processing.composite import new_composite

        return new_composite(
            composite.kind,
            [layer._replace(colour="", shown=True, low=None, high=None) for layer in composite.layers],
            [picture._replace(shown=True, low=None, high=None) for picture in composite.pictures],
            colour=composite.colour,
            contours=composite.kind not in ("times", "channels"),  # (as composite_choices makes them)
            every=composite.every,
        )

    def _draw_layers_otherwise(self, field, value):
        """The ``field`` of the composite is to be ``value``."""
        from ..processing.composite_rules import LEVELS

        composite = self.composite._replace(**{field: value})
        if composite.contours and composite.levels is None and composite.kind == "times":
            composite = composite._replace(levels=LEVELS)  # (it has none by itself)
        if field in ("floor", "levels"):
            self.turn_composite(composite)
        else:
            self.set_composite(composite)

    # ------------------------------------------------------------ the menus
    def _offer_colours(self, number, place):
        menu = QMenu(self)
        self._fill_with_colours(menu, number)
        self._pop_up(menu, place)

    def _pop_up(self, menu, place):
        menu.setAttribute(Qt.WA_DeleteOnClose)
        menu.popup(place)

    def _fill_with_colours(self, menu, number):
        """``menu`` offers the colours that images can have."""
        from ..processing.colour_mixing import palette

        now = self.composite.layers[number].colour
        for name, colour in zip(COLOURS, palette(len(COLOURS))):
            action = menu.addAction(name)
            action.setData(colour)
            action.triggered.connect(lambda _on, colour=colour: self.colour_layer(number, colour))
        menu.addSeparator()
        menu.addAction("Other…").triggered.connect(lambda: self._other_colour(number, now))

        def swatches(theme):
            for action in menu.actions():
                if action.data():
                    action.setIcon(swatch_icon(action.data(), theme["text_faint"]))

        themed(menu, swatches)

    def _other_colour(self, number, now):
        colour = QColorDialog.getColor(QColor(now), self.window(), f"Colour of {self.layer_name(number)}")
        if colour.isValid():
            self.colour_layer(number, colour.name())

    def _offer_layer_menu(self, number, place):
        self._pop_up(self._layer_menu(number), place)

    def _layer_menu(self, number):
        """What can be done with an image of the composite."""
        composite, menu = self.composite, QMenu(self)
        menu.setToolTipsVisible(True)
        image = (*composite.layers, *composite.pictures)[number]
        why = self._why_it_stays(number)
        menu.addAction("Hide" if image.shown else "Show").triggered.connect(lambda: self.hide_layer(number))
        menu.addAction("It alone, or all again").triggered.connect(lambda: self.hide_layer(number, alone=True))
        if not self._colours_given(number)[0]:
            self._fill_with_colours(menu.addMenu("Colour"), number)
        menu.addSeparator()
        opened = menu.addAction("Open in a new tab")
        opened.setEnabled(bool(image.path))
        opened.triggered.connect(lambda: self._open_layer_apart(number))
        if image.source in self._fetching:
            menu.addAction("Stop fetching").triggered.connect(lambda: self.leave_image(number))
        elif image.source:
            nearest = menu.addAction("Nearest in time, from Helioviewer")
            nearest.setToolTip("The image nearest to that of this tab now, where a step has gone away from it")
            nearest.triggered.connect(lambda: self.fetch_image(image.source))
        remove = menu.addAction("Take out")
        remove.setEnabled(not why)
        remove.setToolTip(why)
        remove.triggered.connect(lambda: self.remove_layer(number))
        return menu

    def _open_layer_apart(self, number):
        window, count = self.window(), len(self.composite.layers)
        if number < count and self._is_remote_mode:
            path = self.layer_files()[number]
            pane = window.add_new_tab(os.path.basename(path))
            pane.open_server_place(f"{self._server_image.account}:{path}")
            return
        path = (*self.composite.layers, *self.composite.pictures)[number].path
        window.open_path(path, window.add_new_tab(os.path.basename(path)))
