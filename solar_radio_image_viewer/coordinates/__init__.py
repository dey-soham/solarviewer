"""
Coordinate-system conversions for solar radio images.

- ``helioprojective``: RA/Dec <-> helioprojective (HPC) conversion
- ``move_phasecenter``: shift the image phase center onto the Sun; ``sun_centre``: where the
  Sun is seen in an image
- ``observer``, ``sun_seen``: where the telescope of an image was and the Sun as it saw it,
  for one image and for many at once
- ``sky_grid``, ``same_place``: an image on the pixels of another one: on the sky, and by the
  Sun
- ``sun_globe``: heliographic longitude and latitude on an image

Submodules are imported explicitly; they load CASA/sunpy, so this
``__init__`` imports nothing.
"""
