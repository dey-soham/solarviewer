"""
The window Light curves and spectra: what the images of a folder measure,
against time and against frequency.

- ``subject``: what is measured, taken from the pane the user works in: its
  files, how it reads them, its regions, the images they were drawn on and the
  line of its time-distance map; ``beside``: the folders of other frequencies
  next to its own
- ``measuring``: the numbers, found on a thread by the series engine
  (processing/series.py) and kept while the window is open
- ``model``: both together, with the frequency and the time range chosen, for
  the pages to show
- ``page``: what the pages have in common; a page a module: ``light_curves``,
  ``spectrum`` (with ``power_law``), ``dynamic_spectrum``, ``time_distance``
  (with ``speeds``), ``source_position`` (with ``places`` and ``name_spots``).
  A new one is a module with a ``Page`` of its own, and its name in
  ``window.PAGES``
- ``curves``: what those with curves against time have in common; ``map_page``:
  those with a map, ``time_map``: its numbers
- ``plot``: the curves on screen, ``map_plot``: the maps; ``along``: going
  along their axis from image to image
- ``output``: what a page shows as a table, a CSV file or a figure,
  ``save_figure``: that figure in the window of every figure
- ``measured_card``: the card "What is measured", which Change… opens
- ``window``: the window itself

What a page shows on the image is a layer there: ``tools/distance_line.py``.
"""
