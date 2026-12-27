"""
Videos of images on an SSH server, made on this computer.

The server needs only SSH: its files are fetched into the local cache
(remote.remote_files.RemoteFiles) and the video is made from the copies.
These helpers find which server files frames need and put the local
copies in their place; the rest of the video code sees local files only.
"""

import os

from ..processing.planes import cube_of
from .region import chosen_images, moved_to


def frame_paths(files, options, indices):
    """The files frames ``indices`` need: image, difference image, and each
    enabled contour layer's file (fixed files, and those of a composite: the
    ones not on this computer)."""
    needed = []
    difference, composites = options.get("difference_files") or [], options.get("composite_files") or []
    for i in indices:
        if i < len(files):
            needed.append(files[i])
        if i < len(difference):
            needed.append(difference[i])
        if i < len(composites):
            needed += filter(_on_server, composites[i])
        for layer in options.get("contour_layers") or []:
            if not layer.get("enabled", True):
                continue
            frame_files = layer.get("frame_files") or []
            if layer.get("source") == "series" and i < len(frame_files):
                needed.append(frame_files[i])
            elif layer.get("source") == "external" and _on_server(layer.get("external_image")):
                needed.append(layer["external_image"])
    return list(dict.fromkeys(p for p in needed if p))


def fetch_chosen(files, options, fetch):
    """Have ``fetch(paths)`` bring the images that the region and the line plot's
    box were chosen on: they need not be frames. One that is not on the server any
    more stops nothing: it is brought from where it was moved to, or the video says
    that it is not there (region.settle_chosen)."""

    def fetched(path):
        try:
            fetch([path])
        except OSError:
            return False
        return True

    for path in filter(_on_server, chosen_images(options)):
        if not fetched(path):
            moved_to(path, files, there=fetched)


def _on_server(path):
    """A path that is not on this computer (a server path)."""
    return bool(path) and not os.path.exists(cube_of(path)[0])


def localize(files, options, local_of):
    """(files, options) with every server path replaced by
    ``local_of(path)``, its local copy (or where it will be)."""
    options = dict(options)
    if options.get("difference_files"):
        options["difference_files"] = [local_of(p) for p in options["difference_files"]]
    if options.get("composite_files"):
        options["composite_files"] = [
            [local_of(p) if _on_server(p) else p for p in together] for together in options["composite_files"]
        ]
    if _on_server(options.get("region_image")):
        options["region_image"] = local_of(options["region_image"])
    line_plot = options.get("line_plot") or {}
    if _on_server(line_plot.get("box_image")):
        options["line_plot"] = dict(line_plot, box_image=local_of(line_plot["box_image"]))
    layers = []
    for layer in options.get("contour_layers") or []:
        layer = dict(layer)
        if layer.get("frame_files"):
            layer["frame_files"] = [local_of(p) for p in layer["frame_files"]]
        if layer.get("source") == "external" and _on_server(layer.get("external_image")):
            layer["external_image"] = local_of(layer["external_image"])
        layers.append(layer)
    if "contour_layers" in options:
        options["contour_layers"] = layers
    return [local_of(p) for p in files], options


def sample_indices(count):
    """Frames previewed before all are fetched: the first, middle and last."""
    if count <= 0:
        return []
    return sorted({0, count // 2, count - 1})

