# SolarViewer Release Notes

## Version 1.3.0

### Navigating the Image
*   **Smoother Pan and Zoom**: Dragging moves the image directly and zooms glide. While the view moves, a picture of it is shown, so it stays smooth on slow machines; newly exposed edges show a low-resolution overview.
*   **Box Zoom**: Right-drag a box to zoom to it.
*   **Keys After Clicking**: R, 1, +, - and the arrow keys work after clicking the image; Esc leaves a text field.
*   **Measuring**: Mouse pan and zoom pause while the Ruler or Profile tool is measuring.
*   **Keyboard Shortcuts** (F1): The list is read from the menus, so it shows exactly the shortcuts that work, plus the image's keys and mouse gestures.
*   **Conventional Shortcuts**: Ctrl+S now saves the figure (Ctrl+E still works). Export Sub-Image moved to Ctrl+Shift+S, Export as FITS to Ctrl+Shift+F and Add Arrow to Ctrl+Shift+A.
*   **Zoom Kept**: The part of the sky in view stays in view when stepping to the next image ([ and ]), changing the unit, and switching between RA/Dec and Solar XY.
*   **Regions and Annotations on the Sky**: Regions and annotations keep their place on the sky across the RA/Dec and Solar XY switch.

### Annotations
*   **Annotate Tool** (A): Text, arrows, rectangles and ellipses are now put on the image with the mouse. Click where a text goes and type it there; drag to draw an arrow or a shape. A strip at the image's corner chooses what is drawn and its colour.
*   **Editable**: Click an annotation to select it, drag it to move it, and drag its handles to resize or turn it. Double-click a text to type it again. Delete removes the selected one, and a right-click offers Properties, Duplicate and Delete.
*   **Properties**: Colour, line, size, fill and font are set in one window that follows the selection and shows every change at once. The next annotation takes the look of the last.
*   **Undo and Redo**: Ctrl+Z and Ctrl+Shift+Z (or Ctrl+Y), for every change to the annotations.
*   **Solar Radius Circles**: 1 to 10 R☉, in the tool's menu and under Image → Annotate; they can be moved and resized like any other shape.
*   The dialogs that asked for an annotation's pixel coordinates are gone.

### Look and Layout
*   **Sharp Text on Scaled Screens**: On GNOME with a scaled screen SolarViewer runs on Wayland, where its text is sharp. Preferences → Window system chooses.
*   **UI Scale**: In Preferences, for the whole interface.
*   **Small Windows**: The bar under the image keeps every button whole at the window's smallest size: its groups stand closer, then the buttons a key also does give way. The dialogs, the log viewer, the calibration table visualizer and the Connect dialog have a smallest size at which everything still shows.
*   **Long Paths and Names**: A path field shows a long path as "/home/…/day/image.fits", the name whole and the full path in its tooltip, instead of its tail cut off. Long names in lists and labels are shortened with "…".
*   **Units as Written**: "Jy/beam" on the colorbar, by the intensity range and in videos, for a file's "JY/BEAM".
*   **Compare**: Panes are named by what differs between them (the time, for a series). A copy made for another unit or frame keeps the image's name in its tab.
*   **Tables and Forms**: Column titles start where their cells' text does; the fields of a dialog start in one column across its groups (Plot style, Contours, Create video, RFI settings). The text of a locked form dims with it.
*   **Gaussian Fit**: The result is a table with units (position, size, position angle, flux, and the size deconvolved from the beam) with a Copy button.
*   **Keyboard Shortcuts** (F1): Keys are drawn as keycaps.
*   **Dynamic Spectrum Viewer**: The colourbar shows its values; **Original vs cleaned** has the view's time and frequency axes; a masked area is no longer a white box in the light theme; Auto-flag says how to flag less when it flags most of a page.
*   **Create Dynamic Spectra**: Short hints, with the detail in the tooltips; everything shows at the window's smallest size.
*   **Helioviewer**: Buttons keep their names at every width; the axis labels read in the light theme; Save frame, Export and Use in viewer wait for frames.
*   **Wording**: One name for one thing ("Region", "Calibration table visualizer"), and messages that name only buttons that exist.

### Opening Images
*   **One Open Item**: File → Open Image (Ctrl+O) opens FITS files and CASA images alike, as do the contour, video and phase-shift dialogs.
*   **Open Recent**: File → Open Recent lists the last ten images; the Open dialog starts in the last image's folder.
*   **Unreadable Files**: A file that cannot be read now says so, instead of leaving the previous image on screen under the new name.
*   **Busy Cursor**: The wait cursor shows while an image loads or draws.

### Image Loading & Display
*   **Compressed FITS Support**: Files that store the image in a compressed extension (e.g. GOES SUVI L2, SDO/AIA and HMI from JSOC) now load with proper solar coordinates, titles and units instead of raw pixels.
*   **Colour Range Fixes**: Constant or fully masked maps (e.g. Lfrac/Vfrac/PANG below threshold) no longer keep the previous product's colour range, and **Reload Image** after a Stokes change now resets the range.
*   **LASCO Presets**: LASCO presets now use the LASCO colormaps; the menu offers separate C2 and C3 presets.
*   **Faster Loading**: Only the planes a Stokes product needs are read, not the whole cube.
*   **Reset**: Reset, by the intensity range, puts back the range, stretch, gamma and colormap the image opened with.
*   **Keep for Next Images**: Holds the intensity range while stepping through a time series; an image in another unit or Stokes product is still scaled afresh.
*   **Range Histogram**: The histogram widens as a marker is pushed past its edge and comes back once the marker is let go, so a marker dragged far out by accident is easy to place again. Double-click it for the image's whole range.
*   **ZScale**: The ZScale stretch, in the main window and in videos, now gives the range of the standard (IRAF) algorithm, the one DS9 and astropy use. Its own version gave a range about 2.5 times narrower, which saturated the bright parts: an AIA 171 image went up to 275 where the standard range goes to 705. The samples are taken over the whole image.

### Stokes Products
*   **Planes by Label**: Stokes planes are found by their labels. On an image with only I and V, V is shown (it used to appear as Q), and a missing plane is named in a clear message.
*   **Derived Products**: Lfrac, Vfrac, Q/I, U/I, U/V and PANG work on non-square images and on images without a frequency axis, and keep pixels near the Sun rather than near the image centre.
*   **Contours**: Vfrac and U/V contours used to show Stokes I, and V/I contours were refused on images with only I and V.
*   **Blank Where Not Measured**: Lfrac, Vfrac, Q/I, U/I and U/V are blank (NaN) where their numerator is below the threshold and away from the Sun, as PANG is below its threshold; they were 0 there, and PANG was 0° away from the Sun. A 0 counts as a measurement: a region's mean of Vfrac over a Sun that is 10% polarised everywhere read 5%, the display range started at 0, contours ran round the threshold's edge, and a ratio exported to Solar X/Y was interpolated with the zeros beside it. Statistics, ranges and contours now take the measured pixels alone, and a FITS file saved from such a product has blanks where it had zeros. A product with nothing above the threshold says so in the status bar.
*   **Limit Round the Sun**: The distance from the Sun's centre within which the ratios and PANG are shown is the new **Within** field beside the threshold: 55′ as before, any other radius, or 0 for the whole image (emission far from the disk such as a CME, or a Sun that is not where the ephemeris puts it because the image is not corrected for refraction). It applies to contours of these products and to the ratio exported to Solar X/Y too, and `convert` on the command line takes it as `--sun-radius`.

### Analysis
*   **Gaussian Fit**: The fit box was sent with x and y swapped; the fit and the sub-image and region exports also use full-resolution pixels in Fast mode.
*   **Ring Fit**: The ring fit now finds rings away from the box centre.
*   **Solar Disk**: Images without an observation date no longer place the disk at the Sun's position in 1858; when the Sun's position is unknown the status bar says the disk is at the image centre.
*   **Profiles**: The profile plot says why it shows no FWHM.
*   **Phase Centre Shift**: The Gaussian fit sees the whole Sun however many pixels it is across. Where the Sun was wider than 100 pixels it saw only the part round the brightest region, and its centre wandered by arcminutes. The Centre of mass threshold is counted in the noise away from the Sun: 10 × RMS used to sit near the peak, so only the brightest patch counted. When the fit lands on a burst, or is pulled by one, a warning says so before anything is shifted. A reference image in which the Sun is not found is reported as that; it used to be called already centred.
*   **Sun's Position**: The phase centre shift and the solar disk, in the main window and in videos, take the Sun's position as the image's telescope saw it, as the Solar X/Y conversion does. They took it from the Earth's centre, up to 9″ away, so a shifted image had its Sun that far from Solar X = Y = 0. The shift's log and the disk settings name the observer; an image that does not say where its telescope was gets the Sun of the Earth's centre, as before.
*   **Solar X/Y of More Telescopes**: An image without telescope position keywords (OBSGEO) from a telescope CASA knows the place of, such as the VLA, ALMA or OVRO-LWA, is converted to Solar X/Y with CASA's position for it. It used to be refused with "The image does not say where the telescope was"; LOFAR, MWA, MeerKAT and GMRT were the only ones that needed no keywords. The Solar X/Y file keeps the image's telescope name (`TELESCOP`); for any other telescope than those four it was written without one.

### Create Dynamic Spectra
*   **Runs on Servers**: Apps → Create Dynamic Spectra (also `createds`) can run on an SSH server (Run on = Server) inside the server's container or Python, directly or as a Slurm job for large sets. Only the machine that runs the engine needs python-casacore; Server mode needs paramiko here.
*   **Inputs**: Accepts `.ms` and `.MS` folders, one Measurement Set per subband or a single multi-channel one.
*   **Safe Outputs**: An existing FITS or PNG is never replaced unless "Replace existing output files (FITS and PNG) without asking" is ticked, and the dialog asks first. If some inputs fail, the rest is still written and the dialog reports how many failed.
*   **Autocorrelations**: The rows of an antenna with itself are no longer averaged in with the baselines. With UV min at "No limit" or "Use all baselines" they were, and being the total power of one antenna they took the mean over. "Use only autocorrelations" (also `--autocorr`) makes the spectrum from them alone; only those rows are read. The FITS header says which was used (`AUTOCORR`) and how many autocorrelation rows there were (`NAUTOROW`).

### Radio Spectra
*   **More Sources to Download**: The Radio Data Downloader now also gets OVRO-LWA spectra (only the time range asked for is read from its daily file) and the radio receivers of Wind/WAVES, STEREO/WAVES, Parker Solar Probe/FIELDS and Solar Orbiter/RPW from NASA's SPDF. They are written as FITS in the files' own units, with each mission's rules of use in the header.
*   **Logarithmic Frequency Axis**: In the Dynamic Spectrum Viewer, View → Frequency axis offers Automatic, Linear and Logarithmic. Automatic is logarithmic where the channels span more than a decade and crowd toward the low end (the spacecraft receivers), so the lowest channels are no longer squeezed out of the picture. The choice is remembered.
*   **kHz**: Spectra below 1 MHz read in kHz on the axis, in the hover readout and in drift rates, and can now be zoomed.
*   **Gaps**: Channels that widen steadily are drawn joined; the upper ones used to be stripes with blank gaps between them. A band or a time with no data is still left blank.
*   **Open Spectrum from Solar Activity**: A spectrum downloaded through Solar Activity's "Get e-CALLISTO FITS…" opens in the Dynamic Spectrum Viewer when done; it used to fail with a line in the log.

### Solar Activity
*   **One Day on One Band**: The GOES X-ray curve, the flares, radio bursts, CMEs and the proton flux of a date stand over one UTC time axis. Its cursor and the part of the day in view are those of the tables and of the radio spectra below it.
*   **Radio Spectra**: The dynamic spectra of the day, one under the other on that same axis: Learmonth, e-CALLISTO, EOVSA, OVRO-LWA and others. One whose time axis cannot be read for certain is shown as its archive drew it, not placed by guess.
*   **Radio Images**: SunDish maps, EOVSA's daily maps, the Siberian Radioheliograph and OVRO-LWA's daily movie are among the context images.
*   **More of the Day**: Protons, Kp and Hp30, Dst, the solar wind, the flare lists of EOVSA and STIX, and SWPC's forecast.
*   **Final Event Lists**: The events are read from NOAA's archives, where the lists are final, and an early copy says that it is one.

### Helioviewer Browser
*   **Around Your Image**: The browser opens on the time of the image in the viewer, marks it on a band of the frames and the flares under the picture, and draws the image's field on the frames.
*   **OVRO-LWA**: Its daily movie plays there too, at the real times of its frames.
*   **Start and End**: The browser takes a Start and an End time (UTC). The span buttons set the range about its middle, Custom keeps it as typed, and the arrows (Alt+Left, Alt+Right) move it by its own length. Frames outside the range are left out.
*   **Nearest Image**: A range without images says how far off the nearest one is, and offers to go there.
*   **Last Range**: With no image time to start from, the browser reopens on the last range used.

### Updates
*   **Every Kind of Install**: Help → Check for updates updates SolarViewer the way it was installed: a release with pip or uv (also in a conda environment), an install from a git URL from the same URL, and a git checkout with `git pull --ff-only`. The command is shown before it runs.
*   **Honest Results**: The dialog says what was done. An installer that ends well without changing the installed version is reported as not having updated.
*   **What Is New**: The release notes from your version to the new one (for a checkout, the new commits) are shown before updating.
*   **Startup Check**: "Check for updates when SolarViewer starts" (also in Preferences) turns the startup check off, and "Skip this version" stops the announcement of that version.

### Installing on a Mac
*   **Apple Silicon**: `pip install solarviewer` no longer installs `python-casacore` on macOS, where it had to be compiled and usually failed; everything installed is ready-built (use Python 3.12). Only the Calibration Table Visualizer and Create Dynamic Spectra with Run on = This computer need it: they say so when it is missing, and INSTALLATION.md shows how to take it from conda-forge.

### Batch Dialogs and Servers
*   **Responsive Batches**: Format, unit and coordinate conversion and the phase shift run in worker processes: the window stays responsive, and Abort stops at once.
*   **Output Names**: Unit conversion no longer names its output `conv_a.fits.fits`, and full-Stokes coordinate conversion no longer writes all four planes to one file when the name has no extension.
*   **SSH Host Keys**: The server's key is checked against `~/.ssh/known_hosts` and the servers trusted in SolarViewer. A new server's fingerprint is shown for you to confirm before any password is sent, and a changed key is refused.
*   **Reconnecting**: A lost server connection is tried again after growing waits (10 seconds to 5 minutes) rather than every 5 seconds, and not at all once the server refuses the login: repeated refused logins can get an address banned on a shared server.
*   **Pinned and Recent Folders**: In the file browser's left column a pinned or recent folder shows its name with, under it, where it is, starting at the folder that tells it from the other rows (`t1_hba0310/output/…`). Long paths were cut in the middle of one line, which hid the run and could drop the first digit of a frequency. The folders scroll when there are more than fit, instead of being squashed, and the column is dragged wider or narrower at its right edge (remembered; a double-click there gives the usual width back). A right-click on a recent folder takes it out of the list (**Remove from Recent**), or empties the list (**Clear Recent**).
*   **Typing a Path**: In the file browser, Enter goes to the path typed on the first press. On Wayland it could end the typing and go nowhere while folders were offered, and a second Esc closed the whole browser. The folders that complete the path now show under the field as part of the window and narrow as you type; Tab completes (as far as the folders agree), the arrow keys pick one, and Esc closes them before it ends the typing. Paths from the folder shown (`output/final_images`) and from home (`~/data`) are completed too. A path that cannot be opened leaves the folder you were in and gives the path back to put right, with the reason under it, instead of an empty dead end. The bar always keeps room at its right end to click on, however long the path.
*   **Moving the File Browser**: On GNOME under X11 (the **Window system** preference, or an Xorg session) the file browser and the local image chooser were fastened to the viewer: dragging them dragged the viewer along. They now move by themselves, as they do on Wayland, and still stay on top of the viewer.

### Knowing What Is Going On
*   **Busy Pill**: Anything that takes more than a moment says what it is doing in a small pill low in the window, with a count where one is known. It keeps moving even while the window is held up (X11).
*   **Fewer Freezes**: Radial filters, exports, reprojection, fitting, table and log loading, server reads and the Helioviewer browser now work in the background, the window drawing, with a Cancel that works.
*   **Faster Start**: The window appears before the first image loads, and separate tools open a window at once while they load.
*   **Start-up and CASA's Data**: Once a day CASA looks for newer data of its own (its measures tables) as SolarViewer starts, and downloads them, which can take a minute. The splash screen stood still at 45% meanwhile and said only "Loading CASA tools". It now says what is happening ("Checking for newer CASA data", "Downloading CASA's measures tables · 18 MB · 0:42"), a glint runs along the bar to show the start has not hung, and a hint says how to turn the daily look off (`data_auto_update = False` and `measures_auto_update = False` in `~/.casa/config.py`). Once the window is up, the status bar and the log say what it cost and repeat how to turn it off.

### Stability
*   **No More Crash-on-Error**: Unexpected errors no longer close the application. A crash report is still saved and a warning is shown, and the viewer keeps running.
*   **CASA Logs**: CASA no longer writes `casa-*.log` files into the working folder, and closing SolarViewer no longer deletes CASA logs of your own.
*   **File Names**: Exports and conversions work with spaces and quotes in file names (no shell commands are built from them).
*   **Closed Tabs**: Closing a tab frees its image and removes its temporary files.
*   **Log File**: Everything the log window shows is also kept in `~/.solarviewer/logs/solarviewer.log`, and crash reports include its last lines.
*   **Scroll-Zoom Crash**: Fixed a crash when switching files or redrawing during a scroll-zoom/pan animation.
*   **Remote Downloads**: Stalled SSH/SFTP downloads are now detected instead of hanging.
*   **Dialogs**: Fixed the Unit Conversion and Format Conversion dialogs crashing on open.
*   **SunPy Cache**: Clearing the Sunpy Data Cache names what it deletes (`~/sunpy` and `~/.sunpy`, SunPy's own folders, which also hold data downloaded outside SolarViewer) and asks first.
*   **Desktop Install**: The desktop install no longer replaces its own launcher, or another program's `sv`, in `~/.local/bin`: only links SolarViewer made are replaced or removed.

### Fixes
*   **2D Gaussian Fit**: A fit that finds no component now shows an error instead of an all-zero result.
*   **Solar Data Downloader CLI**: Fixed the launcher, which always failed.
*   **Titles**: Removed a spurious "Error getting title" message for FITS files without time or frequency.
*   **Beam**: The beam is drawn at the right angle after a Solar XY image is switched to RA/Dec; it kept its Solar XY angle.

### Under the Hood
*   **Restructured Codebase**: The 17,000-line viewer was split into focused packages (`core`, `tools`, `dialogs`, `processing`, `coordinates`, `video`, `ui`, `pipeline`). Old import paths still work but emit a deprecation warning.
*   **Packaging**: Moved from `setup.py` to `pyproject.toml`. The dependencies are now those the code uses: `requests`, `packaging`, `pandas`, `parfive`, `aiohttp` and `psutil` are declared, and the unused `reproject`, `dask`, `zarr`, `tifffile`, `qtpy` and `pyqt5-sip` are no longer required. OpenCV is no longer needed either: the Helioviewer browser now writes MP4 (H.264) with imageio, as Create Video does. The `setuptools<81` pin is gone (SolarViewer stopped using `pkg_resources` in 1.2.0).
*   **Dependencies**: `cdflib` is new (the spacecraft receivers' CDF files), and `python-casacore` is required everywhere but macOS.
*   **Cleanup**: Renamed `from_simpl` to `pipeline` and removed the unused `learmonth-py` scripts.

## Version 1.2.5

### Visualization & Annotations
*   **Shape Annotations**: Added shape annotations (Circle, Ellipse, Square, Rectangle) with support for customizable styling.
*   **Solar Radii Presets**: Quickly overlay 1-10 R☉ circles.

### Core Viewer Enhancements
*   **Drag & Drop**: Effortlessly open CASA images and FITS files by dragging them directly into the viewer.
*   **Interactive Interaction**: Added **Scroll-to-Zoom** support and a dedicated **Panning Mode** for more intuitive navigation in the main viewer.
*   **Fast Preview Mode**: Use the new `-f` command-line flag to launch the viewer in fast preview mode immediately from the terminal.

### Analysis & Processing
*   **Batch Conversion**: The batch processor now supports both **File Format conversion** and **Unit conversion** (e.g., Jy/beam to K).
*   **Dynamic Spectra 2.0**: Completely ported the dynamic spectra viewer from Matplotlib to **PyQtGraph**. This architectural shift provides hardware acceleration, enabling smoother interaction.

### Quality of Life & Bug Fixes
*   **Cursor States**: Fixed a persistent bug where the cursor would remain as a "panning hand" or "ROI crosshair" when switching to Ruler or Flux Profile tools.
*   **General**: Implemented several UI polishings and stability improvements across all modules.

## Version 1.2.4

### Dynamic Spectra Viewer
*   **Fix**: Standardized internal data orientation to ensure correct axis mapping (Time vs Frequency).
*   **Fix**: Resolved a crash (`NameError`) when using the **Extend Mask** feature.


## Version 1.2.3

### Radio Data Downloader
*   **Metadata Fix**: Corrected a bug in Learmonth/RSTN data conversion where FITS headers were generated with swapped Frequency/Time labels.
*   **Automated Cleanup**: Intermediate data files (.srs, .fit, .fit.gz) are now automatically removed after successful FITS conversion.

## Version 1.2.2

### Dynamic Spectra Viewer
*   **Advanced Masking**: Added **Extend Mask** (Global Frequency Masking) and **Clear Masks** features for effective RFI mitigation across time steps.
*   **UI Redesign**: Overhauled the user interface to enhance workflow and visual clarity.
*   **Large File Support**: Optimized handling of large FITS files for smoother performance.
*   **Metadata Viewer**: Enhanced the FITS header viewer layout for improved readability.
*   **Fix**: Resolved an issue where manual masks were stripped when toggling bandpass normalization.

### Helioviewer Browser
*   **Enhanced Visualization**: Added **Crop**, **Zoom**, and **Diff Map** (Base and Running) capabilities for detailed event analysis.
*   **Navigation**: Added a seekbar for intuitive time navigation.
*   **Export Fix**: Corrected timestamp sizing in exported GIF and MP4 videos to automatically adjust to frame size.
*   **Keyboard Shortcuts**: Implemented keyboard shortcuts for improved accessibility and faster navigation.

### Data Access & Caching
*   **Solar Activity**:
    *   Added **Radio Spectra** support for Wind/WAVES, STEREO, ORFEES, NDA, HIRAS, and YAMAGAWA instruments.
    *   Implemented robust **Caching Support** to accelerate subsequent data loads.
    *   Added smart **Cache Management** with policy-based retention.
*   **Radio Downloader**: Added support for downloading **e-Callisto** FITS files.

### Infrastructure & Platform
*   **Python 3.11 Compatibility**: Resolved Numpy warnings and SSL errors for compatibility with upcoming Python versions.
*   **MacOS Support**: Fixed working directory resolution to ensure temporary operations use correct writable locations.
*   **LOFAR Tools**: Added **HiDPI** support for crisp rendering on high-resolution displays.
*   **General**: Deprecated and removed the legacy Napari viewer.

### General Improvements
*   **Quality of Life**: Implemented various bug fixes and performance enhancements.

## Version 1.2.1

### Changes & Improvements
*   **Remote Dialog**: Made the remote file dialog non-modal for better workflow.
*   **Cache Display**: Added cache volume usage display in the menu.
*   **CASA Support**: Fixed cache size calculation for CASA images (directory-based).
*   **Contour RMS**: Fixed sigma contour RMS box logic to dynamically auto-calculate based on **source** contour data dimensions.

## Version 1.2.0

### Features & Infrastructure
*   **Remote Support**: Added comprehensive support for remote file access and operations.
*   **Desktop Integration**: Application can now be installed as a desktop application using `sv --install`.
*   **In-App Updates**: Added support for checking and performing updates directly within the application.
*   **Log Console**: Integrated a log console for real-time application feedback.
*   **Splash Screen**: Added a splash screen for improved startup experience.

### Visualization & Contours
*   **Contour Reprojection**: Added support for contour plotting on the entire extension after reprojection.
*   **Coordinate Conversion**: Automatic conversion between coordinate systems (HPC and RA/DEC) for contour overplots.
*   **Beam & Grid**: Added consolidated customization settings for beam and grid visualization.

### Performance & UI
*   **Plotting Performance**: Significantly decreased rendering time for FITS plotting, colormap adjustments, and stretch/preset changes.
*   **Contour Optimization**: Added contour downsampling support to accelerate contour loading after reprojection.
*   **High DPI Support**: Added support for High DPI displays with user-adjustable UI scaling in Preferences.
*   **UI Consistency**: Standardized the design and layout of many dialogs for a consistent user experience.

### Bug Fixes & General
*   **Phase Center**: Fixed issues with solar phase center shifting.
*   **General**: Other quality of life improvements.


## Version 1.1.0

### User Interface & Experience
*   **UI Modernization**: Implemented a comprehensive visual overhaul with updated color schemes and styling.
*   **Visual Feedback**: Enhanced the Stokes parameter selector to provide clear visual indicators for disabled options.

### Data Handling & Performance
*   **FITS Compatibility**: Added robust support for single-Stokes image processing.
*   **Downsampling Mode**: Introduced a high-performance downsampling mode for rapid previewing of large-scale FITS and CASA datasets.

### Bug Fixes & Stability
*   **Metadata Parsing**: Improved date parsing reliability for FITS headers.
*   **General Stability**: Implemented various stability improvements and performance optimizations.
*   **General**: Other quality of life improvements.

## Version 1.0.3
*   **Cursor Position**: Fixed cursor position mismatch between displayed coordinates and matplotlib toolbar
*   **World Coordinates**: World coordinates now match exactly with matplotlib's axis display
*   **Dynamic Spectra**: Applied same cursor coordinate fix to dynamic spectra viewer
*   **Helioviewer Panel**: Improved instrument selection with hierarchical tree view grouped by observatory
*   **Helioviewer Panel**: Added wavelength descriptions and temperature info for AIA channels
*   **Thread Safety**: Fixed crash when closing windows while downloads are in progress
*   **NOAA Events**: Added proper thread cleanup to prevent "QThread destroyed while running" errors
*   **Downloaders**: Added closeEvent cleanup to radio and solar data downloader GUIs
*   **General**: Other quality of life improvements

## Version 1.0.2
*   **Video Creation**: Fixed contours not plotting in video creation multi processing
*   **Gaussian Fitting**: Added support for deconvolved source sizes
*   **General**: Other quality of life improvements

## Version 1.0.1

### Usability Enhancements
*   **Non-Modal Interface**: Converted key dialogs (Profiles, Histograms, Annotations, Settings) to non-modal windows, enabling simultaneous interaction with the main viewer and analysis tools.
*   **Settings Management**: Standardized application configuration storage under "SolarViewer".
*   **Shortcut Resolution**: Resolved conflict for `Ctrl+T`; now dedicated exclusively to Text Annotations.

### Analysis & Measurements
*   **WCS Integration**: Analysis tools (Fitting, Ruler, Profiles) now default to World Coordinate System units (arcsec/degrees) when WCS data is available, with pixel fallback.
*   **Flux Profiling**: Implemented automatic Full Width at Half Maximum (FWHM) calculation with smart validation and visual indicators for suitable peaks.
*   **Enhanced Reporting**: Standardized terminal output for Gaussian/Ring fits and Ruler measurements to provide formatted, professional data presentation including RA/Dec coordinates.

### Visualization Tools
*   **Advanced Annotations**: Added comprehensive styling options for Text (color, font, background) and Arrow (color, width, head size) annotations.

## Version 1.0.0

v1.0.0 is finally here! This release represents a lot of work on making the viewer faster, more stable, and actually capable of creating good quality videos.

### Video Creator
I've added a proper suite for making videos from your solar data.
- **Detached Preview**: The preview window now pops out so you can resize it and actually see what you're doing.
- **Timeline & Colorbar**: Fixed the issues where the timeline wouldn't scale nicely or the colorbar looked off.
- **Overlays**: timestamps and filenames now render correctly on the frames.

### Better FITS Support
- **Contours**: You can now overlay contours on FITS images.
- **Phase Center**: Added the ability to shift the solar center to the phase center if your alignment is off.
- **HPC Overlays**: Helioprojective transformation and overlays are fully working now.

### Data Downloads
You don't need to leave the app to get context data anymore. I've added a browser to download SDO (AIA/HMI), IRIS, and SOHO data directly from the menu.

### Speed
- Plotting feels much snappier.
- Integrated "Napari Viewer" for when you need to load and view really large image datasets without the app crawling to a halt.

### Quality of Life
- **Auto RMS**: just select a region and it calculates the RMS for you.
- **Image Stats**: added a side panel that shows real-time stats for the current image.
- **Dark Mode**: added a dark palette because my eyes were hurting during late night coding/viewing sessions.
- **Tabs**: Tab names auto-update based on what you load, and you can rename them if you want.
- **Cleaner Logs**: Moved all those informational messages to the status bar so they don't flood your terminal.

### Key Fixes
- Fixed the crash when closing the Helioviewer browser ("QThread: Destroyed while thread is still running").
- Fixed a bug where the solar disk would just disappear if you reset the zoom.
- Fixed rotation issues in HPC transformations.
- Suppressed a bunch of noisy CASA warnings.

### Contributors
- Soham Dey
