"""Python processes that SolarViewer starts of itself: its tools, CASA's tasks."""

import os
import site
import sysconfig

from .. import NO_CASA_LOOK, leave_removed_folder

# The folder this SolarViewer is imported from
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def own_environment(**more):
    """The environment, with ``more``, for a process that is to import the
    SolarViewer that starts it: run from a folder it is not installed in
    ("python -m" in a checkout), its processes would import the one that is
    installed, another version. Without the paths to Qt's plugins that
    opencv-python sets, which are not for PyQt5. CASA does not look for newer
    data of its own there."""
    env = {**os.environ, NO_CASA_LOOK: "1", **more}
    for name in ("QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH"):
        env.pop(name, None)
    places = [place for place in env.get("PYTHONPATH", "").split(os.pathsep) if place]
    # (site-packages never: Python's own modules would come after those in it)
    installed = sysconfig.get_path("purelib"), sysconfig.get_path("platlib"), site.getusersitepackages()
    if ROOT not in installed:  # (first: there may be another copy on the path, too)
        env["PYTHONPATH"] = os.pathsep.join([ROOT, *(place for place in places if place != ROOT)])
    return env


def working_folder():
    """Where such a process runs, which may leave a file there: in the current
    folder, or in the home folder if that cannot be written to or is gone."""
    leave_removed_folder()
    here = os.getcwd()
    return here if os.access(here, os.W_OK) else os.path.expanduser("~")
