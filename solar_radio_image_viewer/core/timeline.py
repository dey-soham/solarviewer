"""
The timeline under a pane's image: the images of its folder in time, or the
times of the cube it shows.

``PaneTimeline`` knows a pane and what the series engine says of its images
(processing/series.py), and has the strip (ui/timeline.py) show it. What the
user does there goes to the page's player (core/playback.py), which asks here
in turn for the order of the images and when they were taken.
"""

import logging
import threading

import numpy as np
from PyQt5 import sip
from PyQt5.QtCore import QObject, QSettings, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QImage
from PyQt5.QtWidgets import QActionGroup, QMenu

from ..dialogs.form import readable_number
from ..processing.series import QUANTITIES, RegionSpec, Settings
from ..processing.series_frames import Series, read_frames
from ..ui.busy import is_busy
from ..ui.timeline import EPOCH, Bubble, TimelineStrip, time_text
from .file_navigation import more_beside
from .light_curve import CURVES, LightCurve, Of
from .playback import APART, SPEEDS, pictures

logger = logging.getLogger(__name__)

TIMELINE = "view/timeline"  # the setting of View > Timeline
# What the curve shows, and whether of the selected region: the settings, and
# their first values
CURVE, OF_REGION = ("timeline/curve", "max"), ("timeline/curve_of_region", True)
MEASURE_MS = 600  # the images are measured once nothing has moved for this long
MANY = 200  # images: with so many, it says how far it is

# (where a movie goes at its end, as playback.GOES; in the menu; its tip)
AT_THE_END = (
    ("loop", "Loop", "After the last image the first comes again"),
    ("back", "Back and forth", "After the last image it plays back to the first, and on again"),
    ("once", "Once", "It stops at the last image"),
)


VIDEO_TIP = "Make a video file of the images of this folder"
IN_FOLDER = "Videos are made of the images of a folder, not of the times of a cube"


def timeline_shown():
    """Whether View > Timeline is on."""
    return QSettings("SolarViewer", "SolarViewer").value(TIMELINE, True, type=bool)


class Line:
    """The images along the track, in the order of ``times`` (a datetime or
    None for each). ``steps`` says which they are, as a player has it, and
    ``gaps`` has the places after which images are missing."""

    def __init__(self, steps, times, gaps=()):
        self.steps, self.gaps = steps, gaps
        self.places = {step: place for place, step in enumerate(steps)}
        self.times = None  # in seconds
        if any(time is not None for time in times):
            seconds = np.array([np.nan if time is None else (time - EPOCH).total_seconds() for time in times])
            # An image without a time is put with the one before it
            known = np.flatnonzero(~np.isnan(seconds))
            before = np.searchsorted(known, np.arange(len(seconds)), side="right") - 1
            self.times = seconds[known[np.maximum(before, 0)]]

    @classmethod
    def of_series(cls, series, frequency):
        """The images of ``series`` at ``frequency`` (None: those without one)."""
        frames = series.frames
        indices = series.times(frequency)
        if frequency is None and series.frequencies:
            indices = [index for index in indices if series.frequency_of(index) is None]
        # (what is no image has no place among them)
        indices = [index for index in indices if not frames[index].error]
        times = [frames[index].time for index in indices]
        gaps = ()
        if any(time is not None for time in times):
            places = {index: place for place, index in enumerate(indices)}
            gaps = [places[after] - 1 for _before, after in series.gaps(frequency)]
        return cls([frames[index].path for index in indices], times, gaps)

    def time_of(self, step):
        """When an image was taken, in seconds, or None."""
        place = self.places.get(step)
        return None if place is None or self.times is None else float(self.times[place])

    def nearest(self, when):
        """The image nearest in time to ``when`` (seconds), None without times."""
        if when is None or self.times is None:
            return None
        after = int(np.searchsorted(self.times, when))
        near = [place for place in (after - 1, after) if 0 <= place < len(self.times)]
        return self.steps[min(near, key=lambda place: abs(self.times[place] - when))]


class PaneTimeline(QObject):
    """The timeline of ``pane``: its ``strip``, and the ``steps`` along it,
    the images at the frequency of the one on screen by the time they were
    taken (as the file list has them, until their headers are read). While
    the pane shows a cube of times, they are the numbers of its planes."""

    _read = pyqtSignal(object, object)  # (a file list, the Series of it), from a thread

    def __init__(self, pane):
        super().__init__(pane)
        self._pane = pane
        self._files = []  # the pane's file list, as last seen
        self._series = None  # of those files, or those before them, None until read
        self._lines = {}  # frequency -> Line
        self._line = None  # the one on the track
        self._frequency = None  # and what it is of
        self._cube = None  # the cube of times the pane shows: (its file, of how many planes)
        self._beside = None  # what is being found out for make_room
        self._player = None
        self._hovered, self._seen = -1, False  # the place under the mouse, and whether its picture is shown
        self._read.connect(self._take_series, Qt.QueuedConnection)
        settings = QSettings("SolarViewer", "SolarViewer")
        name = settings.value(*CURVE)
        self._quantity = name if name in CURVES else CURVE[1]
        self._by_region = settings.value(*OF_REGION, type=bool)
        self._of = None  # what the curve is of
        self._curve = LightCurve(self)
        self._curve.grown.connect(self._show_curve)
        self._measure_soon = QTimer(self, singleShot=True, interval=MEASURE_MS)
        self._measure_soon.timeout.connect(self._measure)

        self.strip = strip = TimelineStrip(SPEEDS)
        strip.setProperty(APART, True)
        strip.play_asked.connect(lambda: self._player.toggle())
        strip.fps_chosen.connect(lambda fps: self._player.set_fps(fps))
        strip.frequency_chosen.connect(self._go_to_frequency)
        strip.appeared.connect(self._measure_soon.start)
        strip.vanished.connect(self._curve.rest)
        track = strip.track
        track.went_to.connect(lambda place: self._player.go_to(pane, self.steps[place]))
        track.dragged.connect(lambda place: self._player.scrub(pane, self.steps[place]))
        track.let_go.connect(lambda place: self._player.let_go(self.steps[place]))
        track.wheeled.connect(lambda way: self._player.step_along(pane, way))
        track.part_marked.connect(self._mark_part)
        track.hovered.connect(self._look_at)
        pictures.made.connect(self._picture_made)
        strip.more_button.setMenu(self._build_menu())

    # ---------------------------------------------- what a player asks for
    @property
    def steps(self):
        """The images there are to play, as the pane's file list has them, or
        the numbers of the planes, in their order."""
        return self._files if self._line is None else self._line.steps

    @property
    def along_planes(self):
        """Whether they are the planes of the cube the pane shows."""
        return self._cube is not None

    def place(self, step):
        """Where an image is among them, or -1."""
        return self._pane.place_in_list(step) if self._line is None else self._line.places.get(step, -1)

    def place_on_screen(self):
        """Where the image on screen is among them, or -1."""
        step = self._on_screen()
        return -1 if step is None else self.place(step)

    def time_of(self, step):
        """When an image was taken, in seconds, or None."""
        return None if self._line is None else self._line.time_of(step)

    def nearest(self, when):
        """The image nearest in time to ``when`` (seconds), None without times."""
        return None if self._line is None else self._line.nearest(when)

    # ---------------------------------------------------- the images there are
    def join(self, player):
        """The pane is in a page now, whose player plays its images."""
        self._player = player
        player.changed.connect(self._show_player)
        player.moved.connect(self._images_move)
        self._show_player()

    def close(self):
        """The pane is closed."""
        self._files = []
        self._measure_soon.stop()
        self._curve.forget()

    def look_beside(self, path):
        """The pane is to open ``path``: whether there are more images beside
        it is found out meanwhile, on a thread."""
        self._beside = beside = []

        def look():
            try:
                beside.append(more_beside(path))
            except OSError:
                pass  # (listing the folder will tell)

        threading.Thread(target=look, name="look-beside", daemon=True).start()

    def make_room(self):
        """The image to open is read, and drawn next: in the room the strip
        will leave it once its folder is listed, so that it is drawn once."""
        if self._beside and self._player is not None:
            self._pane.page.refresh_timelines()

    def show_place(self):
        """The file list, or the image on screen, may be another."""
        pane = self._pane
        if pane._file_list is not self._files:
            self._take_files()
        step = self._on_screen()
        if self._line is not None and step is not None and step not in self._line.places:
            self._arrange()  # (it is at another frequency)
        self.strip.set_current(self.place_on_screen())

    def take_planes(self):
        """The pane has read another image, or plane, and draws it next."""
        planes = self._pane.planes()
        cube = (self._pane.source_path(), len(planes)) if planes.in_time else None
        if cube != self._cube:
            self._cube = cube
            if self._player is not None and self._player.part is not None and isinstance(self._player.part[0], int):
                self._player.set_part(None)  # (it was of the times of another cube)
            self._arrange()
        elif cube is not None:
            self.show_place()  # (each channel has a line of its own)

    def _on_screen(self):
        """The image on screen, as the file list has it, or the number of the
        plane; or None."""
        pane = self._pane
        if self.along_planes:
            return pane.plane if pane.passing is None else pane.passing.step
        place = pane.place_on_screen()
        return self._files[place] if 0 <= place < len(self._files) else None

    def _take_files(self):
        """There are other files: what their headers say is read on a thread.
        Till then they are in the order of the list, unless they are the same
        ones with some more."""
        pane, self._beside = self._pane, None
        before, self._files = self._files, pane._file_list
        if self._series is None or not self._files or not set(before) <= set(self._files):
            self._series, self._lines = None, {}
            self._arrange()
        if len(self._files) > 1 and not pane._is_remote_mode:
            files = self._files
            threading.Thread(target=self._read_headers, args=(files,), name="read-series", daemon=True).start()
        elif len(self._files) <= 1:
            self._series = None

    def _read_headers(self, files):
        """On a thread: the Series of ``files``."""
        try:
            series = Series(read_frames(files, cancelled=lambda: self._files is not files))
        except Exception:
            logger.exception("The headers of the images could not be read")
            return
        if not sip.isdeleted(self):
            self._read.emit(files, series)

    def _take_series(self, files, series):
        if files is not self._files:
            return  # (others are being read by now)
        self._series, self._lines = series, {}
        self._pane.know_beside(files, series)
        self._arrange()

    def _arrange(self):
        """Have the images at the frequency of the one on screen on the
        track, or the times of the cube."""
        series, step = self._series, self._on_screen()
        self._frequency, frequencies = None, ()
        if self.along_planes:
            self._line = Line(*self._pane.planes().times_beside(step))
        elif series is None:
            self._line = None
        else:
            index = None if step is None else series.index_of(step)
            self._frequency, frequencies = None if index is None else series.frequency_of(index), series.frequencies
            self._line = self._line_at(self._frequency)
        self._show_track()
        self.strip.set_frequencies(
            _frequency_names(frequencies), -1 if self._frequency is None else frequencies.index(self._frequency)
        )

    def _line_at(self, frequency):
        if frequency not in self._lines:
            self._lines[frequency] = Line.of_series(self._series, frequency)
        return self._lines[frequency]

    def _show_track(self):
        """The track is of other images."""
        line = self._line
        self.strip.set_series(len(self.steps), line and line.times, line.gaps if line else ())
        self.strip.set_current(self.place_on_screen())
        if self._player is not None:
            self._player.steps_changed(self._pane)
            self._pane.page.refresh_timelines()
        self._show_player()
        self.renew_curve()

    @property
    def wanted(self):
        """Whether there are images to go through."""
        return self.along_planes or (self._beside[0] if self._beside else len(self._files) > 1)

    # ------------------------------------------------------ the light curve
    def renew_curve(self):
        """The curve may be of something else now: of other images, or of
        these shown another way (another Stokes), or of another region."""
        what = self._what_it_is_of()
        if what != self._of or self.strip.track.values is None:
            self._of = what
            self._curve.rest()
            self._show_curve()
            self._measure_soon.start()
        else:
            self._show_caption()

    def _what_it_is_of(self):
        pane = self._pane
        if self._line is None or pane.current_image_data is None:
            return None
        reading = pane.reading()
        region = pane.selected_region if self._by_region else None
        return Of(
            Settings(
                reading.stokes, reading.threshold, reading.rms_box, reading.sun_radius, reading.target_size,
                # (of a cube each in its turn)
                plane=self.steps[0] if self.along_planes else reading.plane, of_planes=reading.of_planes,
            ),
            region and RegionSpec(region.shape, tuple(region.corners), region.angle),
            self._frequency,
            pane.source_path() if self.along_planes else "",
        )

    def files_written_anew(self):
        """The files may hold others than they did: what was made of them is
        made again."""
        pictures.clear()
        self._curve.forget()
        self._of = None
        self.renew_curve()

    def _images_move(self, _pane):
        """While images go by, the processes make pictures of them."""
        self._curve.rest()
        self._measure_soon.start()

    def _measure(self):
        if self._of is None or not self.strip.isVisible():
            return
        if is_busy() or self._player.playing or self._pane.passing is not None:
            self._measure_soon.start()
        else:
            self._curve.measure(self._of, self.steps)

    def _show_curve(self, grown=None):
        """The curve, as far as it is known."""
        track = self.strip.track
        if self._of is None:
            track.set_values(None)
            track.set_caption("")
            return
        curve = self._curve.of(self._of, self.steps)
        if grown is not None and grown is not curve:
            return  # (it was asked for before this one)
        track.set_values(curve.values[self._quantity])
        self._show_caption()
        if self._hovered >= 0:
            self._show_bubble()

    def _show_caption(self):
        """What the curve is of, in words."""
        if self._of is None:
            return
        curve, pane = self._curve.of(self._of, self.steps), self._pane
        region, regions = pane.selected_region, pane.regions
        said = [QUANTITIES[self._quantity].label, "whole image"]
        if self._of.region is not None:
            said[1] = f"region {regions.index(region) + 1}" if len(regions) > 1 and region in regions else "region"
        if pane.compared is not None:
            said.append(f"not the {pane.difference_name()}")
        if not curve.done.all():
            if len(self.steps) >= MANY:
                said.append(f"{curve.done.mean():.0%}")
        elif not np.isfinite(curve.values[self._quantity]).any():
            said.append("cannot be told from these images")
        self.strip.track.set_caption(" · ".join(said))

    def _choose_curve(self, name):
        self._quantity = name
        QSettings("SolarViewer", "SolarViewer").setValue(CURVE[0], name)
        self._show_curve()

    def _choose_region(self, on):
        self._by_region = on
        QSettings("SolarViewer", "SolarViewer").setValue(OF_REGION[0], on)
        self.renew_curve()

    # ------------------------------------------------------ under the mouse
    def _look_at(self, place):
        """The mouse is over an image of the track (-1: over none): a bubble
        says which it is, and shows it once there is a picture of it. That is
        the one a click then puts on screen."""
        self._hovered = place
        if place < 0:
            self.strip.hide_bubble()
            self._player.expect(self._pane, [])
        else:
            self._show_bubble()

    def _show_bubble(self):
        place, track = self._hovered, self.strip.track
        picture = self._player.expect(self._pane, [self.steps[place]])[0]
        self._seen = picture is not None
        lines = [self.strip.number_text(place)]
        if track.values is not None and np.isfinite(track.values[place]):
            unit = self._curve.of(self._of, self.steps).unit_of(self._quantity)
            lines.insert(0, f"{readable_number(track.values[place])} {unit}".strip())
        if track.times is not None:
            lines.insert(0, time_text(track.times[place], track.decimals))
        side = round(Bubble.PICTURE * track.devicePixelRatioF())
        self.strip.show_bubble(place, lines, picture and _small(picture, side))

    def _picture_made(self, _job):
        if self._hovered >= 0 and not self._seen:
            self._show_bubble()

    # --------------------------------------------------- what the user does
    def _show_player(self):
        """The buttons as the player is."""
        player, strip = self._player, self.strip
        if player is None:
            return
        strip.set_playing(player.playing and self._pane in player.panes())
        strip.set_playable(player.why_not(self._pane))
        strip.set_fps(player.fps)
        for goes, action in self._goes.items():
            action.setChecked(goes == player.goes)
        part = None
        if player.part is not None and all(self.place(step) >= 0 for step in player.part):
            part = tuple(sorted(self.place(step) for step in player.part))
        strip.track.set_part(part)
        self._play_all.setEnabled(part is not None)
        self._to_video.setEnabled(not self.along_planes)
        self._to_video.setToolTip(IN_FOLDER if self.along_planes else VIDEO_TIP)

    def _mark_part(self, part):
        """Only the images from one place to another are played, or all."""
        self._player.set_part(part and tuple(self.steps[place] for place in part))
        if part is None:
            say = "All the images are played"
        else:
            say = f"Images {part[0] + 1:,} to {part[1] + 1:,} are played (double-click the timeline for all)"
        self._pane.show_status_message(say)

    def at_frequency(self, which):
        """The image at the time of the one on screen, or the nearest to it
        there is, at one of the frequencies (counted from the lowest)."""
        line, place = self._line_at(self._series.frequencies[which]), self.place_on_screen()
        if not line.steps or place < 0:
            return None
        return line.nearest(self.time_of(self.steps[place])) or line.steps[min(place, len(line.steps) - 1)]

    def at_next_frequency(self, way):
        """The same at the next frequency up (``way`` 1) or down (-1), None
        where there is none."""
        if self._line is None or self._frequency is None:
            return None
        which = self._series.frequencies.index(self._frequency) + way
        return self.at_frequency(which) if 0 <= which < len(self._series.frequencies) else None

    def step_frequency(self, way):
        """Go to that image."""
        step = self.at_next_frequency(way)
        if step is not None:
            self._player.go_to(self._pane, step)
        elif self._line is None or self._frequency is None:
            self._pane.show_status_message("The other images of its folder are at no other frequency known")
        elif len(self._series.frequencies) == 1:
            self._pane.show_status_message(f"The images of its folder are all at {_mhz(self._frequency)}")
        else:
            self._pane.show_status_message(
                f"{_mhz(self._frequency)} is the {'highest' if way > 0 else 'lowest'} frequency in its folder"
            )

    def _go_to_frequency(self, which):
        step = self.at_frequency(which)
        if step is not None:
            self._player.go_to(self._pane, step)

    def _build_menu(self):
        menu = QMenu(self.strip)
        menu.setToolTipsVisible(True)
        curves = QActionGroup(menu)
        for name, tip in CURVES.items():
            action = curves.addAction(QUANTITIES[name].label)
            action.setCheckable(True)
            action.setChecked(name == self._quantity)
            action.setToolTip(tip)
            action.triggered.connect(lambda _on, name=name: self._choose_curve(name))
            menu.addAction(action)
        of_region = self._command(
            menu, "Of the selected region", None,
            "The curve is of the region selected on the image, and of the whole image while there is none",
        )
        of_region.setCheckable(True)
        of_region.setChecked(self._by_region)
        of_region.toggled.connect(self._choose_region)
        menu.addSeparator()
        going = QActionGroup(menu)
        self._goes = {}
        for goes, name, tip in AT_THE_END:
            action = self._goes[goes] = going.addAction(name)
            action.setCheckable(True)
            action.setToolTip(tip)
            action.triggered.connect(lambda _on, goes=goes: self._player.set_goes(goes))
            menu.addAction(action)
        self._play_all = self._command(
            menu, "Play all images", lambda: self._mark_part(None),
            "Take the marking off the timeline. Shift+drag there marks the part to play",
        )
        menu.addSeparator()
        self._to_video = self._command(
            menu, "Create video from these images…", lambda: self._pane.window().show_create_video_dialog(), VIDEO_TIP
        )
        menu.addSeparator()
        self._command(
            menu, "Hide timeline", lambda: self._pane.window().switches[TIMELINE].setChecked(False),
            "View > Timeline shows it again",
        )
        return menu

    @staticmethod
    def _command(menu, text, does, tip):
        action = menu.addAction(text)
        if does is not None:
            action.triggered.connect(lambda _on: does())
        action.setToolTip(tip)
        return action


def _small(picture, side):
    """A QImage of a :class:`Picture`, no wider and no higher than ``side``."""
    if picture.pixels is None:
        return None
    pixels = np.ascontiguousarray(picture.pixels)
    height, width = pixels.shape[:2]
    image = QImage(pixels.data, width, height, 4 * width, QImage.Format_RGBA8888)
    return image.scaled(side, side, Qt.KeepAspectRatio, Qt.SmoothTransformation)


def _mhz(frequency, digits=2):
    return f"{frequency / 1e6:.{digits}f} MHz"


def _frequency_names(frequencies):
    """The frequencies (Hz) in MHz, with as many digits as tell them apart
    (two at least, as the title has it)."""
    for digits in range(2, 7):
        names = [_mhz(frequency, digits) for frequency in frequencies]
        if len(set(names)) == len(names):
            break
    return names
