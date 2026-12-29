"""
Video creation from sequences of FITS/CASA images.

- ``creator``: frame rendering and encoding (``create_video``)
- ``dialog``: the window Save video (``VideoCreationDialog``), made of the
  rows, blocks, preview and worker in ``ui``
- ``frame_data``: the image of a frame, as the main window shows it
- ``coordinates``, ``titles``, ``overlays``, ``annotations``, ``lightcurve``,
  ``utils``: frames in other coordinates; their titles; solar disk, beam,
  grids and scale bar; the main window's annotations; the light curve; contour
  layers
- ``composite``, ``frame_difference``: frames of several images, and of one less another
- ``region``: the part of its images a video shows, and the box of its line plot
- ``output``: the files a video is saved as; ``remote_video``: images on a server

Submodules are imported explicitly; this ``__init__`` stays empty so that
multiprocessing workers importing ``video.creator`` don't pull in Qt.
"""
