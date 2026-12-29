"""
Image processing and computation for SolarViewer that does not depend on Qt.

Modules here must not import PyQt5 or matplotlib's Qt backend, so they can be
run in subprocesses, scripts and tests without a GUI. All of them, by what they are for:

Reading an image:

- ``dependencies``: optional CASA / astropy imports and availability flags; ``casa_data``,
  ``astropy_tables``: what the two do about their own data
- ``image_data``: read a Stokes plane's pixels from FITS/CASA images
- ``image_meta``, ``metadata``: header and coordinate system, read once for all who ask; what
  a file says of its image, in plain words
- ``stokes``: list the Stokes parameters an image provides; ``planes``: the images a cube
  holds one behind the other
- ``fits_io``, ``solar_axes``: FITS files CASA cannot read, and headers that say where the Sun
  is in words of their own
- ``instruments``: which instrument took it
- ``prefetch``, ``opened_image``: read in a worker process: the images next to the open one,
  and one as a pane has it that opened it
- ``example_data``: the example on the start page

What is measured and computed:

- ``rms``: RMS estimation and masking far from the Sun
- ``regions``, ``region_files``: the pixels a region holds, and the statistics of pixels;
  regions as CASA and DS9 write them
- ``line_cut``: the values of an image along a line
- ``series``: the images of a folder in time and frequency, and what is
  measured of all of them (``series_frames``, its first half;
  ``series_measure``, what its worker processes run, kept by ``series_pool``;
  ``source_fit``, a Gaussian and its errors)
- ``models``: analytic 2D models used for fitting; ``fit_shown``: the fit of a source, in a
  process of its own
- ``maps``: brightness temperature <-> flux density maps
- ``plasma``, ``radio_calculator``: the corona's plasma in numbers, and the other sums of the
  Solar radio calculator
- ``sun_of_image``, ``rotation``: the Sun at the time of an image, and where its rotation
  takes what is seen on it

Several images together:

- ``nearest``, ``companions``: which image of a folder goes with this one, and what belongs
  with it at the other frequencies and times
- ``differences``: one image less another, or divided by it
- ``contour_layers``, ``contour_mapping``: a contour set each, and its lines on another image
- ``layer_geometry``, ``resampling``: where the pixels of one image lie in another one, and
  its values there
- ``composite``: several images of the Sun in one picture (``composite_images``, read and kept;
  ``composite_rules``, what each is drawn with; ``colour_mixing``; ``composite_look``, drawing
  it; ``composite_pictures``, finished ones; ``composite_sorting``, which one several images
  make; ``composite_words``, what is said of it)
- ``composite_choices``, ``combine_choices``: the rows of the card Combine

How it is drawn:

- ``colormaps``, ``norms``, ``ranges``: the colormaps Matplotlib has not, matplotlib
  normalizations for display stretches (sqrt, asinh, ...), and the range of values
- ``radial_filter``: radial normalisation of coronagraph images
- ``display_resolution``: large images from a copy sized to the screen
- ``plot_style``, ``sun_artists``, ``still_name``: how the plot and its overlays look, the
  Sun's geometry on it, the names of its axes
- ``sky_view``: the view (zoom and pan) kept from one image to the one replacing it
- ``pictures``, ``small_pictures``: finished pictures made in worker processes, one or many

Files that are written:

- ``image_parts``, ``conversions``, ``sun_shift``: an image or a part of it as FITS, in
  another unit, frame or format, and with the Sun at its place
- ``figure_files``, ``figure_names``, ``figure_words``, ``figure_colours``: a figure as a file,
  what is written on it, and its colours
- ``outputs``, ``temp_files``: each written in full before it takes its place, and temporary
  ones removed
- ``casa_tasks``, ``immath``, ``imfit``: CASA tasks run in a subprocess; ``workers``: pools of
  processes

Submodules are imported explicitly (e.g. ``from .processing.rms import ...``);
this ``__init__`` imports nothing, so ``python -m`` runners stay lightweight.
"""
