"""
The inspector's page Measure: the numbers of the regions (core/region_panel.py),
those of the whole image and of its noise, and what the words mean.
"""

from PyQt5.QtCore import QSettings, Qt
from PyQt5.QtWidgets import QLabel, QToolButton

from ..tools.image_stats import FLUX, IN_A_REGION, IN_AN_IMAGE, NUMBERS, names_of, tips_of
from ..tools.noise_box import NoiseBox
from ..ui.controls import Section
from ..ui.icons import set_icon
from ..ui.styles import strong
from ..ui.value_rows import ValueRows, names_width
from ..utils.saved_settings import saved
from .info_page import NAMES as INFO_NAMES
from .panels import STATS_TO_COME

WORDS_SHOWN = "measure/words"
# The numbers whose names a newcomer may not know
WORDS = {
    FLUX: "all the radiation that comes from the region. 1 sfu = 10,000 Jy",
    "RMS": "the typical size of the values, whatever their sign",
    "Box RMS": "how much the image varies where there is no source",
    "Pos. DR": "the peak over the noise. The higher it is, the fainter the things one can trust",
}


class MeasurePageMixin:
    """Builds the page Measure of a pane.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.

    Host attributes/methods used:

    ``_blank_page``, ``create_region_blocks``, ``current_roi``, ``peak_link``, ``stats_table``, ``window``
    """

    def _measure_page(self):
        page, layout = self._blank_page("Measure")
        body = layout.parentWidget()  # (each block in its place from the first: see there)
        self.numbers_of_label = QLabel()  # (beside a composite: core/composite_layers.py)
        self.numbers_of_label.setObjectName("Hint")
        self.numbers_of_label.setWordWrap(True)
        self.numbers_of_label.setToolTip("Double-click another image of the composite, on the page Images, to have its numbers here")
        self.numbers_of_label.hide()
        layout.addWidget(self.numbers_of_label)
        # The values and the fields of the whole page begin at one place, and where those of the page Info do
        values_at = names_width([*names_of(IN_A_REGION).values(), *names_of(IN_AN_IMAGE).values(), *INFO_NAMES])
        for block in self.create_region_blocks(values_at, body):
            layout.addWidget(block)
        layout.addWidget(self._whole_image_section(values_at, body))
        self.noise_box = NoiseBox(self, values_at)
        layout.addWidget(self.noise_box)
        if saved(WORDS_SHOWN, True):
            layout.addWidget(self._words_section())
        layout.addStretch()
        return page

    def _whole_image_section(self, values_at, page):
        section = Section("Whole image", parent=page)
        self.image_info_label = QLabel(STATS_TO_COME)
        self.image_info_label.setObjectName("Hint")
        self.image_info_label.setWordWrap(True)
        section.body.addWidget(self.image_info_label)
        self.image_stats_table = ValueRows(names_of(IN_AN_IMAGE), tips_of(IN_AN_IMAGE), values_at=values_at, parent=section.content)
        self.image_stats_table.setAccessibleName("Numbers of the image")
        self.image_peak_link = self.peak_link("image")
        self.image_stats_table.add_link("Max", self.image_peak_link)
        self.image_stats_table.hide()
        section.body.addWidget(self.image_stats_table)
        return section

    def _words_section(self):
        """What the words mean, until the user closes it: for good, in all the
        images."""
        close = QToolButton()
        close.setObjectName("RowButton")
        close.setFixedSize(24, 24)
        close.setToolTip("Close this for good. The names of the numbers say the same when the pointer rests on them")
        close.setAccessibleName("Close “What is this?”")
        set_icon(close, "x")
        self.words_section = section = Section("What is this?", action=close)
        self._words = {}
        for key, what in WORDS.items():
            self._words[key] = said = QLabel(f"{strong(NUMBERS[key][0])}: {what}")
            said.setObjectName("Hint")
            said.setTextFormat(Qt.RichText)
            said.setWordWrap(True)
            section.body.addWidget(said)
        close.clicked.connect(self._close_the_words)
        return section

    def show_words(self):
        """What the words mean that are on the page now: an image of light has no
        noise, and only a region has a flux density."""
        for key, said in getattr(self, "_words", {}).items():
            of_a_region = key == FLUX
            table = self.stats_table if of_a_region else self.image_stats_table
            said.setVisible(table.shows(key) and not (of_a_region and self.current_roi is None))

    def _close_the_words(self):
        QSettings("SolarViewer", "SolarViewer").setValue(WORDS_SHOWN, False)
        for page in self.window().tabs:
            for pane in page.panes:
                if hasattr(pane, "words_section"):
                    pane.words_section.hide()

    def _fit_gaussian(self):
        """Measure > Fit a source, on this pane's region."""
        window = self.window()
        if hasattr(window, "fit_2d_gaussian"):
            window.fit_2d_gaussian()
