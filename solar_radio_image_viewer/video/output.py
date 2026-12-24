"""
The files of a video: the name they are saved under, those of an earlier
video it would replace, and writing the new ones so that the earlier stay
as they are until the new are complete.
"""

import logging
import os
import re
import shutil
import tempfile

from ..processing.temp_files import _running as process_running
from .lightcurve import lightcurve_csv_path

logger = logging.getLogger(__name__)

# What a video's file name can end in: the formats offered, and the other
# containers that take MP4's H.264
H264_EXTENSIONS = (".mp4", ".avi", ".mov", ".mkv", ".m4v")
EXTENSIONS = H264_EXTENSIONS + (".webm", ".gif", ".png")


def with_extension(path, default=".mp4"):
    """``path`` ending in a video's extension: ``default`` is added to a
    name without one. What follows any other dot belongs to the name
    ("sun_110.74MHz")."""
    return path if os.path.splitext(path)[1].lower() in EXTENSIONS else path + default


def with_format(path, ext):
    """``path`` for a video of the format ``ext``, in place of another
    video's extension."""
    stem, old = os.path.splitext(path)
    return (stem if old.lower() in EXTENSIONS else path) + ext


def png_frame(output_file, number):
    """The file of frame ``number`` (from 1) of a video saved as PNG frames."""
    return f"{os.path.splitext(output_file)[0]}_{number:04d}.png"


def _is_frames(output_file):
    return os.path.splitext(output_file)[1].lower() == ".png"


def _png_frames(output_file, frames=0):
    """The PNG frames there are under this name: the numbers without a gap
    from 1 (another "sun_2023.png" is no frame of "sun.png"), and any up to
    ``frames``."""
    found, number = [], 1
    while True:
        path = png_frame(output_file, number)
        if os.path.exists(path):
            found.append(path)
        elif number > frames:
            return found
        number += 1


def existing_files(output_file, frames=0, csv=False):
    """The files a video of ``frames`` frames saved as ``output_file``
    replaces. For PNG frames, all of the earlier video's: those left of a
    longer one would look like the end of the new. With ``csv`` also the
    line plot's values."""
    if _is_frames(output_file):
        found = _png_frames(output_file, frames)
    else:
        found = [output_file] if os.path.exists(output_file) else []
    if csv and os.path.exists(lightcurve_csv_path(output_file)):
        found.append(lightcurve_csv_path(output_file))
    return found


def first_file(output_file):
    """The file making ``output_file`` starts: PNG frames are numbered."""
    return png_frame(output_file, 1) if _is_frames(output_file) else output_file


def cannot_save(output_file):
    """Why a video can't be saved as ``output_file`` (an absolute path), or
    None. Its folder need not be there yet."""
    if os.path.isdir(output_file):
        return f"{output_file} is a folder. Add the video's file name to it."
    folder = existing_folder(output_file)
    if not os.path.isdir(folder):
        return f"{folder} is a file, not a folder. Choose another output folder."
    if not os.access(folder, os.W_OK | os.X_OK):
        return f"Files cannot be written in {folder}. Choose another output folder."
    return None


def existing_folder(output_file):
    """The folder of ``output_file``, or the nearest above it that is there."""
    folder = os.path.dirname(output_file)
    while not os.path.lexists(folder):
        folder = os.path.dirname(folder)
    return folder


def replace_question(files):
    """(title, text) asking whether ``files`` (see existing_files) may be
    replaced; numbered frames are named by the first and the last."""
    names = [os.path.basename(path) for path in files]
    frames = [name for name in names if name.lower().endswith(".png")]
    if len(frames) > 2:
        names = [f"{frames[0]} to {frames[-1]} ({len(frames)} frames)", *names[len(frames):]]
    what = "it" if len(files) == 1 else "them"
    return (
        "Replace the file?" if len(files) == 1 else "Replace the files?",
        f"Already in {os.path.dirname(files[0])}:\n\n" + "\n".join(names)
        + f"\n\nReplace {what}? Until the new video is complete, nothing is changed.",
    )


class StagedFiles:
    """The files of a video while it is made: in a hidden folder beside
    ``output_file`` (write to ``path``), moved to their place when all are
    complete. A video that is cancelled or fails leaves nothing behind, and
    an earlier one of that name as it was."""

    def __init__(self, output_file):
        # (a link stays one: the file it points to is replaced)
        self._target = os.path.realpath(output_file)
        self._folder, name = os.path.split(self._target)
        self._made = self._make_folder()
        prefix = f".{os.path.splitext(name)[0][:80]}.p"
        self._remove_leftovers(prefix)
        self._stage = tempfile.mkdtemp(prefix=f"{prefix}{os.getpid()}-", dir=self._folder)
        self.path = os.path.join(self._stage, name)

    def _make_folder(self):
        """Make the output's folder; the folders that took, deepest first."""
        missing, folder = [], self._folder
        while not os.path.isdir(folder):
            missing.append(folder)
            folder = os.path.dirname(folder)
        os.makedirs(self._folder, exist_ok=True)
        return missing

    def _remove_leftovers(self, prefix):
        """What a SolarViewer that ended while making this video left."""
        for name in os.listdir(self._folder):
            match = re.match(re.escape(prefix) + r"(\d+)-", name)
            if match and not process_running(int(match.group(1))):
                shutil.rmtree(os.path.join(self._folder, name), ignore_errors=True)

    def put_in_place(self):
        """Move the files to their place, over those of an earlier video."""
        names = sorted(os.listdir(self._stage))
        for name in names:
            os.replace(os.path.join(self._stage, name), os.path.join(self._folder, name))
        if _is_frames(self._target):
            new = {os.path.join(self._folder, name) for name in names}
            for path in _png_frames(self._target):
                if path not in new:
                    os.remove(path)

    def discard(self):
        """Remove the hidden folder with what is still in it, and the
        output's own folder if it was made for this and is empty."""
        shutil.rmtree(self._stage, ignore_errors=True)
        for folder in self._made:
            try:
                os.rmdir(folder)
            except OSError:
                break
