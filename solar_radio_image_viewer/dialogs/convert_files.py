"""
Tools > Convert files…: new files of images in another unit, in other coordinates, of
single Stokes planes, or of another kind; one of these, or several in one go.

Each is a row of words, of which the first says what the images are now ("Jy/beam, as
now"): nothing is converted until another word is chosen. What cannot be converted says
so in place of the words. The new files are made by processing/conversions.py.
"""

from operator import attrgetter

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QWidget

from ..processing.conversions import SOLAR_GROWS, Wanted, convert_image, seconds_for, why_not_made
from ..processing.maps import in_unit
from ..processing.stokes import unit_name
from ..ui.batch import processes_at_once
from ..ui.batch_window import APART, READING, TOGETHER, BatchWindow
from ..ui.styles import CONTROL_HEIGHT
from ..ui.widgets import discard, hint, segmented
from ..utils.words import listed

NAME = "Convert files"
UNIT, FRAME, FORMAT = "unit", "frame", "format"  # what it can be opened for
FITS, CASA = "FITS", "CASA image"

# Of what a file can be converted to: its word, what that is, and the folder and the
# beginning of the names that are proposed for the new files
UNITS = {
    "Jy/beam": ("Jy/beam", "Flux density in each beam, from the brightness temperature, or from mJy/beam", "flux", "flux_"),
    "K": ("K", "Brightness temperature, from the flux density by the beam and the frequency of each image", "temperature", "tb_"),
}
FRAMES = {
    "radec": ("RA/Dec", "Right ascension and declination: the image is turned so that the north of the sky is up", "radec", "radec_"),
    "solar": ("Solar XY", "Solar X and Solar Y as seen from the observatory: the image is turned so that the north of\n"
                          "the Sun is up", "hpc", "hpc_"),
}
FORMATS = {
    FITS: (FITS, "One file, which nearly every program reads", "converted_fits", ""),
    CASA: (CASA, "A folder, for the tasks of CASA. It is always in RA/Dec: a CASA image has no Solar XY", "converted_casa", ""),
}


def _cannot(kinds, choices, now, lacks):
    """{a choice: why none of the ``kinds`` can be made that, in words for the user}.
    ``choices`` is {a choice: what ``now(kind)`` is of one that is that already}, and
    ``lacks(kind)`` is what it does not say that is needed for the other."""
    cannot = {}
    for choice, there in choices.items():
        others = [kind for kind in kinds if now(kind) not in (None, there)]
        if others and all(map(lacks, others)) and not any(now(kind) == there for kind in kinds):
            why = lacks(others[0])
            cannot[choice] = why if len(kinds) == 1 else f"Not one of them can be: {why[:1].lower()}{why[1:]}"
    return cannot


class Change(QWidget):
    """One thing that can be changed of the images: words on a track, the first of
    which is what they are ``now``. ``value`` is None where nothing changes, or what is
    chosen of ``choices`` {value: (its word, what it is, ...)}. What the user chose is
    kept in mind while there are images that cannot be made that."""

    chosen = pyqtSignal()

    def __init__(self, choices):
        super().__init__()
        self.choices = choices
        self.value = None
        self._wish = []  # the value the user chose last, if any
        self._offered = None  # (what they are now, the values on the track)
        self._row = QHBoxLayout(self)
        self._row.setContentsMargins(0, 0, 0, 0)
        self.setMinimumHeight(CONTROL_HEIGHT)
        self.track = None
        self.words = None  # instead of the track, where nothing can be chosen

    def offer(self, now, usual=None, but=()):
        """The images are ``now`` one of the choices, or None: of several, or something
        else. ``usual`` is what is chosen until the user chooses, where that is not what
        they are now, and ``but`` are choices that cannot be made: {value: why not}."""
        first = [] if now is None and usual is not None else [None]
        values = first + [value for value in self.choices if value != now]
        chosen = next((value for value in (*self._wish, usual, *values) if value in values and value not in but), values[0])
        others = self._offered != (now, values)
        if others:
            self._offered = now, values
            words = [self._word(value, now) for value in values]
            self._put(segmented(words, stretch=True))
            self.track.chosen.connect(self._choose)
            self.buttons = {value: self.track.layout().itemAt(at).widget() for at, value in enumerate(values)}
        if others or chosen != self.value:
            self._show(chosen)
        for value, button in self.buttons.items():
            button.setEnabled(value not in but)
            button.setToolTip(but[value] if value in but else self.choices.get(now if value is None else value, ("", "Each as it is now"))[1])

    def _word(self, value, now):
        if value is not None:
            return self.choices[value][0]
        return f"{self.choices[now][0]}, as now" if now in self.choices else "Keep"

    def say(self, text):
        """Nothing can be chosen: ``text`` is what they are."""
        self._offered = None
        self.value = None
        label = QLabel(text)
        label.setTextFormat(Qt.PlainText)
        self._put(label)
        self.track, self.words = None, label

    def _put(self, widget):
        for old in (self.track, self.words):
            if old is not None:
                discard(old)
        self.track, self.words, self.buttons = widget, None, {}
        self._row.addWidget(widget)

    def _show(self, value):
        self.value = value
        self.buttons[value].setChecked(True)
        self.track.follow(at_once=True)

    def _choose(self, at):
        self.value = self._offered[1][at]
        self._wish = [self.value]
        self.chosen.emit()

    def wish_for(self, value):
        """``value`` is chosen from now on, for all images that can be made that."""
        self._wish = [value]
        self._show(value)

    def choose(self, value):
        """Choose ``value``, if it can be, as a click on its word does."""
        if self.can(value):
            self.wish_for(value)
            self.chosen.emit()

    def can(self, value):
        return self.track is not None and value in self.buttons and self.buttons[value].isEnabledTo(self)

    def can_change(self):
        """Whether they can be anything but what they are now."""
        return any(map(self.can, self.choices))


class ConvertFiles(BatchWindow):
    """The window. ``what`` (UNIT, FRAME or FORMAT) is chosen from the beginning:
    the one that the images are not in."""

    NAME = NAME
    WHAT_TO_CHOOSE = "Choose what to change"
    WHAT_FOR = (
        "New files of your images: in K or in Jy/beam, in Solar XY or in RA/Dec,\n"
        "each Stokes plane by itself, as FITS files or as CASA images"
    )

    def __init__(self, parent=None, image=None, what="", note=""):
        super().__init__(parent, image, "convert", note)
        self._what = what  # until it is known what the images are
        self.unit, self.frame, self.format = Change(UNITS), Change(FRAMES), Change(FORMATS)
        self.unit_note, self.frame_note, self.format_note = (hint() for _ in range(3))
        self.add_row("Unit", self.unit, note=self.unit_note)
        self.add_row("Coordinates", self.frame, note=self.frame_note)
        self.add_stokes()
        self.add_row("File format", self.format, note=self.format_note)
        self.add_places()
        for change, name in ((self.unit, "Unit"), (self.frame, "Coordinates"), (self.format, "File format")):
            change.setAccessibleName(name)
            change.chosen.connect(self.refresh)
        self.refresh()

    def begin_with(self, image, what=""):
        if not self.batch_running():
            self._what = what
        super().begin_with(image)

    # ------------------------------------------------------------- the images decide
    def follow(self, kinds):
        no_unit = _cannot(kinds, {"Jy/beam": "jy", "K": "k"}, attrgetter("scale"), attrgetter("no_unit"))
        no_frame = _cannot(kinds, {frame: frame for frame in FRAMES}, attrgetter("frame"), attrgetter("no_turn"))
        if len(kinds) < len(self.images.files()):  # (one of the rest may have what these lack)
            lacking = no_unit or no_frame or not any(kind.scale for kind in kinds) or not any(kind.frame for kind in kinds)
            if lacking and not self.images.reading():
                self.images.look_at_all()
            no_unit, no_frame = {}, {}
        kinds = [kind for kind in kinds if not kind.trouble] or kinds
        self._follow_format(kinds, no_frame.get("radec"))
        self._follow_unit(kinds, no_unit)
        self._follow_frame(kinds, no_frame)
        self.follow_stokes(kinds)
        what, self._what = self._what, ""
        if what:
            change = {UNIT: self.unit, FRAME: self.frame, FORMAT: self.format}[what]
            other = {UNIT: ("K", "Jy/beam"), FRAME: ("solar", "radec"), FORMAT: (CASA, FITS)}[what]
            wanted = next((value for value in other if change.can(value)), None)
            if wanted is not None and change.value is None:
                change.wish_for(wanted)

    def _say_of_all(self, note, said):
        """``said`` stands in the ``note`` once the images have been looked at: at first
        only one of them is known, and what can be chosen is as that one has it."""
        note.setText(READING if self.images.reading() else said)

    def _by_number(self, one, several):
        """What is said of ``one`` image alone, or of ``several``."""
        return one if len(self.images.files()) == 1 else several

    def _follow_unit(self, kinds, cannot):
        scales = {kind.scale for kind in kinds}
        units = sorted({unit_name(kind.unit) for kind in kinds}, key=lambda unit: (not unit, unit.lower()))
        if scales == {None}:
            unit = units[0] if len(units) == 1 else "Several"
            self.unit.say(unit or "Not said")
            why = "Only Jy/beam and K can be converted" if any(units) else self._by_number(
                "The image does not say what its unit is", "The images do not say what their unit is")
            self._say_of_all(self.unit_note, why)
            return
        now = [unit for unit in UNITS if all(in_unit(kind.unit, unit) for kind in kinds)]
        self.unit.offer(now[0] if now else None, but=cannot)
        units = listed([unit or "no unit" for unit in units], "or")
        said = "K is the brightness temperature" if now else f"Now in {units}"
        self._say_of_all(self.unit_note, said if self.unit.can_change() else next(iter(cannot.values())))

    def _follow_frame(self, kinds, cannot):
        frames = {kind.frame for kind in kinds}
        if frames == {None}:
            self.frame.say("None")
            self._say_of_all(self.frame_note, self._by_number(
                "The image does not say where on the sky it is", "The images do not say where on the sky they are"))
            return
        known = frames - {None}  # (of one without coordinates the table says that)
        now = known.pop() if len(known) == 1 else None
        said = "In Solar XY the north of the Sun is up" if now else "Now in RA/Dec or in Solar XY"
        if self.makes_casa_images():
            said = "A CASA image is always in RA/Dec"
            cannot = {**cannot, "solar": said}
            self.frame.offer(None if now == "solar" else now, usual="radec" if now == "solar" else None, but=cannot)
        else:
            self.frame.offer(now, but=cannot)
            said = said if self.frame.can_change() else next(iter(cannot.values()))
        self._say_of_all(self.frame_note, said)

    def _follow_format(self, kinds, no_radec):
        """``no_radec``: why they cannot be in RA/Dec, as a CASA image is."""
        casa, packed = {kind.casa for kind in kinds}, any(kind.packed for kind in kinds)
        cannot = {CASA: no_radec} if no_radec else {}
        if casa == {True}:
            self.format.offer(CASA, usual=FITS)
        elif casa == {False} and not packed:
            self.format.offer(FITS, but=cannot)
        else:
            self.format.offer(None, usual=FITS, but=cannot)
        folders = "A CASA image is a folder" + ("" if self.makes_casa_images() else ", in RA/Dec")  # (else the coordinates say that)
        self.format_note.setText("They are compressed now, the new files are not" if packed else folders)

    # -------------------------------------------------------------- what was chosen
    def _stay_casa(self):
        """Whether the images are CASA images, and stay that."""
        return self.format.value is None and self.format._offered is not None and self.format._offered[0] == CASA

    def makes_casa_images(self):
        return self.format.value == CASA or self._stay_casa()

    def wanted(self):
        """What the new files are to be, as processing.conversions takes it."""
        frame = None if self.makes_casa_images() and self.frame.value == "radec" else self.frame.value
        return Wanted(frame, self.unit.value, self.makes_casa_images())

    def _changes(self):
        """What is chosen: the rows of UNITS, FRAMES and FORMATS that are not as now, in
        the order in which the names have them."""
        rows = [(self.unit, UNITS), (self.frame, FRAMES), (self.format, FORMATS)]
        return [choices[change.value] for change, choices in rows if change.value is not None]

    def why_not(self, kind):
        stokes = self.stokes()
        return why_not_made(kind, self.wanted(), None if stokes in (TOGETHER, APART) else stokes)

    def idle(self):
        if self._changes() or self.stokes() != TOGETHER:
            return ""
        ways = ["another unit"] if self.unit.can_change() else []
        ways += ["other coordinates"] if self.frame.can_change() else []
        ways += ["single Stokes planes"] if not self.stokes_label.isHidden() else []
        ways += ["another file format"] if self.format.can_change() else []
        if not ways and self.images.reading():
            return READING
        return f"Choose {listed(ways or ['other images'], 'or')}"

    def suggested(self):
        """Those of 1.4 for each conversion alone; of several, the names say all of them."""
        changes, stokes = self._changes(), self.stokes()
        done = [change for change in changes if change[0] != FITS] or changes
        names = "".join(change[3] for change in changes) + "*"
        if stokes not in (TOGETHER, APART):
            names += f"_{stokes}"
        if stokes != TOGETHER and not [change for change in changes if change[0] != FITS]:
            folder = "stokes"
        else:
            folder = done[0][2] if len(done) == 1 else "converted"
        return folder, names + (".image" if self.makes_casa_images() else ".fits")

    # ------------------------------------------------------------- what one will get
    def facts(self, files, tasks):
        wanted, stokes = self.wanted(), self.stokes()
        ways = [UNITS[wanted.unit][0]] if wanted.unit else []
        ways += [FRAMES[self.frame.value][0]] if self.frame.value else []
        said = [f"In {listed(ways)}"] if ways else []
        if stokes == APART:
            said.append("one for each Stokes plane")
        elif stokes != TOGETHER:
            said.append(f"Stokes {stokes} alone")
        text = " · ".join(said)
        return text[:1].upper() + text[1:]

    def bytes_made(self, kinds, files):
        alone = self.stokes() not in (TOGETHER, APART)
        each = [kind.bytes / (len(kind.stokes) if alone else 1) for kind in kinds if not kind.trouble]
        if not each:
            return None
        return sum(each) / len(each) * len(files) * (SOLAR_GROWS if self.frame.value == "solar" else 1)

    def seconds(self, kinds, files):
        known = [kind for kind in kinds if not kind.trouble]
        wanted = self.wanted()
        each = sum(seconds_for(kind, wanted) for kind in known) / max(1, len(known))
        at_once = min(processes_at_once(), len(files))
        return (6 if wanted.casa else 3) + each * len(files) / at_once

    def run(self, tasks):
        wanted = self.wanted()
        self.start_batch(convert_image, [(*task, wanted) for task in tasks])
