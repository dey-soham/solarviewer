"""
A composite as what a video is of, instead of the images of a folder by
themselves or one image. It is taken from the main window, where it is made and
its layers are chosen.

The frames follow the images of the folder, as those of a series do: each shows
the image with those that belong to its time (video/composite.py). The colours of
one image mean nothing then, and are not there to be chosen.
"""

import glob
import os
import re

from ...core.file_navigation import _own_pattern
from ...processing.companions import FREQUENCY
from ...processing.instruments import detect_instrument
from ..composite import FIXED, paints

OWN_COLOURS = (
    "As in the main window: each image of the composite in the range it has there.\n"
    "Up to the highest of all: each to its highest peak in all frames"
)
OWN_PRODUCTS = "The composite has the Stokes products it has in the main window"


def pattern_alike(path, header):
    """The glob of the images named like ``path``, which has ``header``, and of
    its frequency or wavelength where its name says that: of a folder with several
    of each time, one of each."""
    name, pattern = os.path.basename(path), _own_pattern(path)
    said, (_, wavelength) = FREQUENCY.search(name), detect_instrument(header, path) or (None, None)
    if not said and isinstance(wavelength, int) and wavelength:
        said = re.search(rf"(?<!\d)0*{wavelength}(?!\d)", name)
    if not said:
        return pattern
    before = name[: said.start()][-1:]  # (36.8MHz is not 136.8MHz)
    return ("*" if before else "") + glob.escape(before + said.group()) + pattern


class CompositeSourceMixin:
    """The composite of the main window as what the video is of. Mixed into
    VideoCreationDialog.

    ``viewer_composite`` is None, or has "composite" (as composite.as_saved gives
    it), "folder" (where its images are, None: beside those of the frames), "name"
    (what it is) and, of the image it is made around, "image" (what that is) and
    "stokes" (its product)."""

    viewer_composite = None

    def _offer_composite(self, taken):
        """The composite is ``taken`` from now on, or there is none to choose (None)."""
        self.viewer_composite = taken
        self.image_composite_radio.setVisible(bool(taken))
        self.composite_label.setText(taken["name"] if taken else "")
        if not taken and self.image_composite_radio.isChecked():
            self.image_series_radio.setChecked(True)
        self._follow_composite()

    def _take_viewer_composite(self, tab, keep_range=False):
        """Make the video of the composite in ``tab``, the main window's, or of its
        images alone where there is none. It is in the ranges it is drawn in
        there, as when it plays, unless the video was of a composite before and
        is to ``keep_range``."""
        drawing, before = tab.shown_composite(), self._paints_composite()
        if drawing is None:
            self._offer_composite(None)
            self.image_series_radio.setChecked(True)
            return
        from ...processing.composite import as_saved
        from ...processing.composite_words import title

        own, what = tab.own_name(), title(drawing.facts._replace(time=None))
        self._offer_composite({
            "composite": as_saved(tab.composite._replace(held=drawing.ranges)),
            "folder": tab.composite_folder,
            "name": what if drawing.paints else f"Contours of {what} over {own}",
            "image": own,
            "stokes": tab.stokes_combo.currentText(),
        })
        self.image_composite_radio.setChecked(True)
        # (the others of its time are in one frame with it: of a folder that has them all, this one is followed)
        self.input_pattern_edit.setText(pattern_alike(tab.composite_files()[1], tab._cached_fits_header or {}))
        if drawing.paints and not (keep_range and before):
            self._set_range_mode(FIXED)

    def _shows_composite(self):
        """Whether the frames show the composite."""
        return self.viewer_composite is not None and self.image_composite_radio.isChecked()

    def _paints_composite(self):
        """Whether they show it in the place of their images, not contours over
        these."""
        return self._shows_composite() and paints(self.viewer_composite)

    def _composite_options(self):
        """What the video's options say of it."""
        if not self._shows_composite():
            return {}
        options = {"composite": self.viewer_composite["composite"]}
        if self._paints_composite():  # (the image itself is measured for the light curve, as it is)
            options.update(
                stokes=self.viewer_composite["stokes"], difference="none", radial_filter="", subtract_background=False
            )
        return options

    def _follow_composite(self, *_):
        """Another composite, or none, is what the video is of: the choices that go
        with it."""
        painted = self._paints_composite()
        for box in (self.x_min_spinbox, self.x_max_spinbox, self.y_min_spinbox, self.y_max_spinbox):
            box.setMinimum(-box.maximum() if painted else 0)  # (a corona goes on beyond the image)
        self.colorbar_check.setText("Key" if painted else "Colorbar, key" if self._shows_composite() else "Colorbar")
        self.colorbar_check.setToolTip(
            "The colours of the images, how long after the time of the frame each was\n"
            "observed and what its colour is full at, beside the picture" if painted
            else "The colours and the values they stand for, beside the image"
        )
        self._follow_difference()
        self._follow_stokes()
        self._offer_products(self._facts)
        self._show_curves()

    def _name_of_image(self):
        """What the light curve calls the frames' own image."""
        return self.viewer_composite["image"] if self._shows_composite() else "Image"
