"""
Which instrument took an image, by its FITS header and its file name: for its
display preset (core/presets.py), its colormap and its name in a title, and
for whether a radial filter is of use to it. No Qt here.
"""

import os
import re

from .image_meta import magnetograph_shows, plane_frequency

# The wavelengths (Å) of each instrument, as they are looked for in the name
# of a file whose header does not say
WAVELENGTHS = {
    "AIA": (94, 131, 171, 193, 211, 304, 335, 1600, 1700, 4500),
    "EIT": (171, 195, 284, 304),
    "IRIS": (1330, 1400, 2796, 2832),
    "SUVI": (94, 131, 171, 195, 284, 304),
}

# What they show is not told by a wavelength: see magnetograph_shows
MAGNETOGRAPHS = "HMI", "MDI", "GONG"


def colormap_of(instrument, variant):
    """The name of sunpy's colormap for the images of an instrument, as
    detect_instrument has the two (see processing/colormaps.py), "" if it has
    none of its own."""
    if instrument == "LASCO":
        return f"soholasco{variant[1]}"
    if instrument == "STEREO":
        return "sdoaia171" if variant == "EUVI" else "soholasco2"
    names = {"AIA": "sdoaia{}", "EIT": "sohoeit{}", "IRIS": "irissji{}", "SUVI": "goes-rsuvi{}"}
    return names.get(instrument, "").format(variant)


def _wavelength_in_name(fname, instrument, default, patterns=("{}",)):
    for w in WAVELENGTHS[instrument]:
        if any(p.format(w) in fname for p in patterns):
            return w
    return default


def _text(header, key):
    return str(header.get(key) or "").strip()


def _wavelength(header, unit="Angstrom"):
    """The wavelength in the ``header`` in Å, 0 if it has none (the slit-jaw
    images of IRIS call it TWAVE1). It is in ``unit`` where the header does
    not say: None for an instrument of which that is not known."""
    from astropy import units as u

    try:
        value = float(_text(header, "WAVELNTH") or _text(header, "TWAVE1") or 0)
        named = _text(header, "WAVEUNIT")
        if re.fullmatch(r"-\d+", named):  # (-9 for nm: a power of ten, of metres)
            return round(value * 10.0 ** (int(named) + 10))
        named = unit if named in ("", "0") else named
        return round(value * u.Unit(named).to(u.Angstrom)) if named else 0
    except (ValueError, OverflowError, u.UnitConversionError):  # (sunpy gives a radio image its frequency for one)
        return 0


def is_coronagraph(header, filename):
    """Whether an image is a coronagraph's, the images the radial filter is
    made for."""
    return of_coronagraph(detect_instrument(header, filename))


def of_coronagraph(match):
    """Whether what :func:`detect_instrument` found is a coronagraph (LASCO, COR)."""
    instrument, variant = match or ("", "")
    return instrument == "LASCO" or (
        instrument == "STEREO" and str(variant).upper().startswith("COR")
    )


def is_browse_image(header):
    """Whether the values of an image are those of a picture (8 bits, scaled
    to be looked at, as the archive of Helioviewer has them), not measured
    ones: its header can still say DN."""
    history = " ".join(map(str, header["HISTORY"])) if "HISTORY" in header else ""
    return "display values (8-bit" in history or header.get("BITPIX") == 8


def detect_instrument(header, filename):
    """Guess ``(instrument, variant)`` from a FITS header and file name: a
    key of ``presets.INSTRUMENTS``, and its wavelength, its detector or what
    it shows.

    Returns ``None`` when it is none of these.
    """
    fname = os.path.basename(filename).lower()
    telescop = _text(header, "TELESCOP").upper()
    instrume = _text(header, "INSTRUME").upper()
    detector = _text(header, "DETECTOR").upper()
    wavelength = _wavelength(header)

    if telescop == "SDO/HMI" or "HMI" in instrume or "hmi" in fname:
        return "HMI", magnetograph_shows(header, fname).upper()
    if telescop == "SDO/AIA" or instrume.startswith("AIA") or "aia" in fname:
        if wavelength == 0 and "aia" in fname:
            wavelength = _wavelength_in_name(fname, "AIA", 171)
        return "AIA", wavelength
    if (telescop == "SOHO" and instrume == "EIT") or telescop.endswith("(EIT)") or "eit" in fname or "efz" in fname:
        if wavelength == 0 and ("eit" in fname or "efz" in fname):
            wavelength = _wavelength_in_name(fname, "EIT", 171)
        return "EIT", wavelength
    if (telescop == "SOHO" and "LASCO" in instrume) or "lasco" in fname:
        det = detector
        if not det and "lasco" in fname:
            if "cal_2" in fname:
                det = "C2"
            elif "cal_3" in fname:
                det = "C3"
        return "LASCO", "C3" if "C3" in det else "C2"
    content = _text(header, "CONTENT").upper()
    if (telescop == "SOHO" and ("MDI" in instrume or content.startswith("MDI"))) or fname.startswith(("mdi", "fd_m_", "fd_ic_")):
        return "MDI", magnetograph_shows(header, fname).upper()
    if telescop == "IRIS" or "SJI" in instrume or "iris" in fname or "sji" in fname:
        if wavelength == 0 and ("iris" in fname or "sji" in fname):
            wavelength = _wavelength_in_name(fname, "IRIS", 1330)
        return "IRIS", wavelength
    if "SUVI" in (*instrume.split(), detector) or "suvi" in fname:
        if wavelength == 0 and "suvi" in fname:
            wavelength = _wavelength_in_name(fname, "SUVI", 171, ("{}", "ci0{}"))
        return "SUVI", wavelength
    if "GONG" in telescop or "GONG" in instrume or "gong" in fname:
        return "GONG", magnetograph_shows(header, fname).upper()
    stereo_names = {
        "EUVI": ("euvi", "eua", "eub"),
        "COR1": ("cor1", "c1a", "c1b"),
        "COR2": ("cor2", "c2a", "c2b"),
    }
    if instrume == "SECCHI" or any(
        n in fname for names in stereo_names.values() for n in names
    ):
        for det, names in stereo_names.items():
            if detector == det or any(n in fname for n in names):
                return "STEREO", det
    return None


def short_name(header, filename):
    """What an image is called where there is little room: "AIA 171 Å",
    "LASCO C2", "EUVI-A 195 Å", "HMI magnetogram"; "" if nothing says what
    took it."""
    instrument, variant = detect_instrument(header, filename) or ("", None)
    wavelength = _wavelength(header)
    if instrument in MAGNETOGRAPHS:
        # (the wavelength is that of the line it measures in, but GONG has a filter for H-alpha too)
        return f"{instrument} {'H-alpha' if wavelength == 6563 else variant.lower()}"
    if instrument == "LASCO":
        return f"LASCO {variant}"
    if instrument == "STEREO":
        craft = _spacecraft(header)
        name = f"{variant}-{craft}" if craft else variant
        if variant != "EUVI":
            return name
    elif instrument:
        name, wavelength = instrument, variant
    else:
        name, wavelength = _abbreviated(header, "INSTRUME") or _abbreviated(header, "TELESCOP"), _wavelength(header, None)
    return f"{name} {wavelength} Å" if name and wavelength else name


def _spacecraft(header):
    """"A" or "B", which of the two STEREO an image is from; "" if it does
    not say."""
    craft = _text(header, "OBSRVTRY").upper().replace("_", "-").rpartition("-")[2]
    return craft if craft in ("A", "B") else ""


def _abbreviated(header, key):
    """The name of a telescope or an instrument: "EIT" of "Extreme-ultraviolet
    Imaging Telescope (EIT)"."""
    name = _text(header, key)
    found = re.search(r"\(([^()]+)\)$", name)
    return "" if name.lower() == "unknown" else found[1] if found else name


def image_source(header, frequency=""):
    """Where an image is from, as its title says it: the instrument of a
    telescope SolarViewer knows ("SDO/AIA 171 Å", "SOHO LASCO C2",
    "STEREO-A EUVI 195 Å", "SDO/HMI magnetogram"), or the frequency of a
    radio image ("110.74 MHz", or ``frequency`` where the caller has it in
    words), or else the names its header has; "" if it says nothing."""
    instrument = (detect_instrument(header, "") or ("",))[0]
    short = short_name(header, "")
    if instrument == "STEREO":
        craft = _spacecraft(header)
        return f"STEREO-{craft} {short.replace(f'-{craft}', '', 1)}" if craft else f"STEREO {short}"
    if instrument:
        whole = {
            "AIA": "SDO/AIA", "HMI": "SDO/HMI", "EIT": "SOHO EIT", "LASCO": "SOHO LASCO", "MDI": "SOHO MDI",
            "IRIS": "IRIS SJI", "SUVI": f"{_text(header, 'TELESCOP') or 'GOES'} SUVI",
        }.get(instrument, instrument)
        return short.replace(instrument, whole, 1)
    if not frequency and (hertz := plane_frequency(header)):
        frequency = f"{hertz * 1e-6:.2f} MHz"
    if frequency:
        return frequency
    telescope = _abbreviated(header, "TELESCOP")
    if telescope and not short.lower().startswith(telescope.lower()):
        own = _abbreviated(header, "INSTRUME")
        # ("SOLO/EUI/FSI" of the EUI)
        return short.replace(own, telescope, 1) if own.lower() in telescope.lower() else f"{telescope} {short}"
    return short
