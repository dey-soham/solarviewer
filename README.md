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

### 📊 Images

- **Composite images** — Two to eight frequencies in one picture, a colour each; radio over an EUV image with the noise transparent; an EUV disk inside a coronagraph image; three channels or three times as red, green and blue; Stokes I with V coloured by its sign. Or the contours of every frequency, in the same colours
- **Timeline** — Play and scrub through a folder of images in a strip under the image, with the light curve along it; follow a folder that is still being written
- **Overview** — A whole folder as small pictures, by time and frequency; the images selected open side by side, or become a figure, a video or a composite
- **Cubes and differences** — Every channel or time plane of a cube; running, base and ratio difference images
- **Compare** — Up to six images side by side, linked in zoom, cursor, frame, range and regions
- **Stokes products** — I, Q, U, V, L, Lfrac, Vfrac, Q/I, U/I, U/V and the polarization angle, from the planes' labels
- **Solar XY and brightness temperature** — One click each, as views of the open file; also for whole folders
- **Contours** — Up to ten layers from other images, placed on the sky whatever their coordinates and observer
- **Overlays** — Solar disk, Sun grid, scale bar and compass, plasma levels, beam, coordinate grid
- **Colormaps and stretches** — Linear, square root, log, arcsinh, power, histogram equalization and ZScale, presets for AIA, HMI, EIT, LASCO, IRIS, SUVI and STEREO, radial filter for coronagraph images

### 📏 Measuring

- **Regions** — Statistics, histogram and flux density of rectangles and ellipses, turned ones too, each with its name and all of them in a table; region files of CASA and DS9 in and out
- **Time series** — Light curves, spectra, the dynamic spectrum of a region, time–distance maps and the position of a source through all images of a folder
- **Source fitting** — 2D Gaussian fit with the size deconvolved from the beam
- **Ruler and profiles** — Distances, and cuts saved as CSV with pixel and sky positions
- **Solar radio calculator** — Plasma frequency, density, height and speed of a drift

<p align="center">
  <img src="https://raw.githubusercontent.com/dey-soham/solarviewer/master/resources/light_curves.png" width="720"
       alt="The Time series window: light curves of the burst at the eight frequencies, the lower ones later">
</p>

<sub>Both pictures show simulated images (`python resources/pictures.py` draws them).</sub>

### 🖼️ Figures and Videos

- **Export figure** — With a preview, at the width of a column, a page or a slide, as PDF, PNG, SVG or TIFF; copy the picture, or copy it as a Python script
- **Annotations** — Text, arrows, shapes and solar-radius circles, put on the image with the mouse
- **Create video** — MP4, WebM, AVI, GIF or PNG frames from a folder here or on a server, of composites too, with contours, overlays and light curves; what the preview shows is what is written

### 🌐 Data

- **Servers** — Browse, open and step through images on servers over SSH, each fetched once and kept in a local cache; follows `~/.ssh/config` (aliases, keys, gateways) and asks for two-factor codes
- **Helioviewer browser** — Images of the Sun from Helioviewer (SDO, SOHO, STEREO, Solar Orbiter and more) and OVRO-LWA's daily movie around the time of your image: playback, differences, a second layer, export to MP4, GIF and PNG, and the frame's FITS in the viewer, in a new tab, beside your image or as contours
- **Download solar data** — SDO (AIA, HMI), IRIS, SOHO (EIT, LASCO, MDI), GOES SUVI and STEREO, prepared for the viewer (north up, one image per file, counts per second or calibrated units; LASCO is calibrated to mean solar brightness as NRL level 1 with NRL's monthly background in a second HDU, see `solar_radio_image_viewer/solar_data_downloader/LASCO_CALIBRATION.md`; STEREO COR1 and COR2 polarizer triplets likewise as SECCHI level 1 with the team's monthly background, see `solar_radio_image_viewer/solar_data_downloader/SECCHI_CALIBRATION.md`)
- **Download radio spectra** — Dynamic spectra as FITS: RSTN spectrographs, e-CALLISTO stations, OVRO-LWA (only the time range asked for is read from its daily file) and the receivers of Wind/WAVES, STEREO/WAVES, Parker Solar Probe/FIELDS and Solar Orbiter/RPW (from NASA's SPDF, in the files' own units)
- **Solar activity** — The flares, radio bursts, CMEs and active regions of a day along one time band, with images, radio spectra and the GOES X-ray light curve

### 🔧 Radio Tools

- **Dynamic spectrum viewer** — RFI flagging, masks, background, profiles, drift rates, figures; linear or logarithmic frequency axis; a line shows where the image on screen is in time and frequency: drag it to go through the images
- **Create dynamic spectra** — A dynamic spectrum FITS (and PNG) from Measurement Sets (one per subband, or a single one with many channels), on this computer or on an SSH server, directly or as a Slurm job. The window says beforehand what the spectrum will hold and about how long the run takes; a job on a server goes on when the window is closed. Only the computer that runs it needs python-casacore (and paramiko is needed for servers)
- **Calibration table visualizer** — The gains of CASA's bandpass and self-calibration tables, and crossphase files
- **Log viewer** — Read, search and follow the logs of the SIMPL pipeline, CASA and SolarViewer
- **Solar phase centre shift, coordinate and unit conversion, format conversion** — For one image or a whole folder

### 🧭 The Application

- **Sessions** — Save and reopen the whole workspace; after a crash, SolarViewer offers it back
- **Find a command…** (Ctrl+K) — Any command, setting, colormap, tab or image by its name, an everyday word, or what 1.4 called it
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

`python-casacore` is not installed on macOS (it would have to be compiled there). Only reading calibration tables and Create dynamic spectra with *Run on = This computer* need it; to use them, take it from conda-forge. See [INSTALLATION.md](INSTALLATION.md#macos-apple-silicon).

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
createds *.ms                         # Create dynamic spectra from Measurement Sets
viewsolaractivity 2023-03-10          # Solar activity of a day
heliobrowser 2023-03-10T13:25         # Images of SDO, SOHO and others around a time (UTC)
viewcaltable bandpass.cal             # Calibration tables
viewlogs pipeline.log                 # Log viewer
```

The solar data downloader works in a terminal, too: `python -m solar_radio_image_viewer.solar_data_downloader` asks for what it needs, `--help` lists its options.

---

## 💻 Command Line Interface

### Command Line Interface (`solarviewer` / `sv`)

```bash
solarviewer [OPTIONS] [PATH ...]

A path is an image (FITS or CASA), a dynamic spectrum, a saved session, or a
folder of images, which opens at its first one. Several images open a tab each.

Options:
  -f, --fast        Start with Fast load on: large images open at a lower resolution, sooner
  --theme THEME     dark or light (otherwise the theme last used); --light is short for --theme light
  --install         Install desktop integration
  --uninstall       Uninstall desktop integration
  -v, --version     Show version and exit
  -h, --help        Show help message
```

---

## 📚 Documentation

### User Interface Overview

<details>
<summary><b>SolarViewer Controls</b></summary>

#### Files
- **Open…** (Ctrl+O) — A FITS file (`.fits.gz` and `.fz` too), a CASA image by opening its folder, or a dynamic spectrum
- **Drag and drop** — FITS files, CASA images and folders, several at once; region files on the image; Measurement Sets on Create dynamic spectra
- **Open recent** — The images, spectra and sessions opened last, up to thirty
- **Save figure…** (Ctrl+S), **Save image data**, **Save regions**, **Save video…** — In the File menu; **Copy picture** (Ctrl+C), **Copy numbers** and **Copy as Python** in the Edit menu
- **Save session…** — All tabs as they are now; opened again like an image

#### Going Through Images
- **[ and ]** — Previous / next image of the folder ({ and } for the first / last); images written meanwhile are found
- **Timeline** — The strip under the image: click to go to a time, drag along it; Space plays and stops, Shift+drag marks a part to play
- **Alt+Up / Alt+Down** — The image of the same time at a higher / lower frequency
- **, and .** — Previous / next channel of a cube
- **All images** (O) — The folder as small pictures; a double-click goes to an image
- **Find an image…** (Ctrl+F) — By its name, or by its time or number in the finder
- **Composite…** (C) — Choose what to put into one picture; then C shows the one image, and the composite again
- **Combine > Minus the image before** (D) — Running difference images; base differences and ratios are beside it

#### Navigating the Image
- **Scroll or pinch** — Zoom about the pointer
- **Middle-drag** — Pan (left-drag too, with the Pan tool)
- **Right-drag** — Zoom to the box drawn
- **Double-click** — Zoom in with the Pan tool (Shift+double-click zooms out)
- **Right-click** — What can be done at that spot, or with the region there
- **R / 1 / + / -** — The whole image, 1° × 1°, zoom in, zoom out
- **Arrow keys** — Pan
- **Find a command…** (Ctrl+K), **Keyboard shortcuts** (F1) and **Where is it now?** — Every command, every key, and what was called otherwise in 1.4

#### Display
- **Colormap and stretch** — In the bar above the image; the presets are in the Image menu
- **Intensity range** — Drag the ends of the histogram, type Min and Max, or take Auto, 1–99% or 0.1–99.9%; **Keep for next images** holds it along a series
- **Overlays** — Beam, solar disk, contours, coordinate grid, Sun grid and scale bar, each with its settings beside its switch
- **RMS box…** — Where the noise is measured
- **Fast load** — Reads large images at a lower resolution

#### Measuring
- **Rectangle and ellipse** — Select a region: its statistics, histogram and Gaussian fit are in the Statistics tab
- **Measure > Regions from a file…** and **File > Save regions** — Region files of CASA and DS9; all regions of an image stand in a table with their numbers
- **Light curves and spectra…** (Ctrl+Shift+T) — Light curves, spectra, dynamic spectra, speeds along a line and the places of a source, from all images of the folder or all planes of a cube of times
- **Ruler and Profile** — A distance, a cut through the image; Esc gives up
- **Ctrl+Z / Ctrl+Shift+Z** — Undo and redo, for regions and annotations

</details>

---

## 🏗️ Project Structure

```
solarviewer/
├── solar_radio_image_viewer/
│   ├── main.py                 # Entry point
│   ├── viewer.py               # Main window + image tab (combines the mixins below)
│   ├── core/                   # The main window and its panes: panels, loading, rendering,
│   │                           #   canvas (zoom/pan), contours, file navigation, compare
│   │                           #   pages, timeline and playing, planes, differences,
│   │                           #   composites, sessions, presets, exports, menus, help
│   ├── tools/                  # On the image: regions and their statistics, ruler, profiles,
│   │                           #   fitting, annotations, Solar XY and K views, solar disk,
│   │                           #   Sun grid and scale bar, solar events
│   ├── dialogs/                # One module per dialog
│   ├── ui/                     # Shared UI: themes/styles, icons, widgets, activity and errors,
│   │                           #   histogram, timeline strip, command palette, batch window
│   ├── processing/             # Qt-free image processing: pixel I/O, metadata, Stokes, RMS,
│   │                           #   norms, planes, differences, series of images, composites,
│   │                           #   TB/flux maps, CASA task runner
│   ├── coordinates/            # Solar XY conversion, where the Sun and the observer are,
│   │                           #   phase centre shift
│   ├── analysis/               # The Time series window
│   ├── video/                  # Video creation (creator, frames, overlays; its window in ui/)
│   ├── noaa_events/            # Solar activity (window, tabs, workers, cache)
│   ├── solar_data_downloader/  # SDO, IRIS, SOHO, GOES SUVI, STEREO, and their calibration
│   ├── radio_data_downloader/  # Radio data archives
│   ├── solar_context/          # Flares, CMEs, active regions and spectra of a day
│   ├── remote/                 # Remote file access (SSH/SFTP)
│   ├── pipeline/               # LOFAR/SIMPL pipeline tools (calibration tables, dynamic spectra,
│   │                           #   logs); each window is split into modules for reading,
│   │                           #   plotting and saving
│   ├── utils/                  # Networking, whole files, own processes, command line, updates
│   ├── helioviewer_browser.py  # Helioviewer browser (window, playback)
│   ├── helioviewer_*.py        #   its catalogue, timeline, layers, downloads and exports
│   ├── shape_annotations.py    # Shape annotations and solar-radii overlays
│   ├── install_utils.py        # Desktop integration (install/uninstall)
│   ├── tutorial.py             # Tutorial
│   ├── crash_handler.py        # Crash reports
│   ├── app_logging.py          # Log file (~/.solarviewer/logs/solarviewer.log)
│   ├── splash.py               # Splash screen
│   ├── log_console.py          # Log console
│   ├── version.py              # Version information
│   └── assets/                 # Icons and resources
├── resources/                  # Desktop integration resources
├── pyproject.toml              # Packaging metadata + dev tool configuration
├── requirements.txt            # -e . (the dependencies are in pyproject.toml)
├── README.md
├── CONTRIBUTING.md             # Code layout and conventions
├── LICENSE
└── RELEASE_NOTES.md
```

---

## 🤝 Contributing

Contributions are welcome. Whether you're fixing bugs, adding features, or improving documentation, we appreciate your help. [CONTRIBUTING.md](CONTRIBUTING.md) explains how the code is organized and the conventions it follows
.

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
