"""
What the pages of the Solar activity window show and what their words mean, for
"What is this?", and the window's keys.
"""

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QGridLayout, QLabel, QWidget

from ..ui.card import Card
from ..ui.styles import SPACE_L, SPACE_S

CARD_WIDTH = 480
# The name of a page: what it shows, and its words
EXPLAINED = {
    "Events": ("What NOAA's observers, the GOES satellites and the e-CALLISTO stations saw on the Sun that day.", (
        ("X-ray flare", "Its class is the peak of its X-rays: A, B, C, M, X, each ten times the one before. C is common, "
                        "X is rare: M1.2 is 1.2 × 10⁻⁵ W/m²."),
        ("H-alpha flare", "A flare as seen from the ground. 2B: the 2 is its area, S or 1 to 4, the B how bright it was: "
                          "F faint, N normal, B brilliant."),
        ("Radio burst", "Type III: electrons on their way out, a fast drift to lower frequencies. II: a shock, a slow drift. "
                        "IV: electrons held in loops, hours of continuum. V: a short continuum after type III. "
                        "III/2: the 2 is how strong it was, of 1 to 3."),
        ("CME", "A coronal mass ejection: a cloud of the corona thrown out into space."),
        ("sfu", "Solar flux unit, 10⁻²² W/m²/Hz: how bright a burst is at one radio frequency."),
        ("<  >  ~", "Before, after, about: nobody saw the moment itself."),
    )),
    "Flare lists": ("Flares that other instruments found, with many that are too faint for NOAA's list.", (
        ("EOVSA", "Flares in microwaves, 1 to 18 GHz, from the Owens Valley. Each opens its spectrum."),
        ("STIX", "Hard X-rays seen from Solar Orbiter, which can look at the far side of the Sun."),
        ("HEK", "Coronal waves and eruptions of filaments that people and programs marked in the images, "
                "from the Heliophysics Event Knowledgebase."),
        ("Class with ~", "STIX's own estimate of the GOES class."),
    )),
    "Radio spectra": ("The dynamic spectra of the day, a lane for each observatory: how bright the Sun was at each "
                      "frequency and time.", (
        ("How to read it", "Time goes to the right, the same in all lanes. High frequencies are at the top: what moves "
                           "out through the corona drifts down."),
        ("From space", "Wind and STEREO hear from 16 MHz down, far out in the solar wind. The ionosphere hides most of that from the ground."),
        ("From the ground", "From about 10 MHz up, the corona near the Sun, and only while the Sun is up at the observatory."),
        ("One time axis", "All in line with the day above. As published: the archives' own pictures, axes and all."),
    )),
    "Images": ("The Sun that day, near noon or near the time marked.", (
        ("AIA, SUVI, EUI", "The corona in the extreme ultraviolet. The number is the wavelength in ångström: each shows gas "
                           "of another temperature, from 0.05 to 10 million degrees."),
        ("HMI", "The surface: its magnetic field, white and black for the two polarities, and its sunspots."),
        ("LASCO, COR2", "Coronagraphs: a disk hides the Sun, and the corona around it shows, with its CMEs."),
        ("H-alpha", "The chromosphere from the ground: filaments, prominences and flares."),
    )),
    "CMEs": ("Coronal mass ejections: clouds of the corona thrown out into space, of the day and three days to each side.", (
        ("Speed", "300 to 3000 km/s. One of 1000 km/s takes about two days to the Earth."),
        ("Source", "Where on the Sun it came from: degrees north or south, and east or west of the middle of the disk."),
        ("Half angle", "Half of how wide its cone opens. An apparent halo is one that comes towards us, or goes away."),
        ("Earth-directed", "NASA's model has it reach the Earth, at the time given."),
    )),
    "Regions": ("The active regions, groups of sunspots with a number from NOAA, and how likely each was to flare.", (
        ("Location", "N14W42: 14° north, 42° west of the middle of the disk as seen from the Earth. West is right."),
        ("Area", "In MSH, millionths of the Sun's visible half. The whole surface of the Earth would be 170."),
        ("McIntosh", "Three letters, as Fkc: the kind of group (A a small one, to F the longest; H one old spot), its largest "
                     "spot (k is large and uneven), how full it is (c is compact). Long, large and compact ones flare most."),
        ("Magnetic class", "Alpha: one polarity. Beta: two, side by side. Gamma: mixed. Delta: both within one spot, "
                           "where the largest flares come from."),
        ("C, M, X flare", "How likely a flare of this class was within a day."),
    )),
    "Indices": ("What the Sun did to the space around the Earth that day.", (
        ("Kp", "How disturbed the Earth's magnetic field is, 0 to 9, every three hours. From 5 it is a storm, G1 to G5."),
        ("Dst", "How far a storm lowers the field at the equator, in nT: below −50 a storm, below −250 a great one."),
        ("Bz", "The solar wind's magnetic field, north or south. A southward one, below 0, lets the wind in."),
        ("F10.7", "The Sun's radio flux at 10.7 cm, in sfu: 70 on a quiet Sun, over 200 on an active one."),
        ("pfu", "Protons in a second on each square centimetre from each steradian. From 10 it is a radiation storm, S1 to S5."),
    )),
}  # fmt: skip

KEYS = (
    [
        ("The day", [
            ("Alt+Left  or  Alt+Right", "Previous / next day"),
            ("Ctrl+F", "Type a day, or a time: 2023-03-10 13:25"),
            ("F5", "Fetch this day again"),
        ]),
        ("The pages", [
            ("Ctrl+Tab  or  Ctrl+Shift+Tab", "Next / previous page"),
            ("Ctrl+PgDown  or  Ctrl+PgUp", "Next / previous page"),
        ]),
        ("The window", [
            ("F1", "These keys"),
            ("Ctrl+W", "Close it"),
        ]),
    ],
    [
        ("The time marked", [
            ("Left  or  Right", "A minute earlier / later"),
            ("[  or  ]", "To the previous / next event"),
            ("Enter", "On an event in the table: to its peak"),
            ("Esc", "Leave the event, the time marked, the zoom"),
        ]),
        ("With the mouse, in the day", [
            ("Click", "Mark a time, or choose an event"),
            ("Drag", "Zoom to a part of the day"),
            ("Double-click", "Back to the whole day"),
            ("Right-click", "What there is to do with an event"),
        ]),
    ],
)  # fmt: skip


def explain(page, button):
    """The card on ``page`` at its ``button``."""
    what, words = EXPLAINED[page]
    card = Card(page, button, width=CARD_WIDTH)
    card.setAttribute(Qt.WA_DeleteOnClose)
    lead = QLabel(what)
    lead.setWordWrap(True)
    card.add_wide(lead)
    table = QWidget()
    rows = QGridLayout(table)
    rows.setContentsMargins(0, 0, 0, 0)
    rows.setHorizontalSpacing(SPACE_L)
    rows.setVerticalSpacing(SPACE_S)
    rows.setColumnStretch(1, 1)
    for row, (word, meaning) in enumerate(words):
        name, text = QLabel(word), QLabel(meaning)
        name.setObjectName("Strong")
        text.setObjectName("SecondaryText")
        text.setWordWrap(True)
        rows.addWidget(name, row, 0, Qt.AlignTop)
        rows.addWidget(text, row, 1, Qt.AlignTop)
    card.add_wide(table)
    card.open_at(button, "below")
    return card
