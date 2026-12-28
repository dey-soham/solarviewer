"""
Running a batch of files without freezing the window.

A dialog hands :class:`BatchRunner` a worker function (defined at module
level, so it can be sent to another process) and one task per file. The
tasks run in worker processes: the window stays responsive, and Abort stops
them at once, even in the middle of a file. Results come back through Qt
signals, one per task, as the tasks finish.

`BatchWindow` is the batch tools' window, laid out as the downloaders are:
the form at the left, at the right a live summary of what a run would
make that turns into the run's progress and log, and the buttons below.
The tools that make an image of each image of a folder share the rest too:
the folders and names, the Stokes planes to write, and that no run writes
over what is there without asking (see ``outputs_to_make``). Their workers
write with processing/outputs.py.
"""

import errno
import glob
import multiprocessing
import os
import re
import threading
import time
import traceback
from concurrent.futures import Future, wait
from datetime import datetime
from multiprocessing.reduction import ForkingPickler

from PyQt5.QtCore import QCoreApplication, QEvent, QThread, QTimer, QUrl, Qt, pyqtSignal
from PyQt5.QtGui import QDesktopServices
from PyQt5.QtWidgets import (
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ..processing.fits_io import image_stem, is_casa_image, is_fits
from ..processing.outputs import discard_part, output_name, with_plane
from ..processing.stokes import STANDARD_STOKES, get_available_stokes
from ..processing.workers import job_starts, jobs_started, process_pool, reason
from ..utils.saved_settings import saved
from .activity import Spinner
from .background import Cancelled, run_in_background, run_in_thread, wait_for
from .controls import Switch
from .errors import show_error
from .styles import SPACE_L, SPACE_M, SPACE_S, SPACE_XL, SPACE_XS, theme_manager, themed
from .widgets import PathEdit, ScrollPage, as_typed, foot_buttons


def _run_task(job):
    """One task in a worker process: (its index, whether it worked, what the
    worker returned or why it failed), as results arrive in finishing order."""
    worker, index, task = job
    job_starts(index)
    try:
        value = worker(task)
        # Here, where the index is known: the pool would fail to send it back
        ForkingPickler.dumps(value)
        return index, True, value
    except Exception as e:
        # (the image comes first in the tasks of the tools)
        image = task[0] if isinstance(task, (tuple, list)) and isinstance(task[0], str) else None
        return index, False, reason(e, image)


def _scan_folder(future, folder, pattern):
    """The images matching ``pattern`` in ``folder``, into ``future``; None
    if there is no such folder."""
    folder = os.path.expanduser(folder)
    try:
        files = sorted(glob.glob(os.path.join(glob.escape(folder), pattern)))  # (one named "run [2]" is no pattern)
        files = [path for path in files if is_fits(path) or is_casa_image(path)]
        if not files and not os.path.isdir(folder):
            files = None
    except (OSError, ValueError):
        files = []
    future.set_result(files)


def _check_folder(folder):
    """Raise OSError if nothing could be written into ``folder``, which is
    made if it is not there."""
    there = os.path.abspath(folder)
    while not os.path.lexists(there):
        there = os.path.dirname(there)
    if not os.path.isdir(there):
        raise NotADirectoryError(errno.ENOTDIR, "It is not a folder", there)
    if not os.access(there, os.W_OK | os.X_OK):
        raise PermissionError(errno.EACCES, "You may not write there", there)


def _existing_outputs(tasks):
    """The outputs of the (image, output, ...) ``tasks`` that are there
    already. Raises if one is an image that is read (by another way to its
    folder), or none could be written."""
    for folder in {os.path.dirname(output) for _, output, *_ in tasks}:
        _check_folder(folder)
    there = {output for _, output, *_ in tasks if os.path.lexists(output)}
    if there:
        images = {os.path.realpath(image) for image, *_ in tasks}
        for output in there:
            if os.path.realpath(output) in images:
                raise ValueError(
                    f"{os.path.basename(output)} is one of the images, and would be replaced. "
                    "Choose another folder, or other names."
                )
    return there


def stokes_planes(paths):
    """{path: the Stokes planes of the image there} (for the worker process:
    it opens each)."""
    return {path: get_available_stokes(path) for path in paths}


def _discard_output(task):
    """What a stopped (image, output, ...) ``task`` leaves is removed."""
    discard_part(task[1])


# The setting: how many processes work on files at once (0: as many as fit)
PROCESSES = "work/processes"
# What a worker takes, about: Python with astropy, sunpy and casatools, and an
# image of a few million pixels
WORKER_MEMORY = 0.6e9


def _workers_that_fit(cores):
    """How many workers to run at once: one less than the computer has cores,
    if they fit into its free memory."""
    import psutil

    return max(1, min(cores - 1, int(psutil.virtual_memory().available / WORKER_MEMORY)))


def processes_at_once():
    """How many images to work on at once: as many as the user set in the preferences,
    or, by itself, as fit into this computer."""
    cores = multiprocessing.cpu_count()
    return max(0, min(saved(PROCESSES, 0), cores)) or _workers_that_fit(cores)


# What is said of a task whose process ended
PROCESS_ENDED = (
    "The process working on it stopped unexpectedly (CASA crashed, or it ran out of memory)"
)


class BatchRunner(QThread):
    """Runs ``worker(task)`` for every task, in up to ``processes`` worker
    processes.

    ``result(index, value)`` is emitted as each task finishes, in any order
    (a slow file does not hide those done after it), with what the worker
    returned; ``error(index, message)`` instead if the worker raised, or its
    process ended in the middle of it.
    QThread's ``finished`` follows the last one, and ``aborted`` then says
    whether abort() stopped the batch early. ``cleanup(task)``, if given, is
    called for each task that was not done by then.
    """

    result = pyqtSignal(int, object)
    error = pyqtSignal(int, str)

    def __init__(self, worker, tasks, processes=1, preload=(), parent=None, cleanup=None):
        super().__init__(parent)
        self.worker = worker
        self.tasks = list(tasks)
        self.processes = max(1, min(int(processes), len(self.tasks) or 1))
        self.preload = preload
        self.cleanup = cleanup
        self.aborted = False
        # Quitting the app stops the batch (a running QThread must not be destroyed)
        QCoreApplication.instance().aboutToQuit.connect(self.stop)

    def abort(self):
        """Stop the batch: tasks still running are killed, and no further
        results are emitted."""
        self.aborted = True

    def stop(self):
        """Abort and wait until the workers are gone."""
        self.abort()
        self.wait()

    def run(self):
        if not self.tasks:
            return
        import psutil

        started = jobs_started(len(self.tasks))  # (which process works on each)
        pool = process_pool(self.processes, self.preload, started)
        broken = False
        waiting = set(range(len(self.tasks)))
        undone = set()  # (whose process ended)
        suspects = set()
        try:
            jobs = [(self.worker, i, task) for i, task in enumerate(self.tasks)]
            results = pool.imap_unordered(_run_task, jobs)
            while waiting and not self.aborted:
                try:
                    index, worked, value = results.next(timeout=0.1)
                except multiprocessing.TimeoutError:
                    # Still working, or its process ended: CASA crashed, or the
                    # system stopped it for its memory. The pool starts another
                    # and says nothing of the task, which would never be done.
                    # (Twice: the last result may be on its way)
                    ended = {i for i in waiting if started[i] and not psutil.pid_exists(started[i])}
                    for index in sorted(ended & suspects):
                        waiting.discard(index)
                        undone.add(index)
                        self.error.emit(index, PROCESS_ENDED)
                    suspects = ended
                    continue
                except Exception as e:
                    # A task that could not be sent has no index to tell it by,
                    # so the rest of the batch stops, each task reported once
                    broken = True
                    for index in sorted(waiting):
                        self.error.emit(index, f"{type(e).__name__}: {e}")
                    break
                waiting.discard(index)
                if worked:
                    self.result.emit(index, value)
                else:
                    self.error.emit(index, value)
        finally:
            if self.aborted or broken or undone:  # (it waits for a task undone)
                pool.terminate()
            else:
                pool.close()
            pool.join()
            if self.cleanup is not None:
                for index in waiting | undone:
                    self.cleanup(self.tasks[index])


# The Stokes planes a tool writes of each image (see BatchWindow.stokes_row)
STOKES_CHOICES = ("All", *STANDARD_STOKES, "Split")
STOKES_TIPS = {
    "All": "All the planes an image has, in one file",
    "Split": "Every plane an image has, each in a file of its own: name_I.fits, name_Q.fits…",
}

CLOSE_TIP = "Close this window (Esc)"
SCAN_DELAY_MS = 300  # after the last keystroke in a folder or pattern
SCAN_WAIT_S = 0.1  # a folder listed within this shows nothing of the scan
SCAN_POLL_MS = 50
FILES_LISTED = 8  # names shown in the summary


def _escape(text):
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _breakable(html):
    """``html`` with a line allowed to break after each _ . - of its text
    (not inside its tags, nor at the point of a number): a long file name
    wraps instead of running out of the column, cut."""
    return re.sub(
        r"(<[^>]*>)|([_-]|\.(?!\d))", lambda m: m.group(1) or m.group(2) + "\u200b", html
    )


def _short_home(path):
    home = os.path.expanduser("~")
    if path == home or path.startswith(home + os.sep):
        return "~" + path[len(home):]
    return path


def _short_folder(folder):
    """The path of a folder for the summary, with "…" for the middle of a long
    one: "~/…/2023/images"."""
    folder = _short_home(folder)
    parts = folder.split(os.sep)
    lead = 1 if parts[0] else 2  # ("~", "/data")
    if len(folder) <= 40 or len(parts) < lead + 4:
        return folder
    return os.sep.join([*parts[:lead], "…", *parts[-2:]])


def _base(path):
    return os.path.basename(path.rstrip("/\\"))


def how_many(images):
    """"1 image", "59 images"."""
    n = len(images)
    return f"{n} image" if n == 1 else f"{n:,} images"


def beside(image, pattern="*.fits"):
    """The folder and the pattern of the images like ``image``, the one open
    in the main window: its folder, and the ending of its name. Without one,
    no folder and ``pattern``."""
    if not image:
        return "", pattern
    name = _base(image)
    ending = name[len(image_stem(name)):] or os.path.splitext(name)[1]
    return os.path.dirname(image), f"*{ending}"


class BatchWindow(QDialog):
    """A batch tool's window. A subclass fills ``form_layout`` (the
    ``block``, ``path_row``, ``choice``, ``input_block``, ``output_block``,
    ``stokes_row`` and ``parallel_block`` helpers make the usual pieces), then
    calls ``finish_form``; it implements ``summary()`` and ``run()``, which
    hands ``start_batch`` a worker and its tasks, and
    ``batch_result(task, value)``, returning whether that task worked.

    A tool that makes an image of each image of a folder has tasks that begin
    (image, output): ``images_summary``, ``outputs_to_make`` and
    ``start_images`` are for it. Its worker returns what else there is to say
    of the output than that it was made ("copied"), and raises if it was not.

    While a batch runs, the form is disabled and Cancel reads Stop; closing
    the window stops the batch too, and closes the window once the
    workers are gone.
    """

    VERB = "Run"  # the main button
    RUNNING = "Working"  # the progress page's heading
    DONE = "Done:"  # the last line of the log: Done: 3 of 4
    NOUN = ("file", "files")  # what one task makes
    SUMMARY_ROWS = ()  # the summary's names, in order
    WIDEST_LABEL = "Reference"  # of the form's rows, whose controls stand in line
    STARTS = "The images are left as they are: the results are new files"  # the main button's tooltip

    def __init__(self, parent, title):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowFlags(Qt.Window | Qt.WindowMinMaxButtonsHint | Qt.WindowCloseButtonHint)
        self.setMinimumSize(720, 520)
        from .geometry import fit_to_screen

        fit_to_screen(self, 820, 600)
        self._batch = None
        self._close_after_batch = False
        self._started = None
        self._done = self._failed = self._total = 0
        self._log_lines = []
        self._problem = None
        self.start_note = ""  # why it does not start with the image on screen
        self._ran = False  # the side shows a finished run until the form changes
        self.output_folder = ""
        self.made_images = []  # by the last run, in the order of its images
        self.out_dir_edit = self.output_pattern_edit = None  # (until output_block)
        self._suggested = "", ""  # for these two, last
        self.stokes_buttons = None  # (until stokes_row)
        self._planes_of = None  # the image whose Stokes planes _planes are
        self._planes = STANDARD_STOKES
        self.left_out = 0  # of the matching files: made by an earlier run
        self._makes_images = False  # (start_images does)
        self._scan_key = None  # (folder, pattern) that _scan_files is, or will be, of
        self._scan_files = []  # None if there is no such folder
        self._scan_future = None  # the listing under way
        self._scan_asked = False  # this summary is waiting for it

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(self._build_form(), 5)
        body.addWidget(self._build_side(), 3)
        outer.addLayout(body, 1)
        outer.addWidget(self._build_footer(), 0)

        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)
        self._scan_timer = QTimer(self)
        self._scan_timer.setSingleShot(True)
        self._scan_timer.setInterval(SCAN_DELAY_MS)
        self._scan_timer.timeout.connect(self.update_summary)
        self._scan_poll = QTimer(self)
        self._scan_poll.setInterval(SCAN_POLL_MS)
        self._scan_poll.timeout.connect(self._check_scan)

        self._quiet = theme_manager.palette["text_3"]  # of the lesser words in a text, as "59 images"
        themed(self, self._colour_quiet_words)

    def _colour_quiet_words(self, palette):
        for label in (self.count_label, self.progress_count, self.files_list):
            label.setText(label.text().replace(self._quiet, palette["text_3"]))
        self._quiet = palette["text_3"]

    # ------------------------------------------------------------ the form
    def _build_form(self):
        self.form = QWidget()
        self.form_layout = QVBoxLayout(self.form)
        self.form_layout.setContentsMargins(SPACE_L, SPACE_L, SPACE_L, SPACE_L)
        self.form_layout.setSpacing(SPACE_XL)
        return ScrollPage(self.form)

    def finish_form(self):
        """Close the form (a subclass calls this once it is filled) and
        show the summary."""
        from .styles import set_hand_cursor

        self.form_layout.addStretch()
        set_hand_cursor(self)
        # Tab goes through the form, then to the buttons below, made before it
        fields = [w for w in self.form.findChildren(QWidget) if w.focusPolicy() & Qt.TabFocus]
        order = [fields[-1], self.folder_button, self.open_button, self.cancel_button, self.ok_button]
        for before, after in zip(order, order[1:]):
            self.setTabOrder(before, after)
        self.update_summary()
        # Never narrower than the form and the summary's least width, so the
        # form needs no scroll bar under it; only a screen too small for
        # that gets one
        from .geometry import available_size

        scroll = self.form.parentWidget().parentWidget()
        need = self.form.minimumSizeHint().width() + scroll.verticalScrollBar().sizeHint().width()
        need += self.side_pages.parentWidget().minimumWidth()
        need = min(need, int(available_size(self).width() * 0.9))
        if need > self.minimumWidth():
            self.setMinimumWidth(need)
            self.resize(max(self.width(), need), self.height())

    def showEvent(self, event):
        super().showEvent(event)
        if not event.spontaneous():
            self.show_whole_form()
            # Ready to type in what is missing, or to start
            first = next((e for e in self.form.findChildren(QLineEdit) if e.isVisibleTo(self)), None)
            (first if first is not None and not first.text() else self.ok_button).setFocus()

    def show_whole_form(self):
        """Make the window as tall as its form, if the screen has the room:
        what a choice brings in would be out of sight at its foot."""
        from .geometry import available_size

        if not self.isVisible() or self.isMaximized() or self.isFullScreen():
            return
        view = self.form.parentWidget()
        missing = self.form_layout.totalHeightForWidth(view.width()) - view.height()
        if missing > 0:
            most = int(available_size(self).height() * 0.9)
            self.resize(self.width(), max(self.height(), min(self.height() + missing, most)))

    def block(self, title, aside=None):
        """A titled block of the form; returns (layout, aside label or None)."""
        from .widgets import kicker, kicker_row

        layout = QVBoxLayout()
        layout.setSpacing(SPACE_S)
        label = None
        if aside is not None:
            head, label = kicker_row(title, aside)
            layout.addWidget(head)
        else:
            layout.addWidget(kicker(title))
        self.form_layout.addLayout(layout)
        return layout, label

    def row_label(self, text):
        """A row's name at its left, as the downloaders' Cadence and Source."""
        label = QLabel(text)
        label.setObjectName("Label")
        label.setMinimumWidth(label.fontMetrics().horizontalAdvance(self.WIDEST_LABEL) + 8)
        return label

    def path_row(self, edit, browse, name=None, tip="", browse_tip=""):
        """``edit``, with the tooltip ``tip``, and a Browse button calling
        ``browse``, after ``name``."""
        row = QHBoxLayout()
        row.setSpacing(8)
        if name:
            row.addWidget(self.row_label(name))
        edit.setToolTip(tip)
        edit.textChanged.connect(self.schedule_summary)
        row.addWidget(edit, 1)
        browse_button = QPushButton("Browse…")
        browse_button.setToolTip(browse_tip)
        browse_button.setAutoDefault(False)
        browse_button.clicked.connect(browse)
        row.addWidget(browse_button)
        return row

    def choice(self, labels, tooltips=(), then=None):
        """One of ``labels``, as segmented buttons on a track; the first is
        chosen. Returns (group, buttons); ``chosen(buttons)`` reads it."""
        from .widgets import segmented

        buttons = []
        for i, text in enumerate(labels):
            button = QPushButton(text)
            button.setCheckable(True)
            button.setAutoDefault(False)
            if i < len(tooltips) and tooltips[i]:
                button.setToolTip(tooltips[i])
            buttons.append(button)
        buttons[0].setChecked(True)

        def pick(chosen):
            for button in buttons:
                button.setChecked(button is chosen)
            if then is not None:
                then()
            self.update_summary()

        for button in buttons:
            button.clicked.connect(lambda _=False, b=button: pick(b))
        return segmented(buttons), buttons

    @staticmethod
    def chosen(buttons):
        return next((i for i, b in enumerate(buttons) if b.isChecked()), 0)

    @staticmethod
    def set_chosen(buttons, index):
        for i, button in enumerate(buttons):
            button.setChecked(i == index)

    def choice_row(self, name, labels, tooltips=(), then=None, aside=""):
        """A named row of segmented choices, with a note after them.
        Returns (row layout, buttons, note label)."""
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(self.row_label(name))
        group, buttons = self.choice(labels, tooltips, then)
        row.addWidget(group)
        note = QLabel(aside)
        note.setObjectName("Meta")
        row.addWidget(note, 1)
        return row, buttons, note

    def input_block(self, folder="", pattern="*.fits"):
        """A folder and the pattern its files must match; the count of
        matching files at the block's right."""
        layout, self.files_count_label = self.block("Images", "")
        self.input_rows(layout, folder, pattern)

    def input_rows(self, layout, folder, pattern):
        self.dir_edit = PathEdit(folder)
        self.dir_edit.setPlaceholderText("The folder the images are in")
        layout.addLayout(
            self.path_row(
                self.dir_edit,
                self.browse_directory,
                "Folder",
                "Its images are taken, not those of the folders inside it",
                "Choose the folder the images are in",
            )
        )
        self.dir_edit.editingFinished.connect(lambda: self.input_folder_chosen(self.dir_edit.text()))
        self.pattern_edit = QLineEdit(pattern)
        self.pattern_edit.setPlaceholderText("*.fits, sun_*.fits, *.image")
        self.pattern_edit.setToolTip("The images to take: * stands for any part of a name")
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(self.row_label("Matching"))
        self.pattern_edit.textChanged.connect(self.schedule_summary)
        row.addWidget(self.pattern_edit, 1)
        layout.addLayout(row)

    def output_block(self, folder="", pattern=""):
        """The output folder and the output names' pattern."""
        layout, _ = self.block("Save to")
        self.output_rows(layout, folder, pattern)

    def output_rows(self, layout, folder, pattern):
        self.out_dir_edit = PathEdit(folder)
        self.out_dir_edit.setPlaceholderText("A path, or a subfolder's name")
        layout.addLayout(
            self.path_row(
                self.out_dir_edit,
                self.browse_output_directory,
                "Folder",
                "Where the new files go: a path, or the name of a folder inside that of the images.\n"
                "It is made if it is not there",
                "Choose the folder for the new files",
            )
        )
        self.output_pattern_edit = QLineEdit(pattern)
        self.output_pattern_edit.setToolTip(
            "The names of the new files: * stands for each image's name, without its extension"
        )
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(self.row_label("Names"))
        self.output_pattern_edit.textChanged.connect(self.schedule_summary)
        row.addWidget(self.output_pattern_edit, 1)
        hint = QLabel("* is the image's name")
        hint.setObjectName("Meta")
        hint.setWordWrap(True)
        row.addWidget(hint)
        layout.addLayout(row)

    def stokes_row(self):
        """The row that chooses the Stokes planes to write: all of an image
        in one file, one alone, or a file for each."""
        row, self.stokes_buttons, _ = self.choice_row(
            "Stokes", STOKES_CHOICES, [STOKES_TIPS.get(choice, "") for choice in STOKES_CHOICES]
        )
        return row

    def stokes(self):
        """The planes to write: "All", one of STANDARD_STOKES or "Split"."""
        return STOKES_CHOICES[self.chosen(self.stokes_buttons)]

    def _offer_stokes(self, image):
        """Offer the planes that ``image`` has, the first of the images to
        work on (None: there is none yet, so any)."""
        if image != self._planes_of:
            self._planes_of = image
            self._planes = get_available_stokes(image) if image else STANDARD_STOKES
        for stokes, button in zip(STOKES_CHOICES, self.stokes_buttons):
            if stokes in STANDARD_STOKES:
                there = stokes in self._planes
                button.setEnabled(there)
                button.setToolTip(
                    as_typed(f"Stokes {stokes} alone" if there else f"{_base(image)} has no Stokes {stokes} plane")
                )

    def _stokes_text(self):
        """The summary's words for the planes a run writes."""
        stokes = self.stokes()
        if stokes in STANDARD_STOKES:
            return stokes
        planes = ", ".join(self._planes)
        if len(self._planes) == 1:
            return planes
        return f"{planes}, {'a file each' if stokes == 'Split' else 'in one file'}"

    def parallel_block(self, layout=None):
        """A switch for running in worker processes, and how many. Added
        to ``layout``, or as a block of its own."""
        if layout is None:
            layout, _ = self.block("Speed")
        self.parallel_row = QFrame()
        self.parallel_row.setObjectName("Surface")
        row = QHBoxLayout(self.parallel_row)
        row.setContentsMargins(SPACE_M, SPACE_S, SPACE_M, SPACE_S)
        row.setSpacing(SPACE_S)
        self.multiprocessing_check = Switch()
        self.multiprocessing_check.setAccessibleName("Several images at once")
        self.multiprocessing_check.setToolTip("Off: one image after the other, which takes the least memory")
        self.multiprocessing_check.setChecked(True)
        row.addWidget(self.multiprocessing_check, 0, Qt.AlignVCenter)
        text = QVBoxLayout()
        text.setSpacing(1)
        text.addWidget(QLabel("Several images at once"))
        cores = multiprocessing.cpu_count()
        fit = _workers_that_fit(cores)
        desc = QLabel(
            f"In separate processes · this computer has {cores} cores"
            + (f", and free memory for {fit}" if fit < cores - 1 else "")
        )
        desc.setObjectName("Meta")
        desc.setWordWrap(True)  # (on a small screen: no scroll bar under the form)
        text.addWidget(desc)
        row.addLayout(text, 1)
        self.cores_spinbox = QSpinBox()
        self.cores_spinbox.setRange(1, cores)
        self.cores_spinbox.setValue(fit)
        self.cores_spinbox.setSuffix(" at once")
        self.cores_spinbox.setToolTip(
            "How many images to work on at the same time.\nEach takes about half a gigabyte of memory, "
            "a large image more."
        )
        row.addWidget(self.cores_spinbox, 0, Qt.AlignVCenter)
        self.multiprocessing_check.toggled.connect(self.cores_spinbox.setEnabled)
        self.multiprocessing_check.toggled.connect(self.update_summary)
        self.cores_spinbox.valueChanged.connect(self.update_summary)
        layout.addWidget(self.parallel_row)
        return layout

    def processes(self):
        if not self.multiprocessing_check.isChecked():
            return 1
        return self.cores_spinbox.value()

    # -------------------------------------------- the usual browse buttons
    def browse_directory(self):
        folder = QFileDialog.getExistingDirectory(
            self, "Select input folder", self.dir_edit.text() or os.path.expanduser("~")
        )
        if folder:
            self.dir_edit.setText(folder)
            self.input_folder_chosen(folder)
            self.update_summary()

    def input_folder_chosen(self, folder):
        """The input folder was chosen or typed: a subclass suggests an
        output folder here (``suggest_output``)."""

    def browse_output_directory(self):
        start = self.out_dir_edit.text()
        if start and not os.path.isabs(start) and self.dir_edit.text():
            start = os.path.join(self.dir_edit.text(), start)
        folder = QFileDialog.getExistingDirectory(
            self, "Select output folder", start or self.dir_edit.text() or os.path.expanduser("~")
        )
        if folder:
            self.out_dir_edit.setText(folder)

    def matching_files(self):
        """The images the folder and pattern match, without those an earlier
        run made of the others; none yet if a slow folder is still being
        listed (the summary then says so, and shows them when they come)."""
        folder, pattern = self.dir_edit.text().strip(), self.pattern_edit.text().strip()
        self.left_out = 0
        if not folder or not pattern:
            return []
        if (folder, pattern) != self._scan_key:
            self._start_scan((folder, pattern))
        if self._scan_future is not None:
            self._scan_asked = True
            return []
        files = self._scan_files or []
        made = self._made_before(files)
        self.left_out = len(made)
        return [path for path in files if os.path.abspath(path) not in made]

    def _made_before(self, files):
        """Those of ``files`` that an earlier run made of others of them: with
        the names it gives (and any choice of Stokes), in the folder it saves
        to or beside the image, where Phase shift saves that of one image."""
        if self.output_pattern_edit is None or self._output_problem():
            return set()
        there = {os.path.abspath(path) for path in files}
        names = {os.path.basename(path) for path in there}
        made = set()
        for path in there:
            folder, name = os.path.split(os.path.abspath(self.output_for(path)))
            if name == os.path.basename(path):
                continue  # (the image's own name: nothing to tell the two by)
            given = {name, *(with_plane(name, s) for s in STANDARD_STOKES)} & names
            for place in (folder, os.path.dirname(path)):
                made |= {os.path.join(place, name) for name in given} & there
        return made

    def _start_scan(self, key):
        """List a folder on a thread, as a network mount can hang for any
        time. A folder that answers at once is not reported as a scan."""
        self._scan_key = key
        self._scan_files = []
        future = self._scan_future = Future()
        threading.Thread(target=_scan_folder, args=(future, *key), name="batch-scan", daemon=True).start()
        wait([future], timeout=SCAN_WAIT_S)
        if not self._take_scan():
            self._scan_poll.start()

    def _take_scan(self):
        """Take the listing, if it has come; whether it has. (One overtaken
        by a new folder is dropped with its future.)"""
        future = self._scan_future
        if future is not None and not future.done():
            return False
        self._scan_future = None
        self._scan_poll.stop()
        if future is not None:
            self._scan_files = future.result()
        return True

    def _check_scan(self):
        if self._take_scan():
            self.update_summary()

    def suggest_output(self, sub, names):
        """Suggest to save into the folder ``sub`` of the input folder, under
        ``names``. What the user gave in place of an earlier suggestion is
        left alone."""
        source = self.dir_edit.text().strip()
        suggested = os.path.join(source, sub) if source else "", names
        for edit, before, text in zip(
            (self.out_dir_edit, self.output_pattern_edit), self._suggested, suggested
        ):
            if edit.text().strip() in ("", before):
                edit.setText(text)
        self._suggested = suggested

    def output_dir_for(self, path):
        """The output folder for the input ``path``: the folder given, or a
        relative name taken inside the input's folder."""
        folder = os.path.expanduser(self.out_dir_edit.text().strip())
        if not os.path.isabs(folder):
            folder = os.path.join(os.path.dirname(path), folder)
        return folder

    def output_for(self, path):
        """What a run makes of the image ``path``, by the folder and names given."""
        name = output_name(self.output_pattern_edit.text().strip(), path, self.makes_casa_images())
        return os.path.join(self.output_dir_for(path), name)

    def makes_casa_images(self):
        """Whether a run makes CASA images, not FITS files."""
        return False

    def _first_output(self, path):
        """The first file a run makes of the image ``path``."""
        output = self.output_for(path)
        if self.stokes_buttons is not None and self.stokes() == "Split":
            return with_plane(output, self._planes[0])
        return output

    def _output_problem(self):
        """What is missing of the output folder and names, if anything is."""
        if not self.out_dir_edit.text().strip():
            return "Choose a folder to save to"
        if not self.output_pattern_edit.text().strip():
            return "Name the new files: * stands for each image's name"
        return None

    def _names_problem(self, images):
        """Why the names given to the outputs of ``images`` will not do: one
        of an image itself, or one for two."""
        read = {os.path.abspath(path) for path in images}
        made = {}
        for path in images:
            output = os.path.abspath(self._first_output(path))
            if output in read:
                if len(images) == 1:
                    return "The new file would replace the image: choose another name"
                return "The new files would replace the images: choose another folder, or other names"
            if output in made:
                return f"{_base(made[output])} and {_base(path)} would both be saved as {_base(output)}"
            made[output] = path
        return None

    # ------------------------------------------------------ the side column
    def _build_side(self):
        side = QFrame()
        side.setObjectName("SidePanel")
        side.setMinimumWidth(280)
        layout = QVBoxLayout(side)
        layout.setContentsMargins(0, 0, 0, 0)
        self.side_pages = QStackedWidget()
        self.side_pages.addWidget(self._build_summary())
        self.side_pages.addWidget(self._build_progress())
        layout.addWidget(self.side_pages)
        return side

    @staticmethod
    def _label(text="", role=None, rich=False):
        label = QLabel(text)
        if role:
            label.setObjectName(role)
        if rich:
            label.setTextFormat(Qt.RichText)
        return label

    def _build_summary(self):
        from .widgets import kicker, rule

        # (scrolls where very long names leave no room for the rest)
        page = QWidget()
        scroll = ScrollPage(page)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(SPACE_L, SPACE_L, SPACE_L, SPACE_L)
        layout.setSpacing(SPACE_M)
        layout.addWidget(kicker("You'll get"))
        head = QVBoxLayout()
        head.setSpacing(2)
        self.count_label = self._label("", "DialogTitle", rich=True)
        self.count_sub = self._label("", "Hint")
        self.count_sub.setWordWrap(True)
        self.scan_spinner = Spinner(12)
        sub = QHBoxLayout()
        sub.setSpacing(SPACE_S)
        sub.addWidget(self.scan_spinner, 0, Qt.AlignTop)
        sub.addWidget(self.count_sub, 1)
        head.addWidget(self.count_label)
        head.addLayout(sub)
        layout.addLayout(head)
        grid = QGridLayout()
        grid.setHorizontalSpacing(SPACE_M)
        grid.setVerticalSpacing(SPACE_XS)
        self.summary_values = {}
        for i, key in enumerate(self.SUMMARY_ROWS):
            name = self._label(key, "Label")
            grid.addWidget(name, i, 0, Qt.AlignTop)
            value = self._label("", rich=True)
            value.setWordWrap(True)
            grid.addWidget(value, i, 1)
            self.summary_values[key] = (name, value)
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)
        self.files_rule = rule()
        layout.addWidget(self.files_rule)
        self.files_head = self._label("", "Meta")
        layout.addWidget(self.files_head)

        self.files_list = self._label("", "Meta")
        self.files_list.setWordWrap(True)
        self.files_list.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.files_list.setTextInteractionFlags(Qt.TextSelectableByMouse)
        # The list takes the room left under the rows, never theirs, and
        # shows as many names as fit there (_fit_files). It lies in a box
        # without a layout: a wrapped label in the layout would ask for the
        # height of all its lines, squeezing the rows.
        self.files_box = QWidget()
        self.files_box.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Ignored)
        self.files_box.setMinimumHeight(3 * self.files_list.fontMetrics().lineSpacing())
        self.files_list.setParent(self.files_box)
        self.files_box.installEventFilter(self)
        self._file_names, self._files_total = [], 0
        layout.addWidget(self.files_box, 1)
        layout.addStretch()  # (the room, while there is no list)
        self.note_label = self._label("", "Meta")
        self.note_label.setWordWrap(True)
        layout.addWidget(self.note_label)
        return scroll

    def _build_progress(self):
        from .download_parts import render_log
        from .widgets import kicker_row, rule

        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(SPACE_L, SPACE_L, SPACE_L, SPACE_L)
        layout.setSpacing(SPACE_M)
        head, self.elapsed_label = kicker_row(self.RUNNING, "0:00 elapsed")
        self.progress_kicker = head.findChild(QLabel, "Heading")
        layout.addWidget(head)
        block = QVBoxLayout()
        block.setSpacing(SPACE_S)
        numbers = QHBoxLayout()
        numbers.setSpacing(SPACE_S)
        self.progress_count = self._label("", "DialogTitle", rich=True)
        self.progress_left = self._label("", "Hint")
        numbers.addWidget(self.progress_count)
        numbers.addWidget(self.progress_left, 0, Qt.AlignBottom)
        numbers.addStretch()
        block.addLayout(numbers)
        self.progress_bar = QProgressBar()
        self.progress_bar.setObjectName("ThinProgress")
        self.progress_bar.setTextVisible(False)
        block.addWidget(self.progress_bar)
        layout.addLayout(block)
        tiles = QHBoxLayout()
        tiles.setSpacing(SPACE_S)
        self.tile_values = {}
        for name in ("Done", "Failed"):
            tile = QFrame()
            tile.setObjectName("Tile")
            tile_layout = QVBoxLayout(tile)
            tile_layout.setContentsMargins(SPACE_M, SPACE_S, SPACE_M, SPACE_S)
            tile_layout.setSpacing(1)
            tile_layout.addWidget(self._label(name, "Meta"))
            value = self._label("0")
            tile_layout.addWidget(value)
            self.tile_values[name] = value
            tiles.addWidget(tile, 1)
        layout.addLayout(tiles)
        layout.addWidget(rule())
        self.log_view = QTextEdit()
        self.log_view.setObjectName("QuietLog")
        self.log_view.setReadOnly(True)
        self.log_view.setFrameShape(QFrame.NoFrame)
        self.log_view.setLineWrapMode(QTextEdit.WidgetWidth)
        self.log_view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        # (its lines are written in colours of the theme)
        themed(self.log_view, lambda _palette: render_log(self.log_view, self._log_lines))
        layout.addWidget(self.log_view, 1)
        return page

    def _build_footer(self):
        footer = QFrame()
        footer.setObjectName("CanvasBar")
        layout = QHBoxLayout(footer)
        layout.setContentsMargins(SPACE_L, SPACE_M, SPACE_L, SPACE_M)
        layout.setSpacing(8)
        self.footer_note = self._label("", "Meta")
        layout.addWidget(self.footer_note)
        layout.addStretch()
        self.folder_button = QPushButton("Show folder")
        self.folder_button.setObjectName("GhostButton")
        self.folder_button.setAutoDefault(False)
        self.folder_button.setToolTip("Open the folder the results were saved in")
        self.folder_button.clicked.connect(self.show_folder)
        self.folder_button.hide()
        layout.addWidget(self.folder_button)
        self.open_button = QPushButton("Open in new tab")
        self.open_button.setObjectName("GhostButton")
        self.open_button.setAutoDefault(False)
        self.open_button.clicked.connect(self.open_result)
        self.open_button.hide()
        layout.addWidget(self.open_button)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setObjectName("GhostButton")
        self.cancel_button.setToolTip(CLOSE_TIP)
        self.cancel_button.setAutoDefault(False)
        self.cancel_button.clicked.connect(self.cancel_or_abort)
        layout.addWidget(self.cancel_button)
        self.ok_button = QPushButton(self.VERB)
        self.ok_button.setObjectName("PrimaryButton")
        self.ok_button.setDefault(True)
        self.ok_button.clicked.connect(self.run)
        layout.addWidget(self.ok_button)
        foot_buttons(self.folder_button, self.open_button, self.cancel_button, self.ok_button)
        return footer

    # ------------------------------------------------------------ summary
    def schedule_summary(self, *args):
        self._scan_timer.start()

    def summary(self):
        """What a run would make, as a dict: ``count`` (the headline),
        ``sub`` (the line under it), ``rows`` {name: rich text}, ``tips``
        {name: tooltip}, ``files`` (input paths to list), ``note``, and
        ``problem`` (why it cannot run yet, or None)."""
        return {}

    def images_summary(self, images, verb="Convert"):
        """The part of ``summary`` that the tools for the ``images`` of a
        folder share: how many, from where to where, and what is missing."""
        n = len(images)
        folder = self.dir_edit.text().strip()
        self.files_count_label.setText(f"{n:,} found" if folder else "")
        rows, tips = {}, {}
        if n:
            processes = min(self.processes(), n)
            rows["Speed"] = "One at a time" if processes < 2 else f"{processes} at once"
        if folder:
            rows["From"] = f"{_escape(_short_folder(folder))} · {_escape(self.pattern_edit.text().strip())}"
            tips["From"] = folder
        if not folder:
            problem = "Choose the folder the images are in"
        elif self._scan_files is None:
            problem = "There is no such folder"
        elif not images:
            problem = "No image in the folder matches"
        else:
            problem = self._output_problem()
        info = self.outputs_summary(images, problem)
        info["rows"].update(rows)
        info["tips"].update(tips)
        if self.left_out:
            info["note"] = (
                "1 image is left out: an earlier run made it."
                if self.left_out == 1
                else f"{self.left_out:,} images are left out: an earlier run made them."
            )
        info["count"] = (n, "image" if n == 1 else "images")
        info["files"] = images
        info["verb"] = f"{verb} {how_many(images)}" if n else verb
        return info

    def outputs_summary(self, images, problem=None):
        """Of ``summary``: the first file a run makes of ``images``, their
        Stokes planes, and why it cannot (``problem``, or one of the names)."""
        info = {"rows": {}, "tips": {}, "problem": problem}
        if self.stokes_buttons is not None:
            self._offer_stokes(images[0] if images else None)
            stokes = self.stokes()
            if images:
                info["rows"]["Stokes"] = self._stokes_text()
            if not problem and stokes in STANDARD_STOKES and stokes not in self._planes:
                info["problem"] = f"{_base(images[0])} has no Stokes {stokes} plane: choose another"
        if images and not problem:
            output = os.path.abspath(self._first_output(images[0]))
            info["rows"]["Output"] = _escape(self._place_of(output, images))
            info["tips"]["Output"] = output
            info["problem"] = info["problem"] or self._names_problem(images)
        return info

    @staticmethod
    def _place_of(output, images):
        """Where the first of ``images`` is saved, for the summary: the path
        ``output``, from the images' folder if it is in there."""
        folder, name = os.path.split(output)
        source = os.path.dirname(os.path.abspath(images[0]))
        if folder == source:
            return f"{name} · {'beside the image' if len(images) == 1 else 'among the images'}"
        inside = folder.startswith(source.rstrip(os.sep) + os.sep)
        return os.path.join(os.path.relpath(folder, source) if inside else _short_folder(folder), name)

    def update_summary(self, *args):
        if self._batch is not None:
            return
        if self._ran:  # a change after a run: back to what the next would make
            self._ran = False
            self.side_pages.setCurrentIndex(0)
            self.folder_button.hide()
            self.open_button.hide()
            self.footer_note.show()
            self._scan_key = None  # the run may have added to the folder
        self._scan_asked = False
        info = self.summary() or {}
        from .styles import set_tone

        scanning = self._scan_asked and self._scan_future is not None
        self._problem = "Scanning the folder…" if scanning else info.get("problem")
        self.scan_spinner.setVisible(scanning)
        if scanning:
            info["count"] = ""
            self.files_count_label.setText("Scanning…")
        count = info.get("count", "")
        if isinstance(count, tuple):  # (number, noun)
            count = f"{count[0]:,}" + f"<span style='color:{self._quiet}'> {_escape(count[1])}</span>"
        self.count_label.setText(count or "—")
        self.count_sub.setText(self._problem or info.get("sub", ""))
        # (to be asked for what is not given yet is no warning)
        asked = bool(self._problem) and self._problem.startswith(("Choose", "Name"))
        set_tone(self.count_sub, "warning" if self._problem and not scanning and not asked else None)
        rows, tips = info.get("rows", {}), info.get("tips", {})
        for key, (name, value) in self.summary_values.items():
            text = rows.get(key)
            name.setVisible(text is not None)
            value.setVisible(text is not None)
            value.setText(_breakable(text) if text else "")
            value.setToolTip(as_typed(tips.get(key, "")))
        files = info.get("files", [])
        self.files_rule.setVisible(bool(files))
        self.files_head.setVisible(bool(files))
        self.files_box.setVisible(bool(files))
        if files:
            self.files_head.setText(info.get("files_head", "Images"))
            self._file_names = [
                _breakable(_escape(os.path.basename(f.rstrip("/\\")))) for f in files[:FILES_LISTED]
            ]
            self._files_total = len(files)
            self._fit_files()
        note = info.get("note") or (self.start_note if asked and not files else "")
        self.note_label.setText(note)
        self.note_label.setVisible(bool(note))  # (its room to the rows above)
        self.ok_button.setEnabled(self._problem is None)
        self.ok_button.setToolTip(self._problem or f"{self.STARTS} (Enter)")
        verb = info.get("verb")
        if verb:
            self.ok_button.setText(verb)

    def _fit_files(self):
        """The summary's file names, as many as fit the list's height (all
        of the first FILES_LISTED while it has no height yet), then how
        many more there are."""
        names, total = self._file_names, self._files_total
        self.files_list.setGeometry(self.files_box.rect())
        width, height = self.files_box.width(), self.files_box.height()
        for count in range(len(names), -1, -1):
            lines = names[:count]
            if total > count:
                lines = lines + [f"<span style='color:{self._quiet}'>and {total - count:,} more</span>"]
            self.files_list.setText("<br>".join(lines))
            if height <= 1 or self.files_list.heightForWidth(width) <= height:
                break

    def eventFilter(self, watched, event):
        if watched is self.files_box and event.type() == QEvent.Resize and self._file_names:
            self._fit_files()
        return super().eventFilter(watched, event)

    def say(self, text):
        """A line at the summary's foot: why a run did not start."""
        self.note_label.setText(text)
        self.note_label.show()

    def ready(self):
        """Refresh the summary; whether a run can start."""
        self._scan_timer.stop()
        self._scan_key = None  # the folder may have changed since it was listed
        self.update_summary()
        if self._scan_asked and self._scan_future is not None:
            try:
                wait_for(self, "Scanning the folder…", self._scan_future)
            except Cancelled:
                return False
            self._take_scan()
            self.update_summary()
        return self._problem is None

    # ------------------------------------------------------------- the log
    def log(self, message, status=""):
        """A line in the run's log, shown newest first."""
        from .download_parts import add_log_line

        self._log_lines.insert(0, (datetime.now().strftime("%H:%M"), message, status))
        add_log_line(self.log_view, self._log_lines[0])

    def log_text(self):
        """The log, oldest line first, as plain text."""
        return "\n".join(
            f"{message}  {status}".rstrip() for _, message, status in reversed(self._log_lines)
        )

    # ------------------------------------------------------------- running
    def run(self):
        """The main button: check the form and start the batch."""

    def outputs_to_make(self, images):
        """What a run makes of ``images``, as (image, output, its Stokes plane
        or None for all) for each file, once it is sure that they can be
        written and the user has said, if some are there already, whether to
        replace or skip those. Starts the run's log. None: the run is off."""
        try:
            stokes = self.stokes() if self.stokes_buttons is not None else "All"
            if stokes == "Split":
                planes = run_in_background(
                    self, "Reading which Stokes planes the images have…", stokes_planes, images
                )
                tasks = [
                    (path, with_plane(self.output_for(path), plane), plane)
                    for path in images
                    for plane in planes[path]
                ]
            else:
                plane = None if stokes == "All" else stokes
                tasks = [(path, self.output_for(path), plane) for path in images]
            there = run_in_thread(self, "Looking at the output folder…", _existing_outputs, tasks)
        except Cancelled:
            return None
        except Exception as e:
            show_error(self, "Not started", reason(e), traceback.format_exc())
            return None
        if there:
            answer = self.ask_to_replace(there, len(tasks))
            if answer is None:
                return None
        self.start_log()
        if there and answer == "skip":
            tasks = [task for task in tasks if task[1] not in there]
            self.log(f"{len(there):,} skipped: there already")
        return tasks

    def ask_to_replace(self, there, total):
        """Ask what to do about the outputs ``there`` already, of ``total``:
        "replace" or "skip" them, or None: do nothing."""
        n = len(there)
        one, some = n == 1, n < total
        path = next(iter(there))
        if total == 1:
            text = f"{_base(path)} is there already."
        elif some:
            text = f"{n:,} of the {total:,} files {'is' if one else 'are'} there already."
        else:
            text = f"{'Both' if n == 2 else f'All {n:,}'} files are there already."
        them = "it" if one else "them"
        box = QMessageBox(QMessageBox.Question, f"Replace {them}?", text, QMessageBox.Cancel, self)
        box.setInformativeText(f"In {_short_home(os.path.dirname(path))}")
        skip = box.addButton(f"Skip {them}", QMessageBox.AcceptRole) if some else None
        replace = box.addButton(f"Replace {them}", QMessageBox.AcceptRole)
        box.setDefaultButton(skip or box.button(QMessageBox.Cancel))
        for button in box.buttons():
            # (a message box has room for the least width of its buttons, which
            # the stylesheet gives them whatever they say)
            button.ensurePolished()
            button.setMinimumWidth(button.sizeHint().width())
        box.exec_()
        if box.clickedButton() is replace:
            return "replace"
        return "skip" if skip is not None and box.clickedButton() is skip else None

    def start_images(self, worker, tasks):
        """Run ``worker`` on the (image, output, ...) ``tasks``."""
        split = self.stokes_buttons is not None and self.stokes() == "Split"
        self._makes_images = True
        self.start_batch(
            worker,
            tasks,
            processes=self.processes(),
            output_folder=os.path.dirname(tasks[0][1]),
            cleanup=_discard_output,
            noun=("file", "files") if split else None,
        )

    def start_batch(self, worker, tasks, processes=1, output_folder="", cleanup=None, noun=None):
        """Run ``worker`` on ``tasks`` in up to ``processes`` processes.
        ``cleanup(task)`` is called, on a thread, for those not done if the
        user stops it. ``noun``: what one task makes (else NOUN)."""
        self.output_folder = output_folder
        self._noun = noun or self.NOUN
        self._done = self._failed = 0
        self._worked = []
        self._total = len(tasks)
        self._started = time.time()
        self.progress_kicker.setText(self.RUNNING)
        self.side_pages.setCurrentIndex(1)
        self.form.setEnabled(False)
        self.ok_button.setEnabled(False)
        self.folder_button.hide()
        self.open_button.hide()
        self.cancel_button.setText("Stop")
        self.cancel_button.setToolTip("Stop now: what is done by then is kept (Esc)")
        self.cancel_button.setEnabled(True)
        self._close_after_batch = False
        runner = BatchRunner(worker, tasks, processes, parent=self, cleanup=cleanup)
        runner.result.connect(self._on_batch_result)
        runner.error.connect(self._on_batch_error)
        runner.finished.connect(self._on_batch_finished)
        self._batch = runner
        self._render_progress()
        self._tick()
        self._timer.start()
        runner.start()

    def start_log(self):
        """Clear the log for a new run (before the lines that lead up to
        ``start_batch``)."""
        self._log_lines = []
        self.log_view.clear()

    def batch_running(self):
        return self._batch is not None

    def _tick(self):
        if self._started is None:
            return
        elapsed = int(time.time() - self._started)
        self.elapsed_label.setText(f"{elapsed // 60}:{elapsed % 60:02d} elapsed")

    def _render_progress(self, finished=False):
        from .download_parts import _duration_text

        total = self._total
        handled = self._done + self._failed
        noun = self._noun[0] if total == 1 else self._noun[1]
        if finished:
            self.progress_count.setText(
                f"{self._done:,}" + f"<span style='color:{self._quiet}'> of {total:,} {noun}</span>"
            )
            self.progress_left.setText("")
        else:
            self.progress_count.setText(
                f"{handled:,}" + f"<span style='color:{self._quiet}'> / {total:,} {noun}</span>"
            )
            if self._batch.aborted:
                self.progress_left.setText("stopping…")
            elif handled and self._started:
                left = (time.time() - self._started) / handled * (total - handled)
                self.progress_left.setText(f"≈ {_duration_text(left)} left" if left > 5 else "almost done")
            else:
                self.progress_left.setText("working…")
        if finished or (handled and not self._batch.aborted):
            self.progress_bar.setRange(0, max(1, total))
            self.progress_bar.setValue(handled)
        else:
            # Nothing to count yet (workers starting, a batch of one running)
            # or any more (stopping): the bar sweeps rather than sit still
            self.progress_bar.setRange(0, 0)
        self.tile_values["Done"].setText(f"{self._done:,}")
        self.tile_values["Failed"].setText(f"{self._failed:,}")

    def abort_batch(self):
        if self._batch is not None and not self._batch.aborted:
            self._batch.abort()
            self.log("Stopping…")
            self.progress_kicker.setText("Stopping…")
            self._render_progress()
            self.cancel_button.setEnabled(False)

    def cancel_or_abort(self):
        """Cancel: Stop while a batch runs, else close."""
        if self._batch is not None:
            self.abort_batch()
        else:
            self.reject()

    def reject(self):
        # Esc and the window's close button: stop the batch first
        if self._batch is not None:
            self._close_after_batch = True
            self.abort_batch()
            return
        super().reject()

    def work_to_stop(self):
        """What closing the window stops, for SolarViewer to ask about as it closes."""
        if self._batch is None or self._batch.aborted:
            return ""
        noun = self._noun[0] if self._total == 1 else self._noun[1]
        return f"{self.windowTitle()} is still at work: {self._done:,} of {self._total:,} {noun} done (they stay)"

    def batch_result(self, task, value):
        """Log ``value``, what the worker returned for ``task``; return
        whether the task worked."""
        image, made = _base(task[0]), _base(task[1])
        # (the names the new files get here have the image's own in them)
        self.log(made if image_stem(image) in made else f"{image} → {made}", value or "")
        return True

    def batch_error(self, task, message):
        """The worker raised on ``task``."""
        self.log(f"{_base(str(task[0]))}: {message}", "failed")

    def batch_finished(self, aborted):
        """After the last task: log how it went."""
        if not aborted:
            self.log(f"{self.DONE} {self._done:,} of {self._done + self._failed:,}")

    def _on_batch_result(self, index, value):
        if self.batch_result(self._batch.tasks[index], value) is False:
            self._failed += 1
        else:
            self._done += 1
            self._worked.append(index)
        self._render_progress()

    def _on_batch_error(self, index, message):
        self._failed += 1
        self.batch_error(self._batch.tasks[index], message)
        self._render_progress()

    def _on_batch_finished(self):
        runner, self._batch = self._batch, None
        runner.wait()  # "finished" comes just before the thread ends
        self._timer.stop()
        self._tick()
        self._started = None
        self.form.setEnabled(True)
        self.cancel_button.setText("Close")
        self.cancel_button.setToolTip(CLOSE_TIP)
        self.cancel_button.setEnabled(True)
        self.ok_button.setEnabled(True)
        self._ran = True
        if runner.aborted:
            self.log("Stopped before the end")
            heading = "Stopped"
        elif self._failed and not self._done:
            heading = "Failed"
        elif self._failed:
            heading = f"Done · {self._failed:,} failed"
        else:
            heading = "Done"
        self.progress_kicker.setText(heading)
        self._render_progress(finished=True)
        self.folder_button.setVisible(bool(self._done and self.output_folder))
        self._offer_to_open([runner.tasks[index] for index in sorted(self._worked)])
        if self._close_after_batch:
            super().reject()
        else:
            self.batch_finished(runner.aborted)
        runner.deleteLater()

    def show_folder(self):
        if self.output_folder:
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.output_folder))

    def _offer_to_open(self, tasks):
        """After the ``tasks`` that worked: a button that shows what they made,
        if they made images and the main window is there to show them."""
        self.made_images = [output for _, output, *_ in tasks] if self._makes_images else []
        if not self.made_images or not hasattr(self.parent(), "open_path"):
            return
        self.open_button.setToolTip(
            f"Show {_base(self.made_images[0])} in the main window, in a tab of its own"
            + ("; the next file key goes on to the others" if len(self.made_images) > 1 else "")
        )
        self.open_button.show()
        self.footer_note.hide()  # (of what a run writes; its room to the buttons)

    def open_result(self):
        """Open the first image the run made in a new tab of the main window."""
        window, path = self.parent(), self.made_images[0]
        window.open_path(path, window.add_new_tab(_base(path)))
        window.raise_()
        window.activateWindow()
