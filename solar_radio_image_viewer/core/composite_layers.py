"""
The composite of a pane on the inspector's page Images (ui/layer_list.py): what is
in it (core/composite.py), and having it changed.

Every change is a new Composite for ``set_composite``. While a slider is dragged, or
the wheel turns, only the picture is drawn, and the whole figure once that rests.
What works on the colours of one image, which would change nothing on screen, is
greyed as long as the composite is there in its place.
"""

import logging
import os
import threading

from PyQt5.QtCore import QObject, Qt, pyqtSignal
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import QColorDialog, QMenu, QVBoxLayout, QWidget

from ..processing.stokes import product_title
from ..tools.geometry import pixel_at
from ..ui.errors import ONE_IMAGE_NEEDED
from ..ui.icons import tile_icon
from ..ui.image_rows import Line
from ..ui.layer_list import LayersBlock, One
from ..ui.messages import toast
from ..ui.styles import SPACE_S, themed
from ..ui.widgets import link_button
from .loading import BEAM_TIP, NO_BEAM

logger = logging.getLogger(__name__)

COLOURS = "Red", "Vermilion", "Amber", "Yellow", "Green", "Cyan", "Azure", "Blue"  # colour_mixing.PALETTE[8]
TURNED = "low", "high", "gamma", "top", "colormap"  # of an image: drawn at once, while one goes on
STEPS_THROUGH = "Step through these images"
MORE = 1.1  # times the usual step of a folder: an image that far off is not the nearest there could be


class _Steps(QObject):
    """The usual time between the images of a folder, looked up once for each kind of
    them, on a thread; ``found`` when another is known."""

    found = pyqtSignal()

    def __init__(self):
        super().__init__()
        self._seconds = {}

    def of(self, path, kind):
        """In seconds, for the images beside ``path`` that are of this ``kind``; None while
        that is not known, and for one alone."""
        which = os.path.dirname(path), kind
        if which not in self._seconds:
            self._seconds[which] = None
            threading.Thread(target=self._look, args=(path, which), name="step-of-folder", daemon=True).start()
        return self._seconds[which]

    def _look(self, path, which):
        from ..processing.nearest import step_beside

        try:
            self._seconds[which] = step_beside(path)
        except Exception:
            logger.exception("How far apart the images of a folder are could not be found out")
            return
        if self._seconds[which]:
            self.found.emit()


_steps = _Steps()


class CompositeLayersMixin:
    """The images of a pane's composite in its inspector.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_available_stokes``, ``chosen_block``, ``cmap_combo``, ``composite``, ``composite_around``,
    ``composite_files``, ``_composite_stays``, ``composite_images``,
    ``current_image_data``, ``facts_on_screen``,
    ``fetch_image``, ``_fetching``,
    ``fetching_words``, ``go_to_file``, ``go_to_plane``, ``image_summary_meta``,
    ``intensity_block``, ``_is_remote_mode``, ``layer_files``, ``leave_image``,
    ``info_of_label``, ``numbers_of_label``, ``offer_composites``, ``own_name``, ``page``, ``painted_composite``,
    ``passing``, ``plane``, ``planes``, ``psf``,
    ``_server_image``, ``set_composite``, ``show_beam_checkbox``, ``show_composite``,
    ``show_status_message``, ``shown_composite``, ``_sky_view``, ``source_path``,
    ``stokes_combo``, ``stokes_picker``, ``stretch_combo``, ``_threshold_controls``, ``timeline``,
    ``turn_composite``, ``_update_stokes_combo_state``, ``_view_asked``, ``_view_kind``, ``window``,
    ``_withdraw_undo``
    """

    layers_block = None
    _layer_chosen = None  # the number of the image whose row the user chose, None: that of the pane
    _layers_were = ()  # the images there were when the rows were filled last, as _which_layers has them
    _undo_at = None  # the image on screen when Undo was offered for a change of the composite
    _image_size = ""  # what the Image block says of the size of the image
    _stokes_held = False  # the Stokes products are greyed for the composite
    _taken_apart = None  # the composite whose last other image was taken out: put in again it is as it was
    _composite_state = False, False, False  # is there one, is it on screen, in the place of the image: as last told
    _beam_lent = False  # the Beam switch works for the beams of the composite alone

    def setup_layers_block(self):
        block = self.layers_block = LayersBlock()
        block.hide()
        rows, one = block.list, block.one
        rows.picked.connect(self.choose_layer)
        rows.taken.connect(self.go_to_layer)
        rows.turned.connect(self.hide_layer)
        rows.colour_wanted.connect(self._offer_colours)
        rows.menu_wanted.connect(self._offer_layer_menu)
        rows.remove_wanted.connect(self.remove_layer)
        rows.stop_wanted.connect(self.leave_image)
        one.changed.connect(self._draw_one_otherwise)
        one.take_wanted.connect(lambda: self.go_to_layer(self.chosen_layer()))
        one.reset_wanted.connect(self.reset_layer)
        one.colour_wanted.connect(lambda: self._other_colour(self.chosen_layer()))
        block.add_wanted.connect(lambda: self.offer_composites())
        block.place_wanted.connect(lambda: self.window().show_phase_shift_dialog())
        block.reset_wanted.connect(self.reset_composite)
        block.changed.connect(self._draw_layers_otherwise)
        _steps.found.connect(self._steps_found, Qt.QueuedConnection)
        return block

    def _steps_found(self):
        if self.shown_composite() is not None:
            self.show_layers()

    def settings_of_chosen(self, body):
        """The place on the page Display (``body``) for what can be set for the image of
        a composite that is chosen, in the place of the settings of an image alone."""
        place = QWidget(body)
        layout = QVBoxLayout(place)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE_S)
        others = link_button("The other images, and how all are drawn", lambda: self.page.show_page("Images"), flush=True)
        others.setToolTip("The page Images: choose there which of them this is about")
        layout.addWidget(others, 0, Qt.AlignLeft)
        place.hide()
        return place

    def place_settings(self):
        """What can be set for the image that is chosen is on the page that is open: on
        Display, or under the rows of the page Images."""
        if self.page is not None:
            tabs, drawn = self.page.inspector_tabs, self.shown_composite() is not None
            on_display = drawn and tabs.tabText(tabs.currentIndex()) == "Display"
            self.layers_block.lend_one(self.chosen_block.layout() if on_display else None)
            self.chosen_block.setVisible(drawn)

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
        if self._undo_at is not None and self._undo_at != self.composite_files()[1]:
            self._undo_at = None
            self._withdraw_undo()  # (it would bring images of another time back)
        if self.composite is not None:
            count = len(self.composite.layers) + len(self.composite.pictures)
            self.layers_block.show_which(drawing is not None, f"The {count} images of the composite wait: C shows them")
        if drawing is not None:
            self._show_drawing(drawing)
        self.place_settings()
        state = self.composite is not None, drawing is not None, painted
        if state != self._composite_state:
            begun = state[0] and not self._composite_state[0]
            self._composite_state = state
            if self.page.active_pane is self:
                self.page.refresh_pages()
                if begun:
                    self.page.show_page("Images")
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
        from ..processing.composite_words import column_text, meaning_text

        composite, facts = drawing.composite, drawing.facts
        of_v = composite.kind == "polarization"
        self._keep_the_chosen()
        lines, chosen = self._layer_lines(), self.chosen_layer()
        self.layers_block.show_layers(lines, column_text(facts, self._in_kelvin()), chosen)
        self._show_one(next(line for line in lines if line.number == chosen))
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
            composite, floor, levels, meaning_text(facts),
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
        from ..processing.composite_words import in_words, offset_text, value_tip

        layers, value, busy = self.composite.layers, row.value, False
        name = os.path.basename(image.path)
        if number < len(layers) and of_channels(layers):
            name += f", {self.planes()[image.plane].name}"
        waits = self.fetching_words(image)
        if waits is not None:
            value, tip, again = waits
            busy = not again
            if again:
                tip += f"\nDouble-click to {again[:1].lower()}{again[1:]}"
        elif drawn.error:
            tip = f"{name}\n{drawn.error}" if name else drawn.error
        elif number == own:
            tip = f"{name}\nThe image of this tab: the values under the pointer, the numbers and the regions are of it"
            if self.own_product():
                tip += f", in {self.own_product()}"
        else:
            what = self._taking(number)[1]
            tip = f"{name}\nA click shows what can be set for it, a double-click {what[:1].lower()}{what[1:]}"
        facts = self.shown_composite().facts
        if number in facts.lineless:
            tip += f"\nNo contour: at its level it is less than {CLEAR} σ above the noise"
        colours, given = self._colours_given(number)
        step = None if self._is_remote_mode or image.stays or not row.offset else _steps.of(image.path, row.name)
        alone = step is not None and abs((drawn.time - facts.time).total_seconds()) > MORE * step
        if alone:
            tip += f"\nIts folder has none nearer in time, though its images are {offset_text(step)[1:]} apart"
        return Line(
            number, row.name, in_words(row.offset), row.offset, value, "" if colours else image.colour, colours, given,
            image.shown, row.drawn, row.far or alone, own=number == own, why_kept=self._why_it_stays(number), busy=busy, tip=tip,
            value_tip=value_tip(facts, number) if row.drawn else "",
        )

    # ------------------------------------------------------ the one chosen
    def chosen_layer(self):
        """The number of the image whose settings stand under the rows: that of the
        pane, until the user chooses another."""
        if self._layer_chosen is not None:
            return self._layer_chosen
        own = self.own_number()
        return 0 if own is None else own

    def choose_layer(self, number):
        """What stands under the rows is about the image ``number`` from now on."""
        self._layer_chosen = number
        self.show_layers()

    def _which_layers(self):
        """What tells the images of the composite from one another, whatever the time."""
        composite = self.composite
        return [(layer.stokes, layer.frequency, layer.offset, layer.plane) for layer in composite.layers] + [
            (picture.ring, picture.source, os.path.dirname(picture.path)) for picture in composite.pictures
        ]

    def _keep_the_chosen(self):
        """The rows are of other images: the one that came is chosen, or it is the one
        that was as long as it is there."""
        there, were = self._which_layers(), self._layers_were
        if there == were:
            return
        came = [number for number, which in enumerate(there) if which not in were]
        chosen = were[self._layer_chosen] if self._layer_chosen is not None and self._layer_chosen < len(were) else None
        self._layers_were = there
        if were and len(came) == 1 and len(there) > len(were):
            self._layer_chosen = came[0]
        else:
            self._layer_chosen = there.index(chosen) if chosen in there else None

    def _show_one(self, line):
        """What can be set for the image of the ``line``."""
        from ..processing.colour_mixing import palette

        self.layers_block.one.show_one(self._one_of(line), tuple(zip(COLOURS, palette(len(COLOURS)))))

    def _one_of(self, line):
        """The One of the image that has this ``line``."""
        from ..processing.composite_words import when_text

        facts, number = self.shown_composite().facts, line.number
        composite, count = facts.composite, len(facts.layers)
        image, drawn = (*composite.layers, *composite.pictures)[number], (*facts.layers, *facts.pictures)[number]
        waits = self.fetching_words(image)
        if waits is not None:
            return One(number, line.name, why=waits[1], take_words=waits[2])
        took = {} if line.own or drawn.error else dict(zip(("take_words", "take_tip"), self._taking(number)))
        one = One(number, line.name, when_text(drawn.time, facts.time), line.offset, line.far, why=drawn.error, **took)
        steps = self.timeline.wanted and not line.own and bool(image.path)
        if steps and (number >= count or image.like):
            one = one._replace(stays=image.stays)
        if not line.drawn:
            return one
        made = self._as_made(composite)
        began = (*made.layers, *made.pictures)[number]
        one = one._replace(colour=line.colour, changed=image._replace(shown=True) != began)
        if number < count and composite.kind != "channels":
            return one
        one = one._replace(range=drawn.range[:2], unit=drawn.unit)
        if number < count:
            return one
        return one._replace(
            colormap="" if facts.coloured else drawn.colormap or "gray",
            gamma=image.gamma, top=image.top if facts.coloured else None, usual=(began.gamma, began.top),
        )

    def _taking(self, number):
        """(what makes the image ``number`` that of the pane, in words, what that is)."""
        composite, own = self.composite, self.own_number()
        images = (*composite.layers, *composite.pictures)
        if own is not None and images[own].path and images[own].path == images[number].path:
            return "Measure on this one", "The values under the pointer, the numbers and the regions are of it then"
        return STEPS_THROUGH, "Has ‹ and › go through its images, and what you measure is of it"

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
        return tuple(to_hex(colormap(part / 4)) for part in range(5)), "The colours of its colormap"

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

    def name_layers(self):
        """The rows are of the images on the screen, also while others pass there:
        their times, how far each is from the first, and their peaks."""
        facts = self.facts_on_screen()
        if facts is None:
            return
        from ..processing.composite_words import in_words, layer_row, picture_row

        kelvin, count, passes = self._in_kelvin(), len(facts.layers), self.passing is not None
        for row in self.layers_block.rows:
            number = row.line.number
            if not passes or number - count >= len(facts.pictures):
                row.show_other()
                continue
            its = layer_row(facts, number, kelvin) if number < count else picture_row(facts, number - count)
            row.show_other(its.name, in_words(its.offset), its.offset, its.value)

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
        for label in (self.numbers_of_label, self.info_of_label):
            label.setText(f"Of {name} alone, not of the composite" if name else "")
            label.setVisible(bool(name))

    def _grey_the_colours(self, painted):
        """What changes the colours of the pane's image, or which of its Stokes
        products is shown, greyed while the composite is there in its place.
        (Each new drawing offers them first: show_image_context.)"""
        if painted:
            for control in (
                self.stokes_combo, self.stretch_combo, self.cmap_combo, *self._threshold_controls,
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
        stays as it is: only what is measured is another image, and which images
        one goes through. One that is still to come from Helioviewer is asked for."""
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

    def take_moved(self, path):
        """The file ``path`` in the place of the image of the pane, of which it was made
        (dialogs/phase_shift.py), in the pane and in its composite: that keeps the colours,
        the levels and the view it has."""
        composite, number, before = self.composite, self.own_number(), self.source_path()
        layers, pictures = (
            tuple(image._replace(path=path) if image.path == before else image for image in images)
            for images in (composite.layers, composite.pictures)
        )
        if self.set_composite(composite._replace(layers=layers, pictures=pictures)):
            self.go_to_layer(number)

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
        self._draw_one(number, self.composite.layers[number]._replace(colour=colour))

    def remove_layer(self, number, said=""):
        """Take an image out, of which is ``said`` that (else that it was taken out).
        That of the pane can only be hidden, and one alone is no composite."""
        composite = self.composite
        images, count = [*composite.layers, *composite.pictures], len(composite.layers)
        why = self._why_it_stays(number)
        if why:
            self.show_status_message(f"{why}: hide it with its eye instead")
            return
        name, path = self.layer_name(number), images[number].path
        images[number] = None
        layers = tuple(image for image in images[:count] if image)
        pictures = tuple(image for image in images[count:] if image)
        left = len(layers) + len(pictures) > 1 and composite._replace(
            layers=layers, pictures=pictures, every=composite.every and number >= count
        )
        beside = any(pane is not self and pane.source_path() == path for pane in self.images_beside())
        alone = ": it stays beside this image" if beside else ": one image is left"  # (as the page Images has it)
        self._taken_apart = None if left else composite
        self._change_with_undo(left or None, said or f"{name} taken out" + ("" if left else alone))

    def _why_it_stays(self, number):
        """Why an image cannot be taken out, "" if it can."""
        if self.composite.kind == "polarization":
            return "Stokes I and V are of one image"
        return "The image of this tab is always in its composite" if number == self.own_number() else ""

    def _change_with_undo(self, composite, said):
        """The pane has ``composite``, None for the image alone; the notice that says
        what was done offers to take it back."""
        before, around, chosen, at = self.composite, self.composite_around, self._layer_chosen, self.composite_files()[1]

        def put_back():
            if self.current_image_data is not None and self.composite_files()[1] == at:
                self._layer_chosen, self._undo_at = chosen, None
                self.set_composite(before, around)

        if self.set_composite(composite):
            self._withdraw_undo()
            self._undo_at = at
            self.page.undo_offered = toast(self, said, link=("Undo", put_back)), said

    def reset_composite(self):
        """All images shown, in the colours and at the levels they had when it
        was made."""
        self._change_with_undo(self._as_made(self.composite), "The images are drawn as when the composite was made")

    def reset_layer(self):
        """The image that is chosen has the look it had then."""
        number = self.chosen_layer()
        made = self._as_made(self.composite)
        shown = (*self.composite.layers, *self.composite.pictures)[number].shown
        self._draw_one(number, (*made.layers, *made.pictures)[number]._replace(shown=shown))

    def _as_made(self, composite):
        """The ``composite`` with nothing of what a user can set."""
        from ..processing.composite import as_it_began, new_composite

        made = new_composite(
            composite.kind,
            [layer._replace(colour="", shown=True, low=None, high=None) for layer in composite.layers],
            [as_it_began(picture) for picture in composite.pictures],
            colour=composite.colour,
            contours=composite.kind not in ("times", "channels"),  # (as composite_choices makes them)
            every=composite.every,
        )
        colour = self._colour_of_lines(composite)
        return made._replace(layers=(made.layers[0]._replace(colour=colour),)) if colour else made

    def _colour_of_lines(self, composite):
        """The colour for the lines of one image over pictures that have their own colours by
        now, "" where it is the one that it has over a grey picture."""
        from ..processing.colour_mixing import seen_best_on
        from ..processing.colormaps import named_or_grey

        drawing = self.shown_composite()
        if composite.colour or len(composite.layers) != 1 or drawing is None:
            return ""
        under = [drawn.colormap for drawn in drawing.facts.pictures if drawn.colormap]
        return seen_best_on(named_or_grey(under[0])) if under else ""

    def _draw_layers_otherwise(self, fields):
        """The ``fields`` of the composite are to be these."""
        from ..processing.composite_rules import LEVELS

        if self.composite is None:  # (closed while a number of it was being typed)
            return
        composite = self.composite._replace(**fields)
        if "colour" in fields:  # (what is under them is grey the one way, and in its colours the other)
            composite = self._in_first_colours(composite)
        if not (composite.colour or composite.contours):
            self.show_layers()  # (without its last level: one of the two has to stay)
            return
        if composite.contours and composite.levels is None and composite.kind == "times":
            composite = composite._replace(levels=LEVELS)  # (it has none by itself)
        if fields.keys() <= {"floor", "levels"}:
            self.turn_composite(composite)
        else:
            self.set_composite(composite)

    def _in_first_colours(self, composite):
        """The layers of ``composite`` that have the colour they got by themselves in the one
        they get as it is drawn now; a colour that was chosen stays."""
        before, now = self._as_made(self.composite).layers, self._as_made(composite).layers
        return composite._replace(layers=tuple(
            layer._replace(colour=new.colour) if layer.colour == old.colour else layer
            for layer, old, new in zip(composite.layers, before, now)
        ))

    def _draw_one_otherwise(self, field, value):
        """The ``field`` of the image that is chosen is to be ``value``."""
        number = self.chosen_layer()
        image = (*self.composite.layers, *self.composite.pictures)[number]
        self._draw_one(number, image._replace(**{field: value}), turning=field in TURNED)

    def _draw_one(self, number, image, turning=False):
        """The image ``number`` of the composite is ``image`` from now on; ``turning``:
        the user goes on, and only the picture is drawn until that rests."""
        images, count = [*self.composite.layers, *self.composite.pictures], len(self.composite.layers)
        images[number] = image
        composite = self.composite._replace(layers=tuple(images[:count]), pictures=tuple(images[count:]))
        (self.turn_composite if turning else self.set_composite)(composite)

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

        for name, colour in zip(COLOURS, palette(len(COLOURS))):
            action = menu.addAction(name)
            action.setData(colour)
            action.triggered.connect(lambda _on, colour=colour: self.colour_layer(number, colour))
        menu.addSeparator()
        menu.addAction("Other…").triggered.connect(lambda: self._other_colour(number))

        def swatches(theme):
            for action in menu.actions():
                if action.data():
                    action.setIcon(tile_icon(action.data(), theme["text_3"]))

        themed(menu, swatches)

    def _other_colour(self, number):
        now = self.composite.layers[number].colour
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
        beside = composite.layers if number < len(composite.layers) else composite.pictures
        if len(beside) > 1:
            others = any(other.shown for other in beside if other is not image)
            alone = menu.addAction("Show this one alone" if others else "Show all again")
            alone.triggered.connect(lambda: self.hide_layer(number, alone=True))
        if not self._colours_given(number)[0]:
            self._fill_with_colours(menu.addMenu("Colour"), number)
        menu.addSeparator()
        if number != self.own_number():
            words, what = self._taking(number)
            takes = menu.addAction(words)
            takes.setToolTip(what)
            takes.triggered.connect(lambda: self.go_to_layer(number))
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
