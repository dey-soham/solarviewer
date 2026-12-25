"""
The Time series window: what the images of a folder measure, against time and
against frequency.

- ``subject``: what is measured, taken from the pane the user works in: its
  files, how it reads them, its regions and the images they were drawn on
- ``measuring``: the numbers, found on a thread by the series engine
  (processing/series.py) and kept while the window is open
- ``model``: both together, with the frequency and the time range chosen, for
  the pages to show
- ``page``: what the pages have in common; a page a module: ``light_curves``,
  ``spectrum``
- ``plot``: the curves on screen; ``output``: the same as a table, a CSV file
  or a figure
- ``window``: the window itself
"""
