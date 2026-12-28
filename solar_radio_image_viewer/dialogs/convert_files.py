"""
Tools > Convert files…: new files of images in another unit, in other coordinates, of
single Stokes planes, or of another kind; one of these, or several in one go.

Each is a row of words, of which the first says what the images are now ("Jy/beam, as
now"): nothing is converted until another word is chosen. What cannot be converted says
so in place of the words. The new files are made by processing/conversions.py.
"""

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QWidget

from ..processing.conversions import SOLAR_GROWS, Wanted, convert_image, seconds_for
from ..processing.maps import in_unit
from ..processing.stokes import STANDARD_STOKES, unit_name
from ..ui.batch import processes_at_once
from ..ui.batch_window import BatchWindow
from ..ui.controls import RestOfChoice
from ..ui.styles import CONTROL_HEIGHT
from ..ui.widgets import discard, segmented

NAME = "Convert files"
UNIT, FRAME, FORMAT = "unit", "frame", "format"  # what it can be opened for
FITS, CASA = "FITS", "CASA image"
TOGETHER, EACH = "All", "Split"  # as BatchWindow.stokes says it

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


def _listed(words, last="and"):
    """"a, b and c"."""
    return f"{', '.join(words[:-1])} {last} {words[-1]}" if len(words) > 1 else "".join(words)


class Change(QWidget):
    """One thing that can be changed of the images: words on a track, the first of
    which is what they are ``now``. ``value`` is None as long as nothing changes, or what
    was chosen of ``choices`` {value: (its word, what it is, ...)}."""

    chosen = pyqtSignal()

    def __init__(self, choices):
        super().__init__()
        self.choices = choices
        self.value = None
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
        if self._offered != (now, values):
            keep = self.value if self.value is not None and self.value in values else usual if usual in values else values[0]
            self._offered = now, values
            words = [self._word(value, now) for value in values]
            self._put(segmented(words, stretch=True))
            self.track.chosen.connect(self._choose)
            self.buttons = {value: self.track.layout().itemAt(at).widget() for at, value in enumerate(values)}
            self._show(keep)
        for value, button in self.buttons.items():
            why_not = but.get(value) if but else None
            button.setEnabled(not why_not)
            button.setToolTip(why_not or self.choices.get(now if value is None else value, ("", "Each as it is now"))[1])
        if but and self.value in but:
            self._show(values[0])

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
        self.chosen.emit()

    def choose(self, value):
        """Choose ``value``, if it can be, as a click on its word does."""
        if self.track is not None and value in self.buttons and self.buttons[value].isEnabled():
            self._show(value)
            self.chosen.emit()

    def can(self, value):
        return self.track is not None and value in self.buttons and self.buttons[value].isEnabled()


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
        self.unit_note, self.frame_note, self.format_note = (self._note() for _ in range(3))
        self.add_row("Unit", self.unit, note=self.unit_note)
        self.add_row("Coordinates", self.frame, note=self.frame_note)
        self.stokes_track = segmented(("All", "Apart"))
        self.stokes_alone = RestOfChoice("Only")
        self.stokes_track.take_rest(self.stokes_alone, self.stokes_alone.is_on)
        self.stokes_note = self._note()
        self._stokes_label = self.add_row("Stokes", self.stokes_track, note=self.stokes_note)
        self._planes = ()  # those there are, of which one can be chosen alone
        self.add_row("File format", self.format, note=self.format_note)
        self.add_places()
        for row, name in ((self.unit, "Unit"), (self.frame, "Coordinates"), (self.format, "File format"), (self.stokes_track, "Stokes")):
            row.setAccessibleName(name)
        for change in (self.unit, self.frame, self.format):
            change.chosen.connect(self.refresh)
        self.stokes_track.chosen.connect(self._stokes_chosen)
        self.stokes_alone.chosen.connect(self._plane_chosen)
        self.refresh()

    @staticmethod
    def _note():
        note = QLabel()
        note.setObjectName("Hint")
        note.setTextFormat(Qt.PlainText)
        note.setWordWrap(True)
        return note

    def begin_with(self, image, what=""):
        if not self.batch_running():
            self._what = what
        super().begin_with(image)

    # ------------------------------------------------------------- the images decide
    def follow(self, kinds):
        kinds = [kind for kind in kinds if not kind.trouble] or kinds
        self._follow_format(kinds)
        self._follow_unit(kinds)
        self._follow_frame(kinds)
        self._follow_stokes(kinds)
        what, self._what = self._what, ""
        if what:
            change = {UNIT: self.unit, FRAME: self.frame, FORMAT: self.format}[what]
            other = {UNIT: ("K", "Jy/beam"), FRAME: ("solar", "radec"), FORMAT: (CASA, FITS)}[what]
            wanted = next((value for value in other if change.can(value)), None)
            if wanted is not None and change.value is None:
                change._show(wanted)

    def _follow_unit(self, kinds):
        scales = {kind.scale for kind in kinds}
        units = sorted({unit_name(kind.unit) for kind in kinds}, key=lambda unit: (not unit, unit.lower()))
        if scales == {None}:
            unit = units[0] if len(units) == 1 else "Several"
            self.unit.say(unit or "Not said")
            self.unit_note.setText(
                "Only Jy/beam and K can be converted" if any(units) else "The images do not say what their unit is")
            return
        now = [unit for unit in UNITS if all(in_unit(kind.unit, unit) for kind in kinds)]
        self.unit.offer(now[0] if now else None)
        units = _listed([unit or "no unit" for unit in units], "or")
        self.unit_note.setText("K is the brightness temperature" if now else f"Now in {units}")

    def _follow_frame(self, kinds):
        frames = {kind.frame for kind in kinds}
        if frames == {None}:
            self.frame.say("None")
            self.frame_note.setText("The images do not say where on the sky they are")
            return
        no_solar = {"solar": "A CASA image is always in RA/Dec"} if self.format.value == CASA or self._stay_casa() else {}
        now = frames.pop() if len(frames) == 1 else None
        if no_solar and now == "solar":
            self.frame.offer(None, usual="radec", but=no_solar)
        else:
            self.frame.offer(now, but=no_solar)
        self.frame_note.setText("In Solar XY the north of the Sun is up" if now else "Now in RA/Dec or in Solar XY")

    def _follow_format(self, kinds):
        casa, packed = {kind.casa for kind in kinds}, any(kind.packed for kind in kinds)
        if casa == {True}:
            self.format.offer(CASA, usual=FITS)
        elif casa == {False} and not packed:
            self.format.offer(FITS)
        else:
            self.format.offer(None, usual=FITS)
        self.format_note.setText("They are compressed now, the new files are not" if packed else "A CASA image is a folder, in RA/Dec")

    def _follow_stokes(self, kinds):
        planes = [plane for plane in STANDARD_STOKES if any(plane in kind.stokes for kind in kinds)]
        several = any(len(kind.stokes) > 1 for kind in kinds)
        self.show_row(self._stokes_label, several)
        if planes == self._planes:
            return
        before, self._planes = self.stokes(), planes
        self.stokes_alone.offer([(f"Only {plane}", "") for plane in planes])
        if before in planes:
            self._choose_plane(planes.index(before))
        elif before not in (TOGETHER, EACH) or not several:
            self.stokes_track.choose(0)
        self._say_stokes()

    # --------------------------------------------------------------------- Stokes
    def _stokes_chosen(self, _at):
        self.stokes_alone.choose(-1)
        self._say_stokes()
        self.refresh()

    def _plane_chosen(self, number):
        self._choose_plane(number)
        self.refresh()

    def _choose_plane(self, number):
        """One plane alone: none of the words before it."""
        group = self.stokes_track.layout().itemAt(0).widget().group()
        group.setExclusive(False)
        for button in group.buttons():
            button.setChecked(False)
        group.setExclusive(True)
        self.stokes_alone.choose(number)
        self._say_stokes()

    def _say_stokes(self):
        self.stokes_note.setText({TOGETHER: "All planes in one file", EACH: "A file for each plane"}.get(self.stokes(), "That plane alone"))

    def stokes(self):
        if self.stokes_alone.is_on():
            return self.stokes_alone.text().split()[-1]
        return EACH if self.stokes_track.index() == 1 else TOGETHER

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

    def idle(self):
        if self._changes() or self.stokes() != TOGETHER:
            return ""
        ways = ["another unit"] if self.unit.track is not None else []
        ways += ["other coordinates"] if self.frame.track is not None else []
        ways += ["single Stokes planes"] if not self._stokes_label.isHidden() else []
        ways.append("another file format")
        return f"Choose {_listed(ways, 'or')}."

    def suggested(self):
        """Those of 1.4 for each conversion alone; of several, the names say all of them."""
        changes, stokes = self._changes(), self.stokes()
        done = [change for change in changes if change[0] != FITS] or changes
        names = "".join(change[3] for change in changes) + "*"
        if stokes not in (TOGETHER, EACH):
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
        said = [f"In {_listed(ways)}"] if ways else []
        if stokes == EACH:
            said.append("one for each Stokes plane")
        elif stokes != TOGETHER:
            said.append(f"Stokes {stokes} alone")
        text = " · ".join(said)
        return text[:1].upper() + text[1:]

    def bytes_made(self, kinds, files):
        planes = 1 if self.stokes() not in (TOGETHER, EACH) else None
        each = [kind.bytes / (len(kind.stokes) if planes else 1) for kind in kinds if not kind.trouble]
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
