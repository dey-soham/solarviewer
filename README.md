<h1 align="center">🌞 SolarViewer</h1>

<p align="center">
  <strong>A comprehensive Python toolkit for visualizing and analyzing solar radio images</strong>
</p>

<p align="center">
  <a href="https://www.python.org/downloads/"><img src="https://img.shields.io/badge/python-3.10%2B-blue?logo=python&logoColor=white" alt="Python 3.10+"></a>
  <a href="https://pypi.org/project/solarviewer/"><img src="https://img.shields.io/pypi/v/solarviewer?color=blue&logo=pypi&logoColor=white" alt="PyPI version"></a>
  <a href="https://opensource.org/licenses/MIT"><img src="https://img.shields.io/badge/license-MIT-green.svg" alt="License: MIT"></a>
  <a href="https://github.com/dey-soham/solarviewer"><img src="https://img.shields.io/github/stars/dey-soham/solarviewer?style=social" alt="GitHub stars"></a>
</p>

<p align="center">
  <a href="#-features">Features</a> •
  <a href="#-installation">Installation</a> •
  <a href="#-quick-start">Quick Start</a> •
  <a href="#-command-line-interface">CLI</a> •
  <a href="#-documentation">Documentation</a> •
  <a href="#-contributing">Contributing</a>
</p>

---

## ✨ Features

**SolarViewer** is a desktop application for people who image the Sun at radio wavelengths. It opens FITS and CASA images, puts radio and EUV images of one moment together, measures sources through hundreds of images, and makes the figures and videos.

<p align="center">
  <img src="https://raw.githubusercontent.com/dey-soham/solarviewer/master/resources/main_window.png" width="860"
       alt="The main window with a composite image: a radio burst at eight frequencies, each in a colour of its own, over the quiet Sun">
</p>

New to it? **Try an example** on the start page makes a burst for you to practise on, and **Help > First steps** shows the window on your own image. **Ctrl+K** finds any command by its name or by what you would call it.

### 📊 Looking

- **Composite images** — Two to eight frequencies in one picture, a colour each; radio over an EUV image with the noise transparent; an EUV disk inside a coronagraph image; three channels or three times as red, green and blue; Stokes I with V coloured by its sign. Or the contours of every frequency, in the same colours
- **Through a folder of images** — A strip under the image with the light curve along it: click, drag or play; it follows a folder that is still being written
- **All images** — A whole folder as small pictures, by time and frequency; those you select open side by side, or become a figure, a video or a composite
- **Side by side** — Up to six images, linked in zoom, pointer, time, range and regions
- **Differences and cubes** — The image minus the one before, minus the first, or divided by it; every channel or time plane of a cube
- **Polarization** — I, Q, U, V, L, Lfrac, Vfrac, Q/I, U/I, U/V and the polarization angle, from the planes' labels
- **Solar XY and K** — One click each, as views of the open file; also for whole folders
- **On the picture** — Beam, solar disk with plasma levels, solar grid, coordinate grid, scale bar and compass; contours of up to ten other images, placed on the sky whatever their coordinates and observer
- **Colormaps and stretches** — Linear, square root, log, arcsinh, power, histogram equalization and ZScale; the looks of AIA, HMI, EIT, LASCO, IRIS, SUVI and STEREO; for coronagraph images the fall-off with distance evened out

### 📏 Measuring

- **Regions** — Statistics, histogram and flux density of rectangles and ellipses, turned ones too, each with its name and all of them in a table; region files of CASA and DS9 in and out
- **Light curves and spectra** — Through all images of a folder: light curves, spectra, the dynamic spectrum of a region, time–distance maps with speeds, and the position of a source
- **Fit a source** — A 2D Gaussian, with its size without the blur of the beam (deconvolved) too
- **Ruler and profile** — Distances, and cuts saved as CSV with pixel and sky positions
- **Solar radio calculator** — Plasma frequency, density, height and speed of a drift

<p align="center">
  <img src="https://raw.githubusercontent.com/dey-soham/solarviewer/master/resources/light_curves.png" width="720"
       alt="Light curves and spectra: the burst at the eight frequencies, the lower ones later">
</p>

<sub>Both pictures show simulated images (`python resources/pictures.py` draws them).</sub>

### 🖼️ Figures and Videos

- **Save figure** — With a preview, at the width of a column, a page or a slide, as PDF, PNG, SVG or TIFF; copy the picture, or copy it as a Python script
- **Annotations** — Text, arrows, shapes and solar-radius circles, put on the image with the mouse
- **Save video** — MP4, WebM, AVI, GIF or PNG frames from a folder here or on a server, of composites too, with all that is on the picture and with light curves; what the preview shows is what is written

### 🌐 Data

- **Servers** — Browse, open and step through images on servers over SSH, each fetched once and kept on this computer; follows `~/.ssh/config` (aliases, keys, gateways) and asks for two-factor codes
- **Images of the Sun (Helioviewer)** — SDO, SOHO, STEREO, Solar Orbiter and more, and OVRO-LWA's daily movie, around the time of your image: played, as differences, one over another, saved as MP4, GIF and PNG, and the image's FITS in the viewer, in a new tab, beside your image or as contours
- **Solar images from the archives** — SDO (AIA, HMI), IRIS, SOHO (EIT, LASCO, MDI), GOES SUVI and STEREO, prepared for the viewer (north up, one image per file, counts per second or calibrated units; LASCO is calibrated to mean solar brightness as NRL level 1 with NRL's monthly background in a second HDU, see `solar_radio_image_viewer/solar_data_downloader/LASCO_CALIBRATION.md`; STEREO COR1 and COR2 polarizer triplets likewise as SECCHI level 1 with the team's monthly background, see `solar_radio_image_viewer/solar_data_downloader/SECCHI_CALIBRATION.md`)
- **Dynamic spectra from the archives** — As FITS: RSTN spectrographs, e-CALLISTO stations, OVRO-LWA (only the time range asked for is read from its daily file) and the receivers of Wind/WAVES, STEREO/WAVES, Parker Solar Probe/FIELDS and Solar Orbiter/RPW (from NASA's SPDF, in the files' own units)
- **Solar activity** — The flares, radio bursts, CMEs and active regions of a day along one time band, with images, dynamic spectra and the GOES X-ray light curve

### 🔧 Radio Tools

- **Dynamic spectrum viewer** — RFI flagging, masks, background, profiles, drift rates, figures; linear or logarithmic frequency axis; a line shows where the image on screen is in time and frequency: drag it to go through the images
- **Dynamic spectra from Measurement Sets** — FITS and a plot, from one Measurement Set per subband or a single one with many channels, on this computer or on an SSH server, directly or as a Slurm job. The window says beforehand what you will get and about how long it takes, and shows the plot when it is done; a job on a server goes on when the window is closed. Only the computer that runs it needs python-casacore
- **Calibration tables** — The gains of CASA's bandpass and self-calibration tables, and crossphase files
- **Log files** — Read, search and follow the logs of the SIMPL pipeline, CASA and SolarViewer
- **Convert files, Move the Sun to its place** — Coordinates, units and formats, and the Sun put where it belongs, for one image or a whole folder

### 🧭 The Application

- **Sessions** — Save and reopen the whole workspace; after a crash, SolarViewer offers it back
- **Find a command** (Ctrl+K) — Any command, setting, colormap, tab or image, by its name, an everyday word, or what it was called before
- **Dark and light theme**, a list of all keys (F1), and commands that say why they cannot act

---

## 📦 Installation

**💡** Facing issues? See the [Troubleshooting Guide](INSTALLATION.md#troubleshooting).


### Prerequisites

- Python 3.10 or higher
- pip package manager
- **CASA data folder**: CASA keeps the tables it computes with in `~/.casa/data`, a folder that has to exist. SolarViewer offers to make it when it is first started; or create it yourself:
  ```bash
  mkdir -p ~/.casa/data
  ```
  CASA fills this folder with about 870 MB of measures data the first time it is imported.
- **Linux desktop libraries**: Qt needs a few system libraries that pip cannot install. On Ubuntu/Debian the one most often missing is `libxcb-xinerama0`:
  ```bash
  sudo apt install libxcb-xinerama0
  ```
  Without it, SolarViewer aborts at startup with `Could not load the Qt platform plugin "xcb"`. See the [Qt xcb error](INSTALLATION.md#troubleshooting) section for the full list and other distributions.

> **Note**: All Python dependencies are installed automatically via pip.

### Recommended: Virtual Environment

It is highly recommended to install SolarViewer in a virtual environment to avoid conflicts with system packages.

```bash
# Create a virtual environment
python3 -m venv ~/.sv

# Using uv
# uv venv ~/.sv -p 3.13

# Using conda
# conda create -p ~/.sv python=3.13

# On a Mac, use Python 3.12 in any of these (see "Apple Silicon Macs" below)
```

```bash
# Activate the environment
source ~/.sv/bin/activate

# Using conda:
# conda activate ~/.sv
```

Once the virtual environment is active, proceed with the installation below. 

**💡** After `sv --install` (see Desktop Integration below), SolarViewer starts from the desktop's menu, without activating the environment first.

### Install from PyPI

```bash
pip install solarviewer

# Using uv
# uv pip install solarviewer
```

### Apple Silicon Macs

Use **Python 3.12**: CASA publishes its Apple Silicon builds for Python 3.12 (macOS 14 or newer), and for 3.13 only on macOS 15 or newer.

```bash
uv venv ~/.sv -p 3.12 && source ~/.sv/bin/activate
uv pip install solarviewer
```

`python-casacore` is not installed on macOS (it would have to be compiled there). Only calibration tables, and dynamic spectra from Measurement Sets with *Run on: This computer*, need it; to use them, take it from conda-forge. See [INSTALLATION.md](INSTALLATION.md#macos-apple-silicon).

### Install from Source

```bash
git clone https://github.com/dey-soham/solarviewer.git
cd solarviewer
pip install -e .
```

For development, install the formatting and lint tools as well:

```bash
pip install -e ".[dev]"
```

### Ubuntu 24.04: Use casatools 6.7.5.18

`casatools` 6.7.6.14 needs OpenSSL 3.2 or newer, but Ubuntu 24.04 ships OpenSSL 3.0, so it does not load: SolarViewer then shows FITS images without coordinates, and CASA images not at all. After installing, switch to the previous release:


```bash
pip install "casatools==6.7.5.18" "casatasks==6.7.5.18"
```

### Desktop Integration

After installation, you can create a desktop entry and icon (Linux) or an application bundle (macOS) to launch SolarViewer from your application menu:

```bash
# Install desktop shortcuts and icons
solarviewer --install
# or
sv --install
```

To remove the desktop integration later:

```bash
solarviewer --uninstall
```
 
#### 💡 Optimal CASA Configuration
 
To prevent CASA from auto-updating and to disable telemetry, we recommend adding these configurations:

> **Note**: Add these only after `~/.casa/data` has been populated. With auto-updates off and an empty folder, CASA fails with `measures data is not available`.
 
<details>
<summary>Click to view recommended settings</summary>
 
**`~/.casa/config.py`**
```python
datapath=["~/.casa/data"]
measurespath="~/.casa/data"
measures_auto_update=False
data_auto_update=False
nologfile=True
telemetry_enabled = False
crashreporter_enabled = False
```
 
**`~/.casa/casainit.py`**
```python
# CASA Initialization script to bypass updates
try:
    from casatasks.private.testmodes import bypass_casa_updates
    bypass_casa_updates(True)
    print("CASA auto-updates have been disabled via casainit.py")
except:
    pass
```
 
**`~/.casarc`**
```
logfile: /dev/null
EnableTelemetry: False
```
 
</details>
 
### Dependencies

<details>
<summary>View core dependencies</summary>

| Package | Version | Purpose |
|---------|---------|---------|
| PyQt5 | ≥5.15.0 | GUI framework |
| matplotlib | ≥3.10.0 | Plotting and visualization |
| numpy | ≥1.20.0 | Numerical operations |
| astropy | ≥5.0.0 | FITS handling, coordinates |
| scipy | ≥1.7.0 | Scientific computing |
| sunpy | ≥5.0.0 | Solar physics tools |
| casatools | ≥6.4.0 (6.7.5.18 on Ubuntu 24.04) | CASA image support |
| casatasks | ≥6.4.0 (6.7.5.18 on Ubuntu 24.04) | CASA tasks |

</details>

---

## 🚀 Quick Start

### Launch SolarViewer

```bash
solarviewer
# or
sv

# Open images, a folder of images, a saved session
solarviewer sun_1.fits sun_2.fits
solarviewer observations/2023-03-10/
solarviewer burst.svsession
```

### Its Other Windows

Each opens from the menus, or by a command of its own (`--help` says what it takes):

```bash
viewds spectrum.fits                  # Dynamic spectrum viewer
createds *.ms                         # Dynamic spectra from Measurement Sets
viewsolaractivity 2023-03-10          # Solar activity of a day
heliobrowser 2023-03-10T13:25         # Images of SDO, SOHO and others around a time (UTC)
viewcaltable bandpass.cal             # Calibration tables
viewlogs pipeline.log                 # Log files
```

Solar images can be downloaded in a terminal, too: `python -m solar_radio_image_viewer.solar_data_downloader` asks for what it needs, `--help` lists its options.

---

## 💻 Command Line Interface

### Command Line Interface (`solarviewer` / `sv`)

```bash
solarviewer [OPTIONS] [PATH ...]

A path is an image (FITS or CASA), a dynamic spectrum, a saved session, or a
folder of images, which opens at its first one. Several images open a tab each.

Options:
  -f, --fast        Read large images at a lower resolution: they open sooner
  --theme THEME     dark or light (otherwise the theme last used); --light is short for --theme light
  --install         Install desktop integration
  --uninstall       Uninstall desktop integration
  -v, --version     Show version and exit
  -h, --help        Show help message
```

---

## 📚 Documentation

### The Window

```
 File  Edit  View  Image  Measure  Time  Combine  Tools  Help            Find a command  Ctrl+K
 Open…   13:26:41 UTC · 110.74 MHz    Stokes I   Jy/beam | K   RA/Dec | Solar XY   Combine   Save
 ┌───────────┬──────────────────────────────────────────────┬──────────────────────────────────┐
 │ Move      │                                              │ Display  Measure  Time  Info     │
 │ Region    │                                              │                                  │
 │ Ruler     │                 the image                    │ how it is drawn, what is         │
 │ Profile   │                                              │ measured on it, how you go       │
 │ Annotate  │                                              │ through the others, and what     │
 │ ───────── │                                              │ its header says                  │
 │ Whole     ├──────────────────────────────────────────────┤                                  │
 │ The Sun   │  ▷   the light curve of the folder           │                                  │
 └───────────┴──────────────────────────────────────────────┴──────────────────────────────────┘
```

- **At the top**: what is shown, and what it can be shown as. **Combine** puts several images into one picture, side by side, or takes one from the other.
- **At the left**: what the mouse does on the image, and the zoom.
- **Under the image**: every image of the folder in time. It is there as soon as there is more than one.
- **At the right**: the pages with everything that belongs to the image. **I** puts them away for more room.

<details>
<summary><b>How to do what, and the keys</b></summary>

#### Opening and Saving
- **Open…** (Ctrl+O) — A FITS file (`.fits.gz` and `.fz` too), a CASA image, a dynamic spectrum, a region file or a session; **Open recent** has the last thirty, and the right button on one opens it in a new tab
- **Drag and drop** — FITS files, CASA images and folders, several at once; region files on the image; Measurement Sets on the window that makes dynamic spectra of them. A path copied elsewhere opens with Ctrl+V
- **Save figure…** (Ctrl+S), **Save image data**, **Save regions**, **Save video…** and **Save session…** — In the menu File. **Copy picture** (Ctrl+C), **Copy numbers** and **Copy as Python** are in the menu Edit

#### Going Through Images
- **[ and ]** — The image before and after ({ and } for the first and last); images written meanwhile are found
- **The strip under the image** — Click to go to a time, drag along it; Space plays and stops, Shift+drag marks a part to play
- **Alt+Up and Alt+Down** — The image of the same time at a higher or lower frequency
- **The arrow keys** — The same, while the whole image is shown: left and right in time, up and down in frequency. Zoomed in, they move the image
- **, and .** — The channel before and after, in a cube
- **All images** (O) — The folder as small pictures; a double-click goes to an image
- **Find an image…** (Ctrl+F) — By its name, its time or its number

#### Combining Images
- **Composite…** (C) — Choose what goes into one picture; then C shows the image alone, and the composite again
- **Two, three, four or six images side by side** — They follow each other's zoom and time, or not, as you like
- **Minus the image before** (D), **Minus the first image**, **Divided by the first image** — D also goes back to the image itself

#### Moving On the Image
- **Scroll or pinch** — Zoom about the pointer
- **Drag** — Move the image (with another tool: the middle button)
- **Right-drag** — Zoom to the box drawn
- **Double-click** — Closer (with Shift: further away)
- **Right-click** — What can be done at that spot, or with what is there
- **R, 1, + and -** — The whole image, 1° × 1°, zoom in, zoom out

#### The Look of the Image (page Display)
- **Colours** — Colormap, stretch and gamma; the looks of instruments are in the list of colormaps
- **Range** — Drag the ends of the histogram, type the two values, or take Full, 1–99% or 0.1–99.9%; **Same range for all images** gives a series one range, or the numbers you typed (Enter in one of the two holds what stands there)
- **On the picture** — Beam, solar disk, solar grid, coordinate grid, contours and scale bar, each with its settings beside its switch

#### Measuring (page Measure)
- **Region** (B) — A rectangle, or an ellipse with E. Its statistics, histogram and fit stand on the page; several regions stand in a table
- **Measure > Regions from a file…** and **File > Save regions** — Region files of CASA and DS9
- **Where the noise is measured…** — The box the noise is taken from
- **Light curves and spectra…** (Ctrl+Shift+T) — From all images of the folder, or all planes of a cube of times
- **Ruler** (L) and **Profile** (P) — A distance, a cut through the image; Esc gives up
- **Ctrl+Z and Ctrl+Shift+Z** — Undo and redo, for regions and annotations

</details>

### Coming From an Earlier Version

Version 2.0 has other menus and other words, and everything of before is still there. **Help > Where is it now?** takes the old name of a command and shows its new place, and so does **Ctrl+K**. All keys of before still work, but Space plays the images now. What changed is in the [release notes](RELEASE_NOTES.md).

---

## 🏗️ Project Structure

```
solarviewer/
├── solar_radio_image_viewer/
│   ├── main.py                 # Entry point
│   ├── viewer.py               # Main window and image pane (put together from the modules of core/)
│   ├── core/                   # The main window and its panes: the table of all commands and their
│   │                           #   places, header, rail, the pages at the right, loading, drawing,
│   │                           #   zoom, the strip in time, playing, differences, composites, panes
│   │                           #   side by side, sessions, exports, help
│   ├── tools/                  # On the image: regions and their statistics, ruler, profiles,
│   │                           #   fitting, annotations, Solar XY and K views, solar disk,
│   │                           #   solar grid and scale bar, solar events
│   ├── analysis/               # Light curves and spectra
│   ├── dialogs/                # The smaller windows and cards, a module each
│   ├── ui/                     # What all windows share: themes, icons, controls, cards, tables,
│   │                           #   work windows, messages and errors, histogram, strip, finder
│   ├── processing/             # Without Qt: pixels in and out, metadata, Stokes, noise, norms,
│   │                           #   planes, differences, series, composites, kelvin and flux maps,
│   │                           #   the example, CASA tasks in processes of their own
│   ├── coordinates/            # Solar XY, where the Sun and the observer are, moving the Sun
│   ├── video/                  # Save video (reading, drawing, writing; its window in ui/)
│   ├── noaa_events/            # Solar activity
│   ├── solar_context/          # Flares, CMEs, active regions and spectra of a day
│   ├── solar_data_downloader/  # SDO, IRIS, SOHO, GOES SUVI, STEREO, and their calibration
│   ├── radio_data_downloader/  # Dynamic spectra from the archives
│   ├── remote/                 # Files on a server (SSH/SFTP)
│   ├── pipeline/               # Dynamic spectrum viewer, spectra from Measurement Sets, calibration
│   │                           #   tables and log files; each split into reading, drawing, saving
│   ├── helioviewer_*.py        # Images of the Sun (Helioviewer): window, catalogue, layers,
│   │                           #   playing, exports
│   ├── utils/                  # Networking, whole files, own processes, command line, updates
│   ├── tutorial.py             # Tutorial
│   ├── install_utils.py        # Desktop integration (install/uninstall)
│   ├── crash_handler.py        # Crash reports
│   ├── app_logging.py          # Log file (~/.solarviewer/logs/solarviewer.log)
│   ├── log_console.py          # Messages of SolarViewer
│   ├── version.py              # Version information
│   └── assets/                 # Fonts, icons and drawings, with their licences
├── resources/                  # Desktop integration, and the pictures of this page
├── pyproject.toml              # Packaging metadata + dev tool configuration
├── requirements.txt            # -e . (the dependencies are in pyproject.toml)
├── README.md
├── CONTRIBUTING.md             # Code layout and conventions
├── LICENSE
└── RELEASE_NOTES.md
```

---

## 🤝 Contributing

Contributions are welcome. Whether you're fixing bugs, adding features, or improving documentation, we appreciate your help. [CONTRIBUTING.md](CONTRIBUTING.md) explains how the code is organized and the conventions it follows.

1. Fork the repository
2. Create a feature branch (`git checkout -b feature/amazing-feature`)
3. Commit your changes (`git commit -m 'Add amazing feature'`)
4. Push to the branch (`git push origin feature/amazing-feature`)
5. Open a Pull Request

---

## 📄 License

This project is licensed under the **MIT License** — see the [LICENSE](LICENSE) file for details.

---

## 🙏 Acknowledgments

This project builds on the excellent work of the solar physics and radio astronomy communities:

### Core Libraries
- [**SunPy**](https://sunpy.org/) — Solar physics data analysis in Python
- [**Astropy**](https://www.astropy.org/) — Core astronomy library for FITS, coordinates, and units
- [**CASA**](https://casa.nrao.edu/) — Common Astronomy Software Applications for radio astronomy

### GUI & Visualization
- [**PyQt5**](https://www.riverbankcomputing.com/software/pyqt/) — Python bindings for Qt GUI framework
- [**Matplotlib**](https://matplotlib.org/) — Publication-quality plotting
- [**NumPy**](https://numpy.org/) — Fundamental package for scientific computing
- [**SciPy**](https://scipy.org/) — Scientific algorithms and mathematics
- [**Lucide**](https://lucide.dev/) — Icons
- [**Inter**](https://rsms.me/inter/) and [**Noto Emoji**](https://fonts.google.com/noto/specimen/Noto+Emoji) — Typefaces

### Data Sources & APIs
- [**Helioviewer**](https://helioviewer.org/) — NASA/ESA solar image browser and API
- [**SolarMonitor**](https://solarmonitor.org/) — Real-time solar activity monitoring
- [**NOAA SWPC**](https://www.spaceweather.gov/) — Space Weather Prediction Center solar event data
- [**SDO/AIA**](https://sdo.gsfc.nasa.gov/) — Solar Dynamics Observatory
- [**JSOC**](http://jsoc.stanford.edu/) — Joint Science Operations Center for SDO data
- [**VSO**](https://sdac.virtualsolar.org/) — Virtual Solar Observatory

### Community
- The solar physics group at the National Centre for Radio Astrophysics for feedback and testing
- Deepan Patra for designing app icon and logo
- Atul Mohan for contributing to the download codebase and providing helpful feedback

---

## 👨‍💻 Author

**Soham Dey** — [sohamd943@gmail.com](mailto:sohamd943@gmail.com) — [@dey-soham](https://github.com/dey-soham)

---

<p align="center">
  <sub>Built with ❤️ for solar physics research</sub>
</p>
