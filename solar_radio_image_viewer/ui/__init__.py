"""
Shared UI building blocks for SolarViewer: every module of the folder, by what it is for.

The program, and what is the same in every window:

- ``styles``: themes, palettes, design tokens, the stylesheet (``theme_manager``)
- ``looks``: the colormaps offered first, and how an image looks that no preset is for
- ``app``: the one QApplication every window runs in (``create_app``)
- ``app_keys``: F1, Ctrl+C on selected words, the keys from tab to tab
- ``focus_ring``, ``tab_order``, ``field_names``: the ring round what has the keyboard and
  what Enter does there, the order of Tab, what a field is called to who does not see it
- ``geometry``: window sizes that fit the screen (``fit_to_screen``)
- ``free_dialogs``: modal dialogs that move apart from their window
- ``popups``: how menus and lists look and come up, in every window (``start_popups``)
- ``tooltips``: how a tooltip is read and drawn
- ``garbage``: garbage is collected on the thread of the windows, and on no other
- ``qt_exit``: takes the windows down at exit before PyQt does

What is said, asked and saved, and what goes on:

- ``messages``: the way for each kind of message (``toast``, ``say``, ``fault``, ``Banner``);
  ``notice``: the card a toast is
- ``errors``: the message boxes, for what needs an answer; ``snug``: small windows that look
  like them, in which something is typed or copied
- ``background``: reads and conversions in a worker process, with Stop; ``beside``: what the
  window need not wait for (an image is saved)
- ``activity``, ``busy``, ``indicator``: saying that something is going on; the same with the
  wait cursor, for what the window itself is busy with; the busy pill, and the process that
  keeps it moving
- ``saving``: asking where a file goes, and showing where it is
- ``open_image``, ``open_window``: asking for files to open, and the window that does it
- ``recent_files``, ``previews``: what was opened last, and the small pictures of it
- ``file_facts``: when a file was taken and at which frequency, for the lists of files

What windows are made of:

- ``widgets``: labels, buttons, fields, sections, and the row of buttons at a dialog's foot
- ``controls``: the painted controls: switch, one of a few, slider, tool, block that unfolds
- ``card``: a card beside what it is the settings of (``Card``, ``Popover``)
- ``icons``, ``icon_fit``: package resource paths, theme-aware icons, and where a small one
  is put so that it is sharp
- ``item_delegates``, ``row_list``: the rows of lists: tick, icon, name, a word more; a list
  of things to go to
- ``value_rows``, ``header_table``: names with their values, and a FITS header, to be copied
- ``overlay_row``, ``level_chips``: something that can lie on the picture, and which of a few
  levels are drawn
- ``slider_field``, ``typed_position``, ``date_picker``: a number set by eye, positions as
  they are typed, a date and time
- ``searchable_combobox``, ``stretch_combo``, ``stokes_picker``: the choice of a colormap by
  its colours, of a stretch, of Stokes I/Q/U/V; ``product_names``: what their products are
  called
- ``conversion_control``: Jy/beam | K, RA/Dec | Solar XY
- ``folding_page``: a page that makes room for its blocks in a low window
- ``status_line``: what is under the pointer, and what the program says

Kinds of window:

- ``work_window``: the frame of a window that works on one thing; ``live_window``: settings
  beside the picture they change; ``file_viewer``: the window of its own for a kind of file
- ``batch_window``, with ``images_choice``, ``files_table``, ``batch`` and ``sun_preview``:
  a new file of each of many images ("Convert files", "Move the Sun to its place")
- ``download_window``, ``download_parts``: "Get data"
- ``plot_window``, with ``plot_moves``, ``plot_theme``, ``moved_plot``, ``painted_plot`` and
  ``value_axis``: what every plot has round it, how it is moved, its colours

Parts of the main window:

- ``document_tabs``: its image tabs, in the menu bar; ``rail``: the tools at the left
- ``empty_canvas``, ``start_page``: the start page, in the place of an image, and that of a
  window without images; ``first_steps``: seven cards on the window as it is
- ``command_palette``: the finder
- ``histogram``: the intensity histogram with the range draggable on it
- ``combine_card``, ``combine_rows``, ``sketches``: the card Combine, its rows, and what
  their small pictures are made of
- ``image_rows``, ``layer_list``: the page Images: a row for each image or picture, and a
  composite's
- ``timeline``, ``time_ruler``: the strip under an image, and the labels of its time
- ``picture_grid``: all the images of a series as small pictures
"""
