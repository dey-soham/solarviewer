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

**SolarViewer** is a feature-rich desktop application designed for solar physics research. It provides a full-featured multi-tab interface with comprehensive analysis tools, including helioprojective coordinate support for FITS and CASA image formats with specialized tools for radio astronomy.

### 📊 Analysis & Visualization

- **Statistical Analysis** — Detailed statistics for images and selected regions
- **2D Gaussian Fitting** — Fit Gaussian profiles to radio sources
- **Region Selection** — Rectangle and ellipse tools for region-of-interest analysis
- **Multiple Colormaps** — Choose from scientific colormaps with linear, log, sqrt, and custom stretches
- **Contour Overlays** — Overlay multi-wavelength contours (e.g., radio on EUV) with automatic coordinate reprojection
- **Stokes Parameters** — Full polarization support (I, Q, U, V, L, Lfrac, Vfrac, PANG)

### 🌐 Data Access & Downloads
 
- **Remote Access (SSH/SFTP)** — Browse and open files directly from remote servers with local caching
- **Helioviewer Browser** — Browse and download images from NASA's Helioviewer API with time-series playback
- **Solar Data Downloader** — Download images from SDO (AIA, HMI), IRIS, SOHO (EIT, LASCO, MDI), GOES SUVI and STEREO, prepared for the viewer (north up, one image per file, counts per second or calibrated units; LASCO is calibrated to mean solar brightness as NRL level 1 with NRL's monthly background in a second HDU, see `solar_radio_image_viewer/solar_data_downloader/LASCO_CALIBRATION.md`; STEREO COR1 and COR2 polarizer triplets likewise to mean solar brightness as SECCHI level 1 with the team's monthly background, see `solar_radio_image_viewer/solar_data_downloader/SECCHI_CALIBRATION.md`)
- **Radio Data Downloader** — Download solar radio dynamic spectra as FITS for the Dynamic Spectra Viewer: RSTN spectrographs, e-CALLISTO stations, OVRO-LWA (only the time range asked for is read from its daily file) and the radio receivers of Wind/WAVES, STEREO/WAVES, Parker Solar Probe/FIELDS and Solar Orbiter/RPW (from NASA's SPDF, in the files' own units)
- **Solar Activity Viewer** — Browse solar events (flares, CMEs, active regions), view context images and radio spectra, and plot GOES X-ray light curves
 
### 🎬 Video Creation
 
- **Time-lapse Videos** — Create MP4 videos from image sequences
- **Contour Overlays** — Overlay radio contours on EUV/optical base images
- **Custom Annotations** — Add timestamps, colorbars, and min/max plots
- **Preview Mode** — Real-time preview before rendering
 
### 🔧 Advanced Tools
 
- **Log Console** — Internal console to view application logs and debugging information
- **Dynamic Spectra Viewer** — Advanced viewer for radio spectra with RFI masking (ROI/Global), bandpass normalization, cross-section analysis, and a linear or logarithmic frequency axis (logarithmic by default for the spacecraft receivers' kHz–MHz channels)
- **Create Dynamic Spectra** — Build a dynamic spectrum FITS (and PNG) from Measurement Sets (`.ms` or `.MS`; one MS per subband or a single multi-channel MS), on this machine or on an SSH server (direct, or as a Slurm job for large sets). The window runs without casacore; only the machine that runs the engine needs python-casacore (and paramiko is needed for Server mode)
- **LOFAR/SIMPL Support** — Calibration table visualizer and pipeline log viewer
- **Coordinate Transformations** — Convert between RA/Dec and helioprojective coordinates
- **Phase Center Tool** — Shift image phase centers for radio interferometry data
- **Export Options** — Export to FITS, CASA image, PNG, and region files

---

## 📦 Installation

**💡** Facing issues? See the [Troubleshooting Guide](INSTALLATION.md#troubleshooting).


### Prerequisites

- Python 3.10 or higher
- pip package manager
- **CASA data directory**: The `~/.casa/data` folder must exist for CASA to work properly. Create it with:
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

**💡** After running `sv --install` (see Desktop Integration below), you won't need to manually activate the environment to launch the application!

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

`python-casacore` is not installed on macOS (it would have to be compiled there). Only the Calibration Table Visualizer and Create Dynamic Spectra with *Run on = This computer* need it; to use them, take it from conda-forge. See [INSTALLATION.md](INSTALLATION.md#macos-apple-silicon).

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

`casatools` 6.7.6.14 needs OpenSSL 3.2 or newer, but Ubuntu 24.04 ships OpenSSL 3.0, so it fails to import and SolarViewer reports `CASA tools not found`. After installing, switch to the previous release:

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

# Open a specific file
solarviewer path/to/image.fits
```

### LOFAR Tools

```bash
viewcaltable       # Calibration table visualizer
viewlogs           # Pipeline log viewer
```

### Other Tools

```bash
viewsolaractivity  # Solar events browser
heliobrowser       # Helioviewer browser
viewds             # Dynamic spectra viewer
createds           # Create dynamic spectra from Measurement Sets
```
---

## 💻 Command Line Interface

### Command Line Interface (`solarviewer` / `sv`)

```bash
solarviewer [OPTIONS] [IMAGEFILE]

Options:
  --install         Install desktop integration
  --uninstall       Uninstall desktop integration
  --light           Start with light theme
  -v, --version     Show version and exit
  -h, --help        Show help message
```

---

## 📚 Documentation

### User Interface Overview

<details>
<summary><b>SolarViewer Controls</b></summary>

#### File Controls
- **Open Image** (Ctrl+O) — Open a FITS file, or a CASA image by opening its folder
- **Open Recent** — Reopen one of the last thirty images; the Open dialog starts in the last image's folder
- **Drag and drop** — Drop FITS files or CASA images onto the window
- **[ and ]** — Previous / next image in the same folder ({ and } for the first / last)
- **Export Figure** — Save current view as image
- **Export as FITS** — Export data as FITS file

#### Navigating the Image
- **Scroll or pinch** — Zoom about the pointer
- **Middle-drag** — Pan (left-drag too, with the Pan tool)
- **Right-drag** — Zoom to the box drawn
- **Double-click** — Zoom in with the Pan tool (Shift+double-click zooms out)
- **R / 1 / + / -** — Reset the view, 1°×1° view, zoom in, zoom out
- **Arrow keys** — Pan
- **Help → Keyboard Shortcuts** (F1) — Every shortcut, read from the menus

#### Display Controls
- **Colormap** — Choose visualization colormap
- **Stretch** — Linear, log, sqrt, power-law options
- **Gamma** — Adjust power-law exponent
- **Min/Max** — Manual or auto display range

#### Region Tools
- **Rectangle/Ellipse Selection** — Select regions for analysis
- **Export Region** — Save as CASA region file
- **Export Sub-image** — Extract region as new image

#### Analysis Tools
- **Fit 2D Gaussian** — Gaussian source fitting
- **Image Statistics** — Full image statistics
- **Region Statistics** — Selected region statistics

</details>

---

## 🏗️ Project Structure

```
solarviewer/
├── solar_radio_image_viewer/
│   ├── main.py                 # Entry point
│   ├── viewer.py               # Main window + image tab (combines the mixins below)
│   ├── core/                   # Viewer building blocks: panels, figure toolbar, loading,
│   │                           #   rendering, canvas (zoom/pan), contours, file navigation,
│   │                           #   presets, exports, menus, help, tool windows, remote mode
│   ├── tools/                  # Interactive tools: ROI stats, ruler, profiles, fitting,
│   │                           #   annotations, TB mode, HPC view, solar disk, solar events
│   ├── dialogs/                # One module per dialog
│   ├── ui/                     # Shared UI: themes/styles, icons, tab bar, segmented control,
│   │                           #   colormap selector
│   ├── processing/             # Qt-free image processing: pixel I/O, metadata, Stokes,
│   │                           #   RMS, TB/flux maps, norms, CASA task runner
│   ├── coordinates/            # Helioprojective conversion, phase-center shift
│   ├── video/                  # Video creation (creator, dialog, utils)
│   ├── noaa_events/            # Solar events browser (window, tabs, workers, cache)
│   ├── solar_data_downloader/  # SDO/AIA, IRIS, etc.
│   ├── radio_data_downloader/  # Radio data archives
│   ├── solar_context/          # Real-time solar data
│   ├── remote/                 # Remote file access (SSH/SFTP)
│   ├── pipeline/               # LOFAR/SIMPL pipeline tools (caltables, dynamic spectra, logs);
│   │                           #   the spectrum viewer is split into canvas, files, masks,
│   │                           #   navigation and saving modules
│   ├── utils/                  # Networking helpers (rate limiter, sessions, update checker)
│   ├── helioviewer_browser.py  # Helioviewer API browser (window, playback)
│   ├── helioviewer_data.py     #   instruments, cadences, image downloads
│   ├── helioviewer_export.py   #   saving frames, GIF/MP4, batch download
│   ├── shape_annotations.py    # Shape annotations and solar-radii overlays
│   ├── install_utils.py        # Desktop integration (install/uninstall)
│   ├── tutorial.py             # Tutorial
│   ├── crash_handler.py        # Crash reports
│   ├── app_logging.py          # Log file (~/.solarviewer/logs/solarviewer.log)
│   ├── splash.py               # Splash screen
│   ├── log_console.py          # Internal log viewer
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

Contributions are welcome! Whether you're fixing bugs, adding features, or improving documentation, we appreciate your help. [CONTRIBUTING.md](CONTRIBUTING.md) explains how the code is organised and the conventions it follows.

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
- [**NOAA SWPC**](https://www.swpc.noaa.gov/) — Space Weather Prediction Center solar event data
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
