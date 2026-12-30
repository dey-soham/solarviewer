"""
Edit > Copy as Python: a short script, with astropy and Matplotlib alone, that
draws from its file what a pane shows.

It goes by the drawing itself: what lies over the image is written down from
the artists on its axes, one after the other. One that is not known here is
never passed over: then there is no script (CannotWrite says why), and the
command is greyed with that.
"""

import json
import os
import warnings
from collections import defaultdict

import matplotlib
import numpy as np
from matplotlib.artist import Artist
from matplotlib.colors import LinearSegmentedColormap, to_hex, to_rgba
from matplotlib.lines import Line2D
from matplotlib.patches import Circle, Ellipse, Rectangle
from matplotlib.patheffects import withStroke
from matplotlib.text import Annotation, Text

from ..processing.fits_io import _image_hdu_index, is_fits, sky_axes_first
from ..processing.image_meta import casa_info, header_of_record, pixel_steps, sky_axes
from ..processing.norms import HistEqNorm
from ..processing.planes import place_of
from ..processing.plot_style import drawable
from ..processing.rms import sun_pixel
from ..processing.stokes import (
    _correlation_pairs,
    casa_stokes_labels,
    fits_stokes_axis,
    fits_stokes_labels,
    plane_index,
    planes_needed,
    uses_rms,
)
from ..processing.sun_artists import PlasmaLevels, ScaleBar, SunGrid
from ..ui.errors import ITSELF_NEEDED
from ..ui.styles import theme_manager
from ..version import __version__
from .pane_figure import Shown, draw_pane, write_region_names
from .places import menu_path

FRAMES = {"radec": "RA/Dec", "solar": "Solar XY"}
OVERLAYS = {
    SunGrid: "the solar grid: switch it off first",
    ScaleBar: "the scale bar: switch it off first",
    PlasmaLevels: "the plasma levels: switch them off first, in the settings of the solar disk",
}

# The ratios: what is over what, of planes called by the letters of planes_needed
RATIOS = {
    "Lfrac": ("p", "i"),
    "Vfrac": ("v", "i"),
    "Q/I": ("q", "i"),
    "U/I": ("u", "i"),
    "U/V": ("u", "v"),
}
LEVELS = {"fraction": " of the peak", "sigma": " times the RMS", "absolute": ""}

# In inches: how large the image can be, and the room for what stands round it
WIDEST, TALLEST = 5.0, 8.0
LEFT, RIGHT, UNDER = 1.0, 1.25, 0.65
LETTER, TITLE_LINE = 0.1, 0.2  # of the title

FEWER = (16, 35, 52, 86)  # colours, in place of the 256 of a colormap


class CannotWrite(Exception):
    """No script draws what is shown; its text says why, and what to do."""


def why_no_script(pane):
    """Why no script can draw what ``pane``, which has drawn its image, shows;
    "" if one can. By what is on the screen: no file is opened."""
    try:
        _look_at(pane)
        _Script(pane).write_overlays()
    except CannotWrite as why:
        return str(why)
    return ""


def image_in(path):
    """Of the FITS file ``path``: (the number of the HDU with the image, its
    header). None of a CASA image. (For a thread: a disk may be slow.)"""
    if not is_fits(path):
        return None
    from astropy.io import fits

    with fits.open(path) as file:
        number = _image_hdu_index(file) or 0
        return number, file[number].header.copy()


def python_script(pane, found):
    """The script that draws what ``pane`` shows, with what ``image_in``
    ``found`` in its file. Raises CannotWrite."""
    from matplotlib.figure import Figure

    _look_at(pane)
    drawing = draw_pane(pane, Figure(), theme_manager.is_dark, Shown(regions=True))
    script = _Script(drawing, found)
    # Which numbers and names have room, and where, is for the size of its figure
    size, place, _title = script.figure_size()
    drawing.figure.set_size_inches(size)
    script.axes.set_position(place)
    write_region_names(drawing)
    return script.text()


def _look_at(pane):
    """Raise CannotWrite if ``pane`` shows more than the image of one file."""
    frame, _unit = pane.converted_to()
    if pane._is_remote_mode:
        raise CannotWrite("The image is on a server, where a script cannot read it: open a copy on this computer")
    if pane.compared is not None:
        raise CannotWrite(ITSELF_NEEDED)
    if pane.shown_composite() is not None:
        raise CannotWrite(f"A script cannot draw a composite: {menu_path('this image alone')} (C) first")
    if frame is not None:
        own = FRAMES[pane.native_view[0]]
        raise CannotWrite(f"A script cannot turn the image to {FRAMES[frame]}: show it in {own} first")
    if pane.radial_filter != "off":
        raise CannotWrite(f"A script cannot even out the fall-off with distance: switch that off first ({menu_path('even out')})")
    if pane.background_subtracted and pane.background_data() is not None:
        raise CannotWrite(f"A script cannot subtract the background: switch that off first ({menu_path('subtract background')})")
    if any(layer["source"] != "same" for layer, _style in _contours_on(pane)):
        raise CannotWrite("A script cannot draw the contours of another image: switch that layer off first")
    if pane._ruler_ends or pane._profile_cut:
        tool = "Ruler" if pane._ruler_ends else "Profile"
        raise CannotWrite(f"A script cannot draw a measured line: take the {tool}'s away first")
    if any(layer.shows() for layer in pane.series_layers):
        raise CannotWrite("A script cannot draw what the window Light curves and spectra has on the image: close that window first")


def _contours_on(drawing):
    """The contours on the image: (their layer, how ax.contour drew them)."""
    return drawing.contours_drawn if drawing.show_contours_checkbox.isChecked() else ()


# ------------------------------------------------------------ words of Python
def _n(value):
    """A number."""
    text = f"{float(value):.9g}"
    return "0" if text == "-0" else text


def _t(text):
    """A text in quotation marks."""
    return json.dumps(text, ensure_ascii=False) if text.isprintable() else repr(text)


def _words(text):
    """A text of the figure, which may have TeX in it."""
    return _t(drawable(text))


def _list(values, of=_n):
    return f"[{', '.join(of(value) for value in values)}]"


def _colour_of(artist, colour):
    """A colour of ``artist``, by its name if that is black or white."""
    red, green, blue, opaque = to_rgba(colour)
    # (how opaque it is, is said of the artist, or else belongs to the colour)
    code = to_hex((red, green, blue, opaque), keep_alpha=artist.get_alpha() is None and opaque < 1)
    return {"#ffffff": "white", "#000000": "black"}.get(code, code)


def _opaque(artist):
    """The alpha of ``artist``, None where it goes without saying."""
    alpha = artist.get_alpha()
    return None if alpha == 1 else alpha


def _given(**settings):
    """Settings as they stand in a call, those that are None left out."""
    said = []
    for name, value in settings.items():
        if isinstance(value, str):
            said.append(f"{name}={_t(value)}")
        elif isinstance(value, (int, float, np.number)) and not isinstance(value, bool):
            said.append(f"{name}={_n(value)}")
        elif value is not None:
            said.append(f"{name}={value!r}")
    return ", ".join(said)


def _nth(step):
    return {2: "2nd", 3: "3rd"}.get(step, f"{step}th")


def _in_lines(title, letters):
    """``title`` broken between its facts, into lines of about ``letters``."""
    lines = []
    for fact in title.split(" · "):
        if lines and len(lines[-1]) + len(fact) + 3 <= letters:
            lines[-1] += f" · {fact}"
        else:
            lines.append(fact)
    return "\n".join(lines)


class _Script:
    """The script of a ``drawing`` (a pane, or its stand-in drawn alone), whose
    file image_in ``found`` the image in."""

    def __init__(self, drawing, found=None):
        self.drawing, self.found = drawing, found
        self.axes = drawing.image_plot.axes
        self.lines = []
        self._from = defaultdict(set)  # what is imported from a module
        self._halos = {}  # what they look like -> what the script calls them

    def add(self, *lines):
        self.lines += lines

    def use(self, module, *names):
        self._from[module].update(names)

    def text(self):
        self.names = self._products()
        projection = self._projection()
        sky, self.lines = self.lines, []
        self._read("header" in projection)
        self.add(*sky)
        colours = self._colours()
        self._start_figure(projection, colours)
        self.write_overlays()
        self._write_contours()
        self.add("", 'plt.show()  # or: fig.savefig("figure.pdf")')

        # (on one line, whatever the file is called: it goes into a comment)
        title = " ".join((self.axes.get_title().strip() or self.drawing.shown_name()).split())
        needs = "astropy and Matplotlib" if self.found else "astropy, Matplotlib and casatools (it reads a CASA image)"
        imports = ["import matplotlib.pyplot as plt"]
        if any("np." in line for line in self.lines):
            imports.append("import numpy as np")
        imports += [f"from {module} import {', '.join(sorted(names))}" for module, names in sorted(self._from.items())]
        return "\n".join(
            [f"# {title}", f"# as SolarViewer {__version__} shows it. Needs {needs}.", *imports, *self.lines, ""]
        )

    # ------------------------------------------------------- the image's values
    def _product(self, stokes, threshold, box):
        """What tells a product from another: one that is no ratio has neither
        a threshold nor a box for its noise."""
        stokes = "Vfrac" if stokes == "V/I" else stokes
        return (stokes, float(threshold), tuple(box)) if uses_rms(stokes) else (stokes, None, None)

    def _product_of(self, layer):
        box = self.drawing._layer_rms_box(layer, layer["loaded_path"])
        return self._product(layer["stokes"], layer.get("threshold", 5.0), box)

    def _products(self):
        """What is drawn, the image first and then other products with contours
        on it, by what the script calls it: product -> name."""
        drawing = self.drawing
        shown = self._product(
            drawing.stokes_combo.currentText(), drawing._loaded_threshold, drawing.current_rms_box
        )
        products = list(dict.fromkeys([shown, *(self._product_of(layer) for layer, _style in _contours_on(drawing))]))
        if len(products) == 1:
            return {shown: "image"}
        names = {}
        for product in products:
            alone = planes_needed(product[0]) == (product[0],)  # (it is one of the planes read)
            names[product] = product[0].lower() if alone else "image" if product == shown else f"other{len(names)}"
        return names

    def _read(self, with_header):
        """The planes, read from the file, and what is made of them."""
        drawing, path = self.drawing, self.drawing.source_path()
        step = getattr(drawing, "_downsample", 1) or 1  # (a lower resolution)
        self.add("", f"path = {_t(os.path.abspath(path))}", "")
        labels, plane = self._open_fits(step, with_header) if self.found else self._open_casa(path, step)
        factor, unit = "", drawing.converted_to()[1]
        if unit is not None:
            self.add(f"factor = {_n(drawing._factor)}  # {'Jy/beam to K' if unit == 'k' else 'K to Jy/beam'}")
            factor = "factor * "
        # What is to be known of all the planes read
        of_all = [f"plane {drawing.plane + 1} of {drawing.plane_count}"] if drawing.plane_count > 1 else []
        of_all += [f"every {_nth(step)} pixel"] if step > 1 else []

        needed = list(dict.fromkeys(label for product in self.names for label in planes_needed(product[0])))
        for label in needed:
            known = [f"Stokes {label}" if len(label) == 1 else label] if labels else []
            if labels is None or label in labels:
                read = plane(plane_index(labels, label))
            else:
                pair, combine = _correlation_pairs(label, labels)[0]
                one, other = (plane(labels.index(part)) for part in pair)
                read = f"({one} {'+' if combine(1, 1) else '-'} {other}) / 2"  # (a mean, or half a difference)
                known.append(f"from {pair[0]} and {pair[1]}")
            name = self.names.get((label, None, None)) or label.lower()
            note = f"  # {', '.join(known + of_all)}" if known + of_all else ""
            self.add(f"{name} = {factor}{read}{note}")
        if not self.found:
            self.add("reader.close()")
        for product, name in self.names.items():
            if planes_needed(product[0]) != (product[0],):
                self._work_out(name, *product)

    def _open_fits(self, step, with_header):
        """Read the FITS file. Returns the labels of its Stokes planes, and
        what gives one of them by its number."""
        number, header = self.found
        if sky_axes_first(header) is not header:
            raise CannotWrite("A script cannot draw an image whose first two axes are not those of the sky")
        sizes, stokes_axis = [header[f"NAXIS{axis}"] for axis in range(1, header["NAXIS"] + 1)], fits_stokes_axis(header)
        others = [axis for axis in range(3, len(sizes) + 1) if axis != stokes_axis]
        place = dict(zip(others, place_of(self.drawing.plane, [sizes[axis - 1] for axis in others])))
        pixels = [f"::{step}"] * (2 if step > 1 else 0)

        def plane(stokes):
            place[stokes_axis] = stokes
            # (the axes of an array are those of the file the other way round)
            index = [str(place[axis]) for axis in range(len(sizes), 2, -1)] + pixels
            return f"data[{', '.join(index)}]" if index else "data"

        self.use("astropy.io", "fits")
        source = f"path, {number}" if number else "path"
        self.add(f"data, header = fits.getdata({source}, header=True)" if with_header else f"data = fits.getdata({source})")
        return fits_stokes_labels(header), plane

    def _open_casa(self, path, step):
        """The same of a CASA image."""
        info = casa_info(path)
        axes, sizes = [str(name) for name in info.summary["axisnames"]], [int(size) for size in info.summary["shape"]]
        sky, stokes_axis = sky_axes(axes), axes.index("Stokes") if "Stokes" in axes else None
        others = [axis for axis in range(len(sizes)) if axis not in (*sky, stokes_axis)]
        place = dict(zip(others, place_of(self.drawing.plane, [sizes[axis] for axis in others])))

        def plane(stokes):
            place[stokes_axis] = stokes
            low = [0 if axis in sky else place[axis] for axis in range(len(sizes))]
            high = [size - 1 if axis in sky else place[axis] for axis, size in enumerate(sizes)]
            every = f", {[step if axis in sky else 1 for axis in range(len(sizes))]}" if step > 1 else ""
            part = f"{low}, {high}{every}, dropdeg=True"
            read = f"reader.getchunk({part})"
            if info.summary["hasmask"]:  # (what it leaves out is blank)
                read = f"np.where(reader.getchunk({part}, getmask=True), {read}, np.nan)"
            return f"{read}.T" if sky[0] < sky[1] else read

        self.use("casatools", "image as casa_image")
        self.add("reader = casa_image()", "reader.open(path)")
        return casa_stokes_labels(info.coordsys()) if stokes_axis is not None else None, plane

    def _work_out(self, name, stokes, threshold, box):
        """What a product is made of planes that are called i, q, u and v."""
        if stokes in ("L", "Lfrac"):
            self.add(f"{name if stokes == 'L' else 'p'} = np.sqrt(q**2 + u**2)  # linear polarization")
        if not uses_rms(stokes):
            return
        # A ratio, or an angle, is given only where there is something to measure
        x1, x2, y1, y2 = box
        self.add("", f"# {stokes}, where it is over {_n(threshold)} times the RMS in this box")
        self.add(f"box = np.s_[{y1}:{y2}, {x1}:{x2}]")
        if stokes == "PANG":
            self.add(
                f"{name} = 0.5 * np.degrees(np.arctan2(u, q))",
                "noise = np.sqrt(np.nanmean(q[box] ** 2) + np.nanmean(u[box] ** 2))",
                f"{name}[np.sqrt(q**2 + u**2) < {_n(threshold)} * noise] = np.nan",
            )
        else:
            part, whole = RATIOS[stokes]
            self.add(
                f"noise = np.sqrt(np.nanmean({part}[box] ** 2))",
                f"{name} = np.where(np.abs({part}) < {_n(threshold)} * noise, np.nan, {part}) / {whole}",
            )
        self._only_near_the_sun(name)

    def _only_near_the_sun(self, name):
        drawing = self.drawing
        radius = drawing._loaded_sun_limit if name == "image" else drawing.sun_limit()
        if not radius or drawing.current_wcs is None:
            return
        shape = drawing.current_image_data.shape
        header = drawing._cached_fits_header if drawing._cached_fits_flag else header_of_record(drawing._cached_csys_record)
        x, y = sun_pixel(drawing.current_wcs, shape, header) or (shape[0] / 2, shape[1] / 2)
        steps = pixel_steps(drawing.current_wcs) * 60
        (along_x, both), (_, along_y) = steps.T @ steps
        away = f"{_n(along_x)} * x**2 + {_n(along_y)} * y**2"
        if abs(both) > 1e-9 * (along_x + along_y):
            away += f" + {_n(2 * both)} * x * y"
        self.add(
            f"# and within {_n(radius)} arcmin of the Sun's centre",
            f"y, x = np.indices({name}.shape)",
            f"x, y = x - {_n(x)}, y - {_n(y)}",
            f"{name}[{away} > {_n(radius)}**2] = np.nan",
        )

    # ------------------------------------------- the axes, the names, the colours
    def _projection(self):
        """What the axes are made with, to have the sky where the pane has it."""
        shown = getattr(self.axes, "wcs", None)
        if shown is None:
            return ""
        from astropy.wcs import WCS

        self.use("astropy.wcs", "WCS")
        header = self.found and self.found[1]
        for text, read in (
            ("WCS(header).celestial", lambda: WCS(header).celestial),
            ("WCS(header, naxis=2)", lambda: WCS(header, naxis=2)),
        ):
            if header and self._is_same_sky(read, shown):
                return f"projection={text}"
        wcs, turn = shown.wcs, shown.wcs.get_pc()
        self.add("", "sky = WCS(naxis=2)", f"sky.wcs.ctype = {_list(wcs.ctype, _t)}")
        if any(str(unit) for unit in wcs.cunit):
            self.add(f"sky.wcs.cunit = {_list([str(unit) for unit in wcs.cunit], _t)}")
        for name in ("crpix", "crval", "cdelt"):
            self.add(f"sky.wcs.{name} = {_list(getattr(wcs, name), lambda value: f'{value:.12g}')}")
        if not np.allclose(turn, np.eye(2), atol=1e-12):
            self.add(f"sky.wcs.pc = {_list(turn, lambda row: _list(row, lambda value: f'{value:.12g}'))}")
        return "projection=sky"

    def _is_same_sky(self, read, shown):
        """Whether the WCS that ``read`` gives has the sky where ``shown`` has
        it, to a hundredth of a pixel, all over the image."""
        x0, x1, y0, y1 = self.drawing.image_plot.get_extent()
        xs, ys = np.meshgrid(np.linspace(x0, x1, 5), np.linspace(y0, y1, 5))
        try:
            with np.errstate(all="ignore"), warnings.catch_warnings():
                warnings.simplefilter("ignore")
                sky = np.array(shown.pixel_to_world_values(xs, ys))
                off = np.array(read().world_to_pixel_values(*sky)) - (xs, ys)
        except Exception:  # (the header has no such axes)
            return False
        there = np.isfinite(sky).all(axis=0)
        return bool(there.any() and np.all(np.abs(off[:, there]) < 0.01))

    def figure_size(self):
        """The size of the figure in inches, the place of the image on it, and
        the title in the lines there is room for."""
        (x0, x1), (y0, y1) = self.axes.get_xlim(), self.axes.get_ylim()
        shape = abs((y1 - y0) / (x1 - x0))
        image = np.array([1, shape]) * min(WIDEST, TALLEST / shape)
        width = LEFT + image[0] + RIGHT
        title = _in_lines(self.axes.get_title().strip(), width / LETTER)
        size = np.array([width, UNDER + image[1] + TITLE_LINE * (2 + title.count("\n"))])
        return size, [*(np.array([LEFT, UNDER]) / size), *(image / size)], title

    def _start_figure(self, projection, colours):
        axes, name = self.axes, next(iter(self.names.values()))
        (x0, x1), (y0, y1) = axes.get_xlim(), axes.get_ylim()
        size, place, title = self.figure_size()
        self.add(
            "",
            f"fig = plt.figure(figsize=({', '.join(f'{side:.3g}' for side in size)}))",
            f"ax = fig.add_axes(({', '.join(f'{part:.3f}' for part in place)}){projection and f', {projection}'})",
            f'drawn = ax.imshow({name}, origin="lower", interpolation="nearest", {colours})',
            f"ax.set_xlim({_n(round(x0, 3))}, {_n(round(x1, 3))})  # (what is shown of it, in pixels)",
            f"ax.set_ylim({_n(round(y0, 3))}, {_n(round(y1, 3))})",
        )
        if title:
            self.add(f"ax.set_title({_words(title)})")
        if projection:
            self._write_sky_axes()
        else:
            self.add(f"ax.set_xlabel({_words(axes.get_xlabel())})", f"ax.set_ylabel({_words(axes.get_ylabel())})")
        if self.drawing.colorbar is not None:
            self._write_colorbar(self.drawing.colorbar, place[2] * size[0])

    def _write_sky_axes(self):
        """What the axes are called and how their numbers are written, by the
        axis as the pane has it: with a declination along the bottom, or no tick
        there, set_xlabel is not for the first one."""
        coords = list(self.axes.coords)
        self.add(
            f"for coord, name in zip(ax.coords, {_list([coord.get_axislabel() for coord in coords], _words)}):",
            "    coord.set_axislabel(name)",
        )
        if getattr(coords[0]._formatter_locator, "decimal", False):  # (plain numbers: the Sun's X and Y)
            self.use("astropy", "units")
            unit = coords[0].get_format_unit()
            self.add(f"    coord.set_format_unit(units.{unit}, decimal=True, show_decimal_unit=False)")
        self.add("    coord.set_ticklabel(exclude_overlapping=True)")
        if self.drawing.show_grid_checkbox.isChecked():
            style = self.drawing.grid_style
            look = _given(
                color=style.get("color", "white"), alpha=style.get("alpha", 0.5), linestyle=style.get("linestyle", "--")
            )
            self.add(f"ax.coords.grid({look})")

    def _write_colorbar(self, bar, wide):
        """The colorbar beside an image ``wide`` inches wide."""
        place = f"[{1 + 0.15 / wide:.2f}, 0, {0.2 / wide:.2f}, 1]"
        told = "" if self._is_linear() else f", ticks={_list(bar.get_ticks())}"
        label = self.drawing.plot_style().get("colorbar_label") or self.drawing.display_unit()
        if label.strip():
            told += f", label={_words(label)}"
        self.add(f"fig.colorbar(drawn, cax=ax.inset_axes({place}){told})")

    def _is_linear(self):
        """Whether the colours go evenly from the lowest value to the highest."""
        _vmin, _vmax, stretch, gamma = self.drawing._last_norm_params
        norm = self.drawing.image_plot.norm
        # (one that is to be equalized, but has no pixel in its range, is linear)
        return (
            stretch in ("linear", "zscale")
            or (stretch == "power" and gamma == 1)
            or (stretch == "histeq" and norm.even_ticks() is None)
        )

    def _colours(self):
        """The colormap and the stretch, as imshow is given them."""
        norm, (_vmin, _vmax, stretch, gamma) = self.drawing.image_plot.norm, self.drawing._last_norm_params
        cmap = self._colormap(self.drawing.image_plot.get_cmap())
        ends = _given(vmin=norm.vmin, vmax=norm.vmax)
        if self._is_linear():
            return f"cmap={cmap}, {ends}"
        if stretch in ("power", "sqrt"):
            self.use("matplotlib.colors", "PowerNorm")
            made = f"PowerNorm({_n(gamma if stretch == 'power' else 0.5)}, {ends}, clip=True)"
        elif stretch == "log":
            self.use("matplotlib.colors", "LogNorm")
            made = f"LogNorm({ends}, clip=True)"
        elif stretch == "arcsinh":
            self.use("astropy.visualization", "AsinhStretch", "ImageNormalize")
            made = f"ImageNormalize({ends}, stretch=AsinhStretch({_n(norm.linear_width)}), clip=False)"
        else:
            self._equalize(norm)
            made = "equalized"
        return f"cmap={cmap}, norm={made}"

    def _equalize(self, norm):
        """Histogram equalization, as HistEqNorm has it."""
        name, size = next(iter(self.names.values())), self.drawing.current_image_data.size
        step = int(np.ceil(np.sqrt(max(size / HistEqNorm.MAX_SAMPLES, 1))))
        some = f"[::{step}, ::{step}]" if step > 1 else ""
        self.use("matplotlib.colors", "FuncNorm")
        self.add(
            "",
            "# Histogram equalization: every colour goes to as many pixels",
            f"low, high = {_n(norm.vmin)}, {_n(norm.vmax)}",
            f"values = np.sort({name}{some}, axis=None)",
            "values = values[(values >= low) & (values <= high)]",
            f"shares = np.linspace(0, 1, {norm.n_bins + 1})",
            "steps, first = np.unique(values[np.round(shares * (values.size - 1)).astype(int)], return_index=True)",
            "shares = np.r_[0, np.add.reduceat(shares, first) / np.diff(first, append=shares.size), 1]",
            "steps = np.r_[np.nextafter(low, -np.inf), steps, np.nextafter(high, np.inf)]",
            "equalized = FuncNorm(",
            "    (lambda value: np.interp(value, steps, shares), lambda share: np.interp(share, shares, steps)),",
            "    vmin=steps[0], vmax=steps[-1],",
            ")",
        )

    def _colormap(self, cmap):
        """A colormap by its name, or written out if Matplotlib has it not."""
        if cmap.name in getattr(matplotlib.colormaps, "_builtin_cmaps", ()):
            return _t(cmap.name)
        steps, colours = np.arange(cmap.N), []
        for count in (*FEWER, cmap.N):  # as few of its colours as give the others to the eye
            colours = [to_hex(colour) for colour in cmap(np.round(np.linspace(0, cmap.N - 1, count)).astype(int))]
            if np.abs(LinearSegmentedColormap.from_list("", colours, cmap.N)(steps) - cmap(steps)).max() < 2.5 / 255:
                break
        name = "".join(letter if letter.isalnum() else "_" for letter in cmap.name)
        name = name if name.isidentifier() else f"_{name}"
        self.use("matplotlib.colors", "LinearSegmentedColormap")
        self.add("", f"# The colormap {cmap.name}, which is not one of Matplotlib's", 'colours = """')
        self.add(*(" ".join(colours[at : at + 12]) for at in range(0, len(colours), 12)), '"""')
        steps = f", {cmap.N}" if cmap.N != 256 else ""
        self.add(f"{name} = LinearSegmentedColormap.from_list({_t(cmap.name)}, colours.split(){steps})")
        return name

    # ------------------------------------------------------- over the image
    def write_overlays(self):
        """What is over the image, but for its contours: all of it, or
        CannotWrite."""
        axes = self.axes
        over = [
            artist
            for artist in (*axes.patches, *axes.lines, *axes.texts, *axes.artists, *axes.collections, *axes.images)
            if artist is not self.drawing.image_plot
            and artist.get_visible()
            and not getattr(artist, "_own_contour", False)
            and not type(artist).__module__.startswith("astropy.")  # (the axes' own)
        ]
        for kind, what in OVERLAYS.items():
            if any(isinstance(artist, kind) for artist in over):
                raise CannotWrite(f"A script cannot draw {what}")
        parts = defaultdict(list)  # the lines that draw each part
        for artist in over:
            what = (
                "The solar disk" if getattr(artist, "_solar_disk", False)
                else "Annotations" if getattr(artist, "_annotation", None) is not None
                else "Regions" if getattr(artist, "_region", False)
                else "The beam" if isinstance(artist, Ellipse)
                else None
            )
            line = what and self._line_of(artist)
            if not line:
                raise CannotWrite("A script cannot draw all that is over the image")
            parts[what].append(line)
        for what, lines in parts.items():
            self.add("", f"# {what}", *lines)

    def _line_of(self, artist):
        """The line of the script that draws ``artist``, None if there is none
        for what it is."""
        if isinstance(artist, Annotation):
            return self._line_of_arrow(artist)
        if Artist.get_transform(artist) != self.axes.transData:
            return None
        if type(artist) is Text:
            return self._line_of_text(artist)
        if type(artist) is Line2D:
            xs, ys = (_list(values) for values in artist.get_data())
            return f"ax.plot({xs}, {ys}, {self._stroke(artist, artist.get_color(), 'color')})"
        if type(artist) not in (Circle, Ellipse, Rectangle):
            return None
        kind = type(artist).__name__
        self.use("matplotlib.patches", kind)
        if kind == "Rectangle":
            (x, y), size = artist.get_xy(), (artist.get_width(), artist.get_height())
        else:
            (x, y), size = artist.center, (artist.get_radius(),) if kind == "Circle" else (artist.width, artist.height)
        size = ", ".join(_n(side) for side in size)
        turned = _given(angle=artist.angle) + ", " if kind != "Circle" and artist.angle else ""
        filled = _given(facecolor=_colour_of(artist, artist.get_facecolor())) if artist.get_fill() else "fill=False"
        stroke, (defined, halo) = self._stroke(artist, artist.get_edgecolor(), "edgecolor"), self._halo_of(artist)
        return f"{defined}ax.add_patch({kind}(({_n(x)}, {_n(y)}), {size}, {turned}{filled}, {stroke}{halo}))"

    def _halo_of(self, artist):
        """The dark or light line under ``artist`` (tools.preview.halo): the
        line that defines it, before it is used first, and what is said of it."""
        strokes = [effect for effect in artist.get_path_effects() if isinstance(effect, withStroke)]
        if not strokes:
            return "", ""
        look, defined = f"[withStroke({_given(**strokes[0]._gc)})]", ""
        if look not in self._halos:
            self.use("matplotlib.patheffects", "withStroke")
            self._halos[look] = "halo" if not self._halos else f"halo{len(self._halos) + 1}"
            defined = f"{self._halos[look]} = {look}\n"
        return defined, f", path_effects={self._halos[look]}"

    @staticmethod
    def _stroke(artist, colour, called):
        style = artist.get_linestyle()
        return _given(
            **{called: _colour_of(artist, colour)},
            linewidth=artist.get_linewidth(),
            linestyle=None if style in ("-", "solid") else style,
            alpha=_opaque(artist),
        )

    def _line_of_arrow(self, artist):
        if artist.get_text() or not artist.arrowprops or (artist.xycoords, artist.anncoords) != ("data", "data"):
            return None
        (x1, y1), (x2, y2) = artist.xyann, artist.xy
        look = _given(alpha=_opaque(artist), annotation_clip=False)
        arrow = f'ax.annotate("", ({_n(x2)}, {_n(y2)}), ({_n(x1)}, {_n(y1)}), arrowprops=dict({_given(**artist.arrowprops)}), {look})'
        defined, halo = self._halo_of(artist.arrow_patch)
        return f"{defined}{arrow}.arrow_patch.set(clip_box=ax.bbox{halo})"

    def _line_of_text(self, artist):
        x, y = artist.get_position()
        usual = {"va": "baseline", "ha": "left", "fontweight": "normal", "fontstyle": "normal"}
        look = {
            "va": artist.get_verticalalignment(),
            "ha": artist.get_horizontalalignment(),
            "fontweight": artist.get_fontweight(),
            "fontstyle": artist.get_fontstyle(),
        }
        told = _given(
            color=_colour_of(artist, artist.get_color()),
            fontsize=artist.get_fontsize(),
            **{name: value for name, value in look.items() if value != usual[name]},
            alpha=_opaque(artist),
            parse_math=None if artist.get_parse_math() or "$" not in artist.get_text() else False,
        )
        ground = artist.get_bbox_patch()
        if ground is not None:
            face = _given(facecolor=_colour_of(ground, ground.get_facecolor()), alpha=ground.get_alpha())
            told += f', bbox=dict(boxstyle="round,pad=0.3", {face})'
        if artist.get_clip_on():
            told += ", clip_on=True, clip_box=ax.bbox"
        defined, halo = self._halo_of(artist)
        return f"{defined}ax.text({_n(x)}, {_n(y)}, {_words(artist.get_text())}, {told}{halo})"

    def _write_contours(self):
        """The contours of the image itself, and their legend."""
        drawn = _contours_on(self.drawing)
        for layer, style in drawn:
            low, high = np.nanmin(layer["contour_data"]), np.nanmax(layer["contour_data"])
            levels = [level for level in style["levels"] if low < level < high]
            if not levels:
                continue
            asked = layer["pos_levels"] if levels[-1] > 0 else [-abs(level) for level in layer["neg_levels"]]
            self.add("", f"# Contours at {', '.join(_n(level) for level in asked)}{LEVELS[layer['level_type']]}")
            data, step = self.names[self._product_of(layer)], self.drawing._contour_ds_factor
            if step > 1:
                size = ", ".join(f"np.arange(0, {along}, {step})" for along in layer["contour_data"].shape)
                data = f"{size}, {data}[::{step}, ::{step}]"
            look = _given(colors=style["colors"], linewidths=style["linewidths"], linestyles=style["linestyles"])
            text = f"ax.contour({data}, levels={_list(levels)}, {look})"
            self.add(f'ax.clabel({text}, fontsize=8, fmt="%.2g")' if layer.get("show_labels") else text)
        legend = self.axes.get_legend()
        if drawn and legend is not None:
            self._write_legend(legend)

    def _write_legend(self, legend):
        self.use("matplotlib.lines", "Line2D")
        self.add("lines = [")
        for line, text in zip(legend.get_lines(), legend.get_texts()):
            self.add(f"    Line2D([], [], {self._stroke(line, line.get_color(), 'color')}, {_given(label=drawable(text.get_text()))}),")
        options, frame = self.drawing.contour_options, legend.get_frame()
        look = _given(
            loc=options.get("legend_loc", "upper right"),
            fontsize=options.get("legend_fontsize", 8),
            framealpha=frame.get_alpha(),
            facecolor=_colour_of(frame, frame.get_facecolor()),
            labelcolor=_colour_of(frame, legend.get_texts()[0].get_color()),
        )
        self.add("]", f"ax.legend(handles=lines, {look})")
