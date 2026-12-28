"""
The window Image information: what an image file says of itself, in plain words and
as its whole header.
"""

from ..processing.metadata import SECTIONS, format_metadata_text
from .file_info import FileInfoWindow

TITLE = "Image information"  # as the menu calls it


class ImageInfoDialog(FileInfoWindow):
    """``metadata`` (from get_image_metadata) of the file ``imagename``, with ``note``
    above it."""

    def __init__(self, parent, metadata, imagename, note=""):
        super().__init__(TITLE, "metadata", parent)
        words = {title: metadata[key] for key, title in SECTIONS if key in metadata}
        self.show_file(imagename, words, metadata["raw_header"], format_metadata_text(metadata, imagename), note)
