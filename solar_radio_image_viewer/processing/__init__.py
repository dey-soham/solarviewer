"""
Image processing and computation for SolarViewer that does not depend on Qt.

Modules here must not import PyQt5 or matplotlib's Qt backend, so they can be
run in subprocesses, scripts and tests without a GUI:

- ``dependencies``: optional CASA / astropy imports and availability flags
- ``image_data``: read a Stokes plane's pixels from FITS/CASA images
- ``metadata``: extract and format image metadata
- ``stokes``: list the Stokes parameters an image provides
- ``rms``: RMS estimation and masking far from the Sun
- ``maps``: brightness temperature <-> flux density maps
- ``regions``: the pixels a region holds, and the statistics of pixels
- ``line_cut``: the values of an image along a line
- ``series``: the images of a folder in time and frequency, and what is
  measured of all of them (``series_frames``, its first half;
  ``series_measure``, what its worker processes run, kept by ``series_pool``;
  ``source_fit``, a Gaussian and its errors)
- ``models``: analytic 2D models used for fitting
- ``norms``: matplotlib normalizations for display stretches (sqrt, asinh, ...)
- ``sky_view``: the view (zoom and pan) kept from one image to the one replacing it
- ``immath`` / ``imfit``: CASA tasks run in a subprocess

Submodules are imported explicitly (e.g. ``from .processing.rms import ...``);
this ``__init__`` imports nothing, so ``python -m`` runners stay lightweight.
"""
