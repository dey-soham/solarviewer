"""
What the fit of a source has found in the selected region, on the page Measure
under the numbers of that region (tools/fitting.py fits it).
"""

import math

import numpy as np
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication, QHBoxLayout, QLabel, QPushButton

from ..dialogs.form import readable_number
from ..processing.layer_geometry import radec_system
from ..processing.maps import beam_shape
from ..tools.fitting import BELOW_ALL, BELOW_ZERO, NOT_SETTLED, angle_text, with_error
from ..tools.image_stats import FLUX
from ..ui.activity import Spinner
from ..ui.controls import Section
from ..ui.errors import show_error
from ..ui.messages import toast
from ..ui.product_names import product_words
from ..ui.styles import SPACE_S, set_tone
from ..ui.value_rows import NONE, ValueRows, names_width
from ..ui.widgets import segmented

PLACES = {"radec": ("RA", "Dec"), "solar": ("Solar X", "Solar Y")}
# What is told of the source, and what that is
SOURCE = {
    FLUX: "Of the whole Gaussian, without the background",
    "Peak": "The height of the Gaussian over the background",
    **dict.fromkeys(("RA", "Dec", "Solar X", "Solar Y"), "Of its middle"),
}
SIZE = {
    "Length": "The full width at half maximum (FWHM) along the longer axis, the major axis",
    "Width": "The full width at half maximum (FWHM) along the shorter axis, the minor axis",
    "Angle": "Of the longer axis, from the north through the east; in Solar XY from solar north",
}
AS_SEEN, SHARP = 1, 2  # the columns of its size
REST = {
    "Its level": "The constant background that was fitted under the Gaussian",
    "Left over": "How good the fit is: the RMS of the residual, what is left of the values in the region once the Gaussian "
    "and the background are taken away",
}
REST_CALLED = {"Its level": "Background level", "Left over": "Left over (residual)"}
# What is said of a background that came out too low
SUNK = {
    BELOW_ALL: "The background came out {} every value in the region, which makes the peak and the flux too large. "
    "Set it to Zero, or draw a larger region.",
    BELOW_ZERO: "The background came out {} zero, which makes the peak and the flux larger. Set it to Zero, unless the "
    "image is like that around the source.",
}
MUCH = 0.1  # of the peak left over: it is not much of a Gaussian
FAINT = 3  # times its error a peak has to be


class FitBlock(Section):
    """The source fitted in the selected region of ``pane``. Its values and its
    switch begin ``values_at`` pixels from the left."""

    def __init__(self, pane, values_at):
        super().__init__("Fitted source", aside="")
        self._pane, self._region, self._fit = pane, None, None
        self.spinner = Spinner(12)
        self.head.addWidget(self.spinner)
        self.source = ValueRows({name: name for name in SOURCE}, SOURCE, values_at=values_at)
        self.source.setAccessibleName("The source")
        self.size = ValueRows(
            {name: name for name in SIZE}, SIZE, heads=("As seen", "Without the blur"), values_at=names_width(SIZE)
        )
        self.size.setAccessibleName("Its size")
        self.size.item(0, SHARP).setToolTip("What the beam adds to it is taken away (deconvolved)")
        self.rest = ValueRows(REST_CALLED, REST, values_at=values_at)
        self.rest.setAccessibleName("The background and what is left over")
        self.background = segmented(["Fitted", "Zero"])
        self.background.setToolTip("Whether a constant background is fitted under the source, or there is none")
        self.background.setAccessibleName("Background")
        self.background.chosen.connect(self._choose_background)
        row, name = QHBoxLayout(), QLabel("Background")
        row.setSpacing(0)
        name.setObjectName("Label")
        name.setFixedWidth(values_at)
        row.addWidget(name)
        row.addWidget(self.background)
        row.addStretch()
        self.words = QLabel()
        self.words.setObjectName("Hint")
        self.words.setWordWrap(True)
        self.words.setTextFormat(Qt.PlainText)
        self.words.hide()
        self.copy_button, self.remove_button, self.details_button = (
            QPushButton(text) for text in ("Copy", "Remove", "Details…")
        )
        self.copy_button.clicked.connect(self.copy)
        self.remove_button.clicked.connect(lambda: pane.fits.remove(self._region))
        self.details_button.clicked.connect(self._show_details)
        actions = QHBoxLayout()
        actions.setSpacing(SPACE_S)
        for button, called, tip in (
            (self.copy_button, "Copy the fitted source", "Copy the numbers with their errors: a spreadsheet takes them as cells"),
            (self.remove_button, "Remove the fitted source", "Take the source found away, and its ellipse off the picture"),
            (self.details_button, "Details of the fit…", "What the program that fits it said"),
        ):
            button.setAutoDefault(False)
            button.setAccessibleName(called)
            button.setToolTip(tip)
            actions.addWidget(button)
        actions.addStretch()
        for part in (self.source, self.size):
            self.body.addWidget(part)
        self.body.addLayout(row)
        for part in (self.rest, self.words):
            self.body.addWidget(part)
        self.body.addLayout(actions)

    # ------------------------------------------------------------ what is found
    def show_fit(self, region, fit):
        """The ``fit`` (tools.fitting.Fit) asked for in ``region``; None: none is."""
        self._region, self._fit = region, fit
        self.setVisible(fit is not None)
        if fit is None:
            return
        self.spinner.setVisible(fit.waits)
        self.set_aside("Fitting…" if fit.waits else "")
        self.background.choose(0 if fit.background else 1)
        for part in (self.source, self.size, self.rest):
            part.setVisible(not fit.problem)
        self.copy_button.setVisible(not fit.problem)
        self.copy_button.setEnabled(fit.numbers is not None)
        self.details_button.setVisible(bool(fit.details))
        self._say_source(fit.numbers or {})
        self._say_size(fit.numbers or {})
        self._say_rest(fit)
        # (while it is looked for anew they leave their room to what comes after them)
        self.words.setMinimumHeight(self.words.height() if fit.waits and self.words.isVisible() else 0)
        said = [] if fit.waits else [fit.problem] if fit.problem else self.remarks(self._pane, self._region, fit)
        self.words.setText("\n".join(said))
        self.words.setVisible(bool(said) or self.words.minimumHeight() > 0)
        set_tone(self.words, "warning" if fit.problem or said and not self._is_good(fit) else None)

    def _say_source(self, found):
        pane, rows = self._pane, self.source
        flux, peak = found.get("flux", math.nan), found.get("peak_flux", math.nan)
        unit, jansky = pane.flux_unit(flux)
        self._say(FLUX, flux / jansky, found.get("flux_err", 0) / jansky, unit)
        self._say("Peak", peak, found.get("peak_err"), found.get("peak_unit", ""))
        solar = pane._is_already_hpc()
        names = PLACES["solar" if solar else "radec"]
        texts = self._place(found, solar) if found else [("", "", "")] * 2
        about = "Pixel {:,.2f}, {:,.2f}".format(*self._fit.ellipse[0]) if self._fit.ellipse else ""
        for name, (text, sign, plain) in zip(names, texts):
            rows.say(name, text, sign, plain, about)
        flux_there = math.isfinite(flux) if found else math.isfinite(pane.measured(self._region).flux)
        rows.show_only([*[FLUX] * flux_there, "Peak", *names])

    def _say(self, key, value, error, unit):
        there = math.isfinite(value)
        self.source.say(key, with_error(value, error) if there else NONE, unit, f"{value:.9g}")

    @staticmethod
    def _place(found, solar):
        """(text, sign of the unit, what a click copies) for its two coordinates."""
        lon, lat = (math.degrees(found[key]) for key in ("ra_rad", "dec_rad"))
        errors = [found.get(key) for key in ("ra_err_arcsec", "dec_err_arcsec")]
        if solar:  # (imfit's longitude and latitude are Solar X and Y here)
            values = ((lon + 180) % 360 - 180) * 3600, lat * 3600
            return [(with_error(value, error), "″", f"{value:.9g}") for value, error in zip(values, errors)]
        from astropy import units as u
        from astropy.coordinates import Angle

        texts = (
            Angle(lon % 360, u.deg).to_string(unit=u.hourangle, sep=":", precision=2),
            Angle(lat, u.deg).to_string(unit=u.deg, sep=":", precision=2),
        )
        return [
            (f"{text} ± {readable_number(error, 2)}″" if error else text, "", text) for text, error in zip(texts, errors)
        ]

    def _say_size(self, found):
        has_beam = "deconv_major" in found if found else beam_shape(self._pane.psf) is not None
        self.size.setColumnHidden(SHARP, not has_beam)
        for column, (major, minor, angle, *errors) in (
            (AS_SEEN, ("major_arcsec", "minor_arcsec", "pa_deg", "major_err", "minor_err", "pa_err")),
            (SHARP, ("deconv_major", "deconv_minor", "deconv_pa", "deconv_major_err", "deconv_minor_err", "deconv_pa_err")),
        ):
            for name, key, error in zip(SIZE, (major, minor), errors):
                if found.get(key) == 0:
                    self.size.say(name, "not resolved", about="No larger than the beam: it can be a point", column=column)
                elif key in found:
                    text = angle_text(found[key], found.get(error))
                    self.size.say(name, *text, f"{found[key]:,.1f}″", column)
                else:
                    self.size.say(name, NONE, column=column)
            turned = angle in found and found.get(major) != 0
            text = with_error(found[angle], found.get(errors[2])) if turned else NONE
            self.size.say("Angle", text, "°", f"{found[angle]:.9g}" if turned else "", column=column)

    def _say_rest(self, fit):
        found = fit.numbers or {}
        level = found.get("offset", math.nan)
        self.rest.say(
            "Its level", with_error(level, found.get("offset_err")) if math.isfinite(level) else NONE,
            found.get("peak_unit", ""), f"{level:.9g}",
        )
        part = self._part_left(fit)
        self.rest.say(
            "Left over", NONE if part is None or math.isnan(part) else f"{readable_number(100 * part, 2)}% of the peak",
            about="" if part is None else f"RMS {readable_number(fit.left)} {found.get('peak_unit', '')}".rstrip(),
        )
        self.rest.show_only([*["Its level"] * fit.background, *["Left over"] * (part is not None or fit.waits)])

    @staticmethod
    def _part_left(fit):
        """What is left over in parts of the peak, None where that is not known
        (NaN: it has none)."""
        return None if fit.left is None else fit.left / abs(fit.numbers["peak_flux"] or math.nan)

    # ------------------------------------------------------------------ in words
    def _is_good(self, fit):
        its_own = fit.settled and not fit.is_cut and not fit.sunk  # (else the flux is not that of what is there)
        return its_own and not self._is_faint(fit.numbers) and not (self._part_left(fit) or 0) > MUCH

    @staticmethod
    def _is_faint(found):
        return abs(found["peak_flux"]) <= FAINT * found.get("peak_err", 0)

    @staticmethod
    def remarks(pane, region, fit):
        """What there is to know of the numbers, a sentence each."""
        found, said = fit.numbers, []
        if not fit.settled:
            said.append(NOT_SETTLED)
        elif FitBlock._is_faint(found):
            said.append(f"Its peak is less than {FAINT} times its error: there may be no source here.")
        elif (FitBlock._part_left(fit) or 0) > MUCH:
            said.append("It is not much like a Gaussian: see what is left over.")
        if fit.settled and fit.sunk:
            said.append(SUNK[fit.sunk].format("below" if found["peak_flux"] >= 0 else "above"))
        if fit.settled and fit.is_cut and fit.sunk != BELOW_ALL:  # (which asks for a larger one, too)
            said.append("It is wider than the region: a larger one gives a surer flux, size and background.")
        if found.get("deconv_major") == 0:
            said.append("The source is not resolved: it is no larger than the beam.")
        if "flux_unknown" in found and pane.image_kind() == "radio":
            said.append(f"Its flux density is not known: {found['flux_unknown']}.")
        if fit.product:
            shown = product_words(pane.stokes_combo.currentText(), first=True)
            said.append(f"This is of Stokes {fit.product}: {shown} cannot be fitted.")
        if region.shape == "ellipse" or region.angle:
            said.append("It is fitted to all the pixels of the upright box around the region.")
        return said

    # ------------------------------------------------------------- what one can do
    def _choose_background(self, number):
        self._pane.fits.set_background(self._region, number == 0)

    def _show_details(self):
        show_error(self, "The source could not be fitted", self._fit.problem, self._fit.details)

    def copy(self):
        """The numbers, with their errors and all their digits, for a spreadsheet."""
        QApplication.clipboard().setText("\n".join(self.lines()) + "\n")
        toast(self, f"The source in {self._region.name} copied")

    def lines(self):
        return source_lines(self._pane, self._region, self._fit)


def source_lines(pane, region, fit):
    """What was found in ``region``: a line of what it is of, and one for each number,
    its name, its value, its error and its unit, which a spreadsheet takes as cells."""
    found, stokes = fit.numbers, fit.product or pane.stokes_combo.currentText()
    ground = "a constant background" if fit.background else "no background"
    rows = [("Flux density", "flux", "flux_err", "Jy"), ("Peak", "peak_flux", "peak_err", found.get("peak_unit", ""))]
    numbers = [(name, found.get(key), found.get(error), unit) for name, key, error, unit in rows]
    lon, lat = (math.degrees(found[key]) for key in ("ra_rad", "dec_rad"))
    errors = [found.get(key) for key in ("ra_err_arcsec", "dec_err_arcsec")]
    if pane._is_already_hpc():
        numbers += [("Solar X", ((lon + 180) % 360 - 180) * 3600, errors[0], "arcsec"), ("Solar Y", lat * 3600, errors[1], "arcsec")]
    else:
        system = radec_system(pane._cached_fits_header, pane._cached_csys_record)
        # (imfit's error is one on the sky, not of the RA)
        wider = 3600 * math.cos(math.radians(lat))
        numbers += [
            (f"RA ({system})", lon % 360, errors[0] and errors[0] / wider, "deg"),
            (f"Dec ({system})", lat, errors[1] and errors[1] / 3600, "deg"),
        ]
    for what, major, minor, angle in (
        ("as seen", "major", "minor", "pa"), ("without the blur", "deconv_major", "deconv_minor", "deconv_pa")
    ):
        for name, key, unit in (("Length", major, "arcsec"), ("Width", minor, "arcsec"), ("Angle", angle, "deg")):
            value = found.get(key, found.get(f"{key}_{unit}"))
            numbers.append((f"{name}, {what}", value, found.get(f"{key}_err"), unit))
    unit = found.get("peak_unit", "")
    numbers += [("Background", found.get("offset"), found.get("offset_err"), unit), ("Left over, RMS", fit.left, None, unit)]
    if fit.ellipse:
        numbers += [(name, at, None, "pixel") for name, at in zip(("X", "Y"), fit.ellipse[0])]
    beam = beam_shape(pane.psf)
    if beam is not None:
        numbers += [(f"Beam, {name}", value, None, unit) for name, value, unit in zip(
            ("length", "width", "angle"), beam, ("arcsec", "arcsec", "deg")
        )]
    return [
        f"Source in {region.name} of {pane.shown_title()}, {product_words(stokes)}: a 2D Gaussian on {ground}",
        "Quantity\tValue\tError\tUnit",
        *(
            "\t".join((name, f"{value:.9g}", f"{error:.3g}" if error else "", unit)).rstrip()
            for name, value, error, unit in numbers if value is not None and np.isfinite(value)
        ),
    ]


def log_source(pane, region, fit):
    """The same as a table in Messages of SolarViewer, where that of one image stands
    under that of the other."""
    head, _names, *rows = source_lines(pane, region, fit)
    print("\n" + "=" * 70)
    print(f"  {head}")
    if pane.observation_time:
        print(f"  {pane.observation_time} UTC")
    print("=" * 70)
    for row in rows:
        name, value, error, unit = (*row.split("\t"), "", "")[:4]
        print(f"  {name:<26} {value:>16} {error and f'± {error}':>12} {unit}".rstrip())
    if not pane._is_already_hpc():
        print("  {:<26} {} {}".format("RA, Dec", *(plain for _text, _sign, plain in FitBlock._place(fit.numbers, False))))
    for remark in FitBlock.remarks(pane, region, fit):
        print(f"  {remark}")
    print("=" * 70 + "\n")
