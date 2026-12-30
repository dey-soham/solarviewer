# Contributing to SolarViewer

Thank you for helping. This guide covers how the code is organized and the
conventions it follows; the README describes what the application does.

## Setting up

```bash
git clone https://github.com/dey-soham/solarviewer.git
cd solarviewer
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
solarviewer            # or: python -m solar_radio_image_viewer.main
```

Before committing, run `ruff check solar_radio_image_viewer` and the tests of what you
touched; `python tests/run_all.py` runs them all, each file in a process of its own,
several at once. A test waits for what it looks at with `tests/waiting.until()`, not for a
number of milliseconds: on a busy computer that is too short. An error in a slot fails the
test it came in, and so does a box that nobody answers; `tests/faults.py` is for a test
that wants to see one. The rules
(`[tool.ruff.lint]` in `pyproject.toml`) catch undefined names, unused
imports and variables, bare `except:` and mutable argument defaults.

## Where things are

The package is `solar_radio_image_viewer/`; the README's *Project Structure*
lists every folder. In short:

| Folder | Holds |
| --- | --- |
| `viewer.py` | The main window and the image tab, which combines the mixins below |
| `core/` | What the main window is made of (see *The main window* below), and the tab's building blocks: rendering, canvas (pan and zoom), contours, file navigation, exports, remote mode |
| `tools/` | Interactive tools: regions and their statistics, ruler, profiles, fitting, Solar XY and K views, solar disk |
| `analysis/` | The window Light curves and spectra: a page is a module of its own; the numbers come from `processing/series.py` |
| `processing/` | Qt-free image work: reading pixels, metadata, Stokes products, RMS, measuring a series of images, CASA tasks |
| `dialogs/`, `ui/` | Dialogs, one module each; shared widgets, themes and helpers |
| `coordinates/`, `video/`, `remote/` | Helioprojective conversion and phase shift; Save video; SSH/SFTP access |
| `noaa_events/`, `solar_context/` | The Solar activity window; the archives behind it: regions, CMEs, indices, images |
| `pipeline/` | The tools that run as programs of their own: dynamic spectra, calibration tables, logs |

The image tab is `SolarRadioImageTab` plus one mixin per feature. Each mixin's docstring lists, under *Host attributes used*, what
it expects the tab to provide; keep that list up to date when a mixin starts
using something new.

## The main window

Everything has one place, by what it is for. Before you add a control, find
which of these it belongs to; there are no other bars.

| Part | Holds | Module |
| --- | --- | --- |
| The header | what is shown, and what it can be shown as; Combine; Save | `core/header.py` |
| The tools, at the left | what the mouse does on the image, and the zoom | `core/rail.py`, and the card of the tool in the hand: `core/tool_card.py` |
| The pages, at the right | how the image looks (Display), what is measured (Measure), going through the others (Time), what the file says (Info), what is in a picture of several (Images) | `core/display_page.py`, `measure_page.py`, `time_page.py`, `info_page.py`, `images_page.py` |
| The strip, under the image | all images of the folder in time | `core/timeline.py`, `ui/timeline.py` |
| All images, in the place of the image | the folder as small pictures, and what can be done with several of them | `core/overview.py` and the files beside it that begin so, `ui/picture_grid.py` |
| On the picture | notes of what is easily forgotten, with the way out of it | `core/picture_notes.py` |
| The menus and the finder | all of it, by name | `core/places.py`, `core/menus.py`, `core/window_commands.py` |

What the image on screen cannot have is not there, rather than greyed: no row for
the beam of an EUV image, no page Time for a single file. What cannot be done
just now, but could be, is greyed and says why. What is needed now and then is in
a closed block that says in its title what is set in it. Settings of one thing
are a `ui/card.Card` beside it, which acts at once and takes back with Esc.

## Conventions

**Axes.** Image planes are indexed `[x, y]` (CASA's order) and drawn
transposed (`imshow(data.T)`). A region of interest and the noise box are
`(x1, x2, y1, y2)` in those pixels. FITS data read with astropy is `[y, x]`:
transpose it when it joins the viewer's planes. Pixel *i* reaches from
*i* - 0.5 to *i* + 0.5, and a region holds the pixels whose middles it holds:
`processing/regions.region_pixels` is the one place that says which, and
`statistics` there the one list of numbers about them.

**Stokes planes** are found by their labels (`processing/stokes.py`), never
by position: an image may hold only I and V. Derived products (L, Lfrac,
Vfrac, ...) are computed once, in `stokes_product`.

**FITS or CASA** is decided by `is_fits()` and `is_casa_image()` in
`processing/fits_io.py`; don't test file extensions by hand. Open a FITS image
by its `readable_image_path()`: compressed files, and those whose axes have
names or units of their own (`processing/solar_axes.py`), are read from a copy
that CASA and astropy both understand.

**What a header says** is read in one place for the whole application: when an
image was taken by `processing/image_meta.header_time()`, its frequency by
`plane_frequency()` there, what took it by
`processing/instruments.image_source()`, the planes of a cube by
`processing/planes.py`, and which units it can be converted between by
`flux_scale()` (how many Jy/beam a unit is: `processing/maps.jansky_per_beam()`).
No list of keywords or units of your own.

**The file and its views.** Solar XY and K are views of the file the user
opened (`tools/converted_view.py`). Name, save beside, or hand on
`pane.source_path()`, never `pane.imagename`: that may be a converted copy in
the temporary folder, or one fetched from a server
(`core/file_navigation.ServerImage`).

**A series of images** is read and measured by `processing/series.py`, in
worker processes: don't open the images of a folder one after the other in a
feature of your own. While images are played, what passes over a pane are
finished pictures (`processing/pictures.py`), the same to the pixel as the
pane's own: whatever is new on an image has to be drawn in both, or
`Player.why_not()` says why that image cannot be played.

**What is marked on an image** (the view, regions, annotations) goes to the
next one as `processing/sky_view.py` has it: at the same pixels in RA/Dec, with
the Sun's middle in Solar XY, and at the same pixels in images that follow the
Sun's rotation themselves (`series_frames.turn_along()`). Where the pixels are of
another size, as at another frequency, it is at the same place on the Sun.
Between images taken from two places in space (`layer_geometry.two_places()`) it
goes over the Sun's surface. In Solar XY it goes straight from the image the user
put it on, however many steps ago (`core/marks.py`): from image to image a little
would add up. What an image has no place for is `away`: neither drawn nor
measured, and back on the first image that has one. The curve under the image,
the pictures that pass, Light curves and spectra and Save video
(`video/region.py`) ask the same functions.

**Large images** of 4096 × 4096 pixels are why some things are done in one way
only. An image's plane, `[x, y]`, lies in memory column after column: go through
all its values with `ravel(order="K")`: row after row takes up to ten times as
long. The logarithmic stretch is `processing/norms.log_norm()`, not Matplotlib's
`LogNorm`. What a worker process keeps for the next image goes 30 s after its
last job (`processing/series_pool._let_go()`).

**Where the Sun is** in an image in RA/Dec is said by
`coordinates/observer.sun_axes()`, and for many images at once by
`sun_seen.suns_seen()`: in the image's own RA/Dec, where a catalogue would have
it. Nothing else may: astropy's `get_sun()` and its GCRS have the aberration of
light in them, which is not in images, and are 20″ beside these. Some files have
it all the same, and their headers tell: `own_sun()` knows GCRS, what SolarViewer
up to 1.4 wrote, and three pipelines (SIMPL, P-AIRCARS, MeerSOLAR) that have the
Sun where it would be for the Earth's centre, most of them on the reference pixel.
One that does the same belongs there too. `layer_geometry.turn_to_2000()` goes from
an image's own RA/Dec to J2000. What SolarViewer did to a file, `left_by_earlier()`
reads from its HISTORY, step by step, and says what its RA/Dec are by now: as it
came, with the aberration, or of 2000. Each conversion and each move writes a line
with the version in it, which no version up to 1.4 did, nor in ORIGIN. The lines
that all this goes by are `telling()`: a CASA image and a session keep these. A
CASA image keeps what the pipelines' headers say, too, and what tells of 1.0 to 1.3
once its ORIGIN is CASA's (`image_meta._said_of_the_sun()`). An
image in Solar XY is drawn as it is, and `beside_the_sun()` knows those that an
earlier version converted 20″ off. A new way of making such files needs a line of
that kind, and one of `EARLIER` or `KINDS` in `tests/test_one_sun.py`, which takes
an image of each kind through every part of the program that asks where the Sun is.

**Images on one another.** Where the pixels of one image lie in another,
whatever their coordinates and wherever they were seen from, is worked out by
`processing/layer_geometry.py` alone, never by converting a file. Several
images in one picture are a composite, whose engine has no Qt:
`processing/composite.py` (what it is made of, and its picture) with
`composite_images.py` (reading them), `composite_rules.py` (from which value to
which each is drawn), `composite_words.py` (what is written about it, always
from the numbers it was drawn with) and `composite_look.py` (all that as
Matplotlib artists). In the window (`core/composite.py`) `pane.composite` is None or
a composite, which never changes: `pane.set_composite()` puts another in its
place. The pane keeps one image of its own, and the cursor, statistics,
regions, fits and data exports are of that one. What needs the colours of the
one image asks `pane.why_no_colours()`, or needs `ONE_IMAGE_NEEDED` in the
menus. What a choice of files makes together is sorted out by
`composite_sorting.composite_of()` alone, which of its images is the pane's own by
`companions.own_image()`, and what a followed folder brings to it by
`core/composite_following.py`. A composite that plays or is filmed is painted by
`composite_pictures.composite_picture()`.

**What a pane is set to** comes back with a session. A feature that keeps
something new about a pane registers it with `core/session.pane_entry()`: how
it is saved, how it is put back.

**What follows a pane**, such as a window beside the main one, listens to
`pane.content_changed` and `window.pane_changed` and looks again, instead of
being called from each place that changes something. Events are processed while
an image opens, and while a window asks the user something, such as where to save
it. What comes by itself and changes what is shown (a timer, a queued signal, a
file that has arrived, an image that another window sends) waits for both: it
goes through `ui/busy.when_free()`, or asks `is_free()` and tries again. And a
window can be closed while it waits for work: ask `sip.isdeleted(self)` before
you touch it again. A pane or a page of panes is there for a while after it was
closed, without its images: for these ask `closed`, too.

**CASA tasks** (exportfits, importfits, ...) run in a separate process
through `processing/casa_tasks.run_casa_task`, with their arguments passed
as JSON. Never build Python source or shell commands from file names. What only
names something must not load CASA, which takes a second at the start of a
program: `processing/stokes.py` can be imported without it.

**Processes of our own** (a tool, a script that imports the package) are
started with `utils/own_process.own_environment()`: they then run the same
SolarViewer as the one that starts them, also from a checkout that is not the
installed one.

**Long work.** Everything that says the application is busy goes through
`ui/activity.py`; add no spinners, wait cursors or polling loops of your own.
Work that does not need the GUI thread leaves it. CPU and CASA work (reading
an image, converting one) runs in a worker process through
`ui/background.run_in_background()`, and work that only waits (a server, a
copy, a program) on a thread through `run_in_thread()`: the window keeps
drawing, and work that takes more than a second shows a card whose Stop ends
it. Handle `Cancelled`. Work that knows how far it is says so there
(`wait_for(…, so_far=…)`): no wait has a dialog of its own. Process jobs are
module-level functions without Qt (from `processing/` or `coordinates/`). What
the window need not wait for, such as saving an image, goes on beside it
(`ui/beside.Beside`): a function without Qt, on a thread, that waits for its
parts with the same calls and is told beforehand all that it is to know of the
window. Work that must stay on the GUI thread (drawing, building windows) goes in
`ui/busy.busy("Drawing…", self)`, which gives the wait cursor and a pill saying
what is happening; a small process of its own (`ui/indicator.py`) keeps the pill
moving while the GUI thread is held up. For work in a QThread use
`begin_activity(blocking=False)` or `track_thread()`, with `stop=` where it can
be ended early and `update(done=…, total=…)` where it is known how far it is: the
pill then says how long it still takes. Inside a window there are `Spinner` and
`ActivityLabel`. Keep the QThread itself (in a set of its class, say) until its
`finished` signal, not until its own signal that the work is done, and give it
no window for a parent, which would take it along when it is closed: Qt aborts
the application when the object is deleted while the thread still runs. Garbage
is collected on the GUI thread alone (`ui/garbage.py`): do not call
`gc.collect()` on another one, where PyQt5 can crash over it.
A pool of worker processes is ended with `processing/workers.stop_at_once()`:
Python otherwise waits for its running job before the program can end. It waits
for the threads of a `ThreadPoolExecutor` in the same way: several threads that
ask a disk or an archive are started with `processing/workers.on_threads()`
instead (those that ask a server over SSH end with its connection). What
waits in an event loop of its own asks `ui/qt_exit.closed_by_interrupt()`, for
Ctrl+C in the terminal. At a start that ends the program at once: what is
written then and nothing could use cut short (CASA's tables, Matplotlib's list
of fonts) goes between two `LoaderThread.ends_when` (`main.py`), the second with
`""`. The processes that a window starts never look for newer CASA data
(`start_worker()`, `own_environment()`), for they can be ended at any moment.
Batch work over many files runs in worker processes with
`ui/batch.BatchRunner`, in a window that derives from
`ui/batch_window.BatchWindow`, so the window stays responsive and Stop works at
once.

**Messages.** Log with `logging.getLogger(__name__)` rather than `print`;
records reach the window **Messages of SolarViewer** and
`~/.solarviewer/logs/solarviewer.log`.
What the user is told has one way for each kind (`ui/messages.py`): `toast()`
for what is done and has a result elsewhere (a file saved, a region deleted,
with Undo; `copy_picture()` copies a picture and says so); `say()` for the
status line, which has only what is not to be seen anyway (that an image was
loaded is); and `fault()` for what went wrong, in the banner of the window where
it happened, until that is put right or closed: "sun.png could not be saved: the
disk is full", with the way out as its link. `not_saved()` has the one for
another place, and `not_opened()` is for a window that could not be made. What it
is `about` (the picture of a pane, a session) takes it away once that works after
all: `clear_fault()`. Of files that are saved side by side each says when it was
`begun`: one that is there does not take away that another is not. Why
comes from `utils/reasons.why_failed(error)`, which has the same words for the
same fault wherever it is met; `str(error)` is for the log. Work that was
stopped says so, and how things are then: "Stopped: nothing was saved". Where a
message ends in a command to type, no full stop follows it: `reasons.ended()` and
`together()` see to that. A box
stops people, so it is for a question only, `ui/errors.ask()`, before something
would be lost: the title asks, the message says what would be lost, and the
buttons are verbs ("Delete them", "Keep them"). When a
fallback changes a result (a guessed position, a skipped step), say so in the
status bar instead of failing silently. A name that is not ours (of a file, a
server, a column) may hold `<b>` or `&`: it goes into a tooltip through
`ui/widgets.as_typed()`, and a label that shows one is set to plain text.

**Commands.** What the main window can do stands in one table,
`core/places.py`: what a command is called, where it is, its keys, and the
everyday words somebody may look for it by. The menus, the finder (Ctrl+K), the
list of keys and every text that says where something is take it from there:
write `menu_path("save figure")`, never the place itself. What gets another name
or place gets it in that one line, and a row in `core/moved.py` keeps the old
one, for **Where is it now?**. A command that needs an image, a region or an
annotation says so in `core/menus.py` (`needs`), and is then greyed without one,
with the reason in its tooltip and in the status bar when its key is pressed.
`core/keys.py` has the keys and gestures that are no commands. Tests hold these
lists against the window, and see to it that no key does two things.

**A window that works on one thing** (writes files, gets data, shows a plot of
its own) is a `ui/work_window.WorkWindow`: what it works on in the head, its
result at the left, at most seven rows and closed blocks at the right, and a
foot with what is going to happen and one main button. The module says how to
fill it. A viewer, which makes nothing, is a `ViewWindow`.

**Other windows** open once and come back when they are asked for again
(`core/window_dialogs.py`); a tab's settings windows through
`settings_window(name, make)`, which go with their tab. One with work under
way has `work_to_stop()`, which says what closing it stops, and
`stop_work()`: closing SolarViewer asks one question for all of them.

**Archives.** A list fetched from an archive (`solar_context/archives.py`) is
`""` or empty when the archive has nothing for that day, and `None` when it
could not be had. The two are told apart as far as the screen: "no flares" and
"the list could not be fetched" are different news. The downloaders raise
`ArchiveError` or `ArchiveUnreachable` for the second. Why a request failed is
said by `utils/network.plain_reason()`, and `folder_links()` tells an archive's
empty folder from a page that came in its place, such as a network's sign-in.
`patience(seconds)` there is the time limit of a request, which gives up on a
server that is not there long before, and `once_more(ask, …)` asks one that hung
up a second time. A downloader calls `prefer_ipv4(host)` first, as there are
networks whose IPv6 leads nowhere. Files by FTP come from `FtpServer`: Python's
own does not understand what a phone's network makes of an answer. Several
archives are asked side by side (`processing/workers.on_threads()`).

**Servers.** Each answer of a server takes as long as the way there and back, on
a slow connection half a second, and SFTP needs several of them to list a folder
or to read a header. What concerns many files is asked by one command
(`remote/at_once.py`), and by SFTP where the server runs none; tests count the
answers with the server inside the process (`tests/ssh_standin.py`).

**Files the user keeps** get their name from `ui/saving.ask_save_path()`, which
starts in the folder of what was saved last, whatever it was, adds the extension
that was left out and asks before a file is replaced. (A dialog of its own does
the same with `save_folder()`, `remember_folder()` and `may_replace()`.) The name
proposed says when and what, of an image `telling_name()`. What is saved is what
was shown when it was asked for: nothing takes its place while the dialog is open
(above). What a window is still reading does come in, though: take what is to be
saved from it before, unless it can only become more complete, as the numbers of
a curve do. Files are written through
`utils/whole_files.whole_file(path)`, which gives them that name once they are
complete, and what a server sent is looked at with `check_whole()` before. A
download that can be stopped leaves two kinds of files: halves, which have the
number of its process in their names (`whole_files.WRITER`), so that only its own
are removed, and whole files that came only to be made into something, which
`utils/left_files.py` tells from somebody's own, so that they still make way for
the result of the next download. What was saved, and where, is said with
`toast()` over the image, which nobody has to close.

**Commands in a terminal** take their options from
`utils/command_line.command()`: one help, `--theme` and `--version` for all. One
that shows a window hands it to `crash_handler.look_after()`: without that, PyQt
ends the program at the first error in a slot.

**Exit.** At exit PyQt destroys the windows Python still owns, and Python
code that runs during that teardown can crash it (`ui/qt_exit.py` says why).
An event filter installed on the whole application must come off first:
pass its removal to `ui/qt_exit.before_qt_exit()`.

**Look.** Colours, type sizes and spacing come from `ui/styles.py`: style a
widget by its class or a role (`setObjectName`; `ROLES` lists them, each with what
it is for), not with a stylesheet of its own or a literal colour. A line that explains is
`ui/widgets.hint()`; words that lead somewhere are a `link_button()`, and they alone
have the pointing hand; a button that is an icon alone is an `icon_button()`, with its
name and its keys in the tooltip, and the "…" at the end of a row a `more_button()`;
a switch that the program sets, so that nothing follows
from it, is set by `ui/controls.show_state()`. Enter in a field never presses a link,
nor Stop: a second Enter would. One sign has one meaning everywhere: the accent as a
ground is the main action, or "on"; a soft ground is what is chosen; the accent
as text goes somewhere; an outline is where one types. There is one main action
in a window. What cannot be a role (a painter, a plot, rich text) reads the
palette through `themed(widget, style)`, so it follows a theme change; plots in a
window use `ui/plot_theme.py`. The window's font has figures of one width, so
numbers stand under each other as they are; the monospace font is for what a
file or a computer says (`set_mono(widget)`, or `mono_font(points)` where it is
painted: a font set on a widget is overruled by the stylesheet). Icons are drawn
from one family by their name (`ui/icons.set_icon(button, "ruler")`), and take
the theme's colour by themselves. A page of controls that may need to scroll is a
`ui/widgets.ScrollPage`. Windows of their own process start with
`create_app(theme)` like the main one. Dialogs end in `ui/widgets.button_bar`,
the main action last. A place that has nothing to show yet says how to fill it
(`ui/widgets.empty_page`).

**On the screen and in a file.** The picture in the window is drawn for the
screen (`core/screen_plot.py`): small quiet numbers, no title, lines with a dark
edge. What leaves the program is a figure, and looks as figures of SolarViewer
did before: its colours are those of `processing/figure_colours.py`, whatever the
theme, and a test holds them. Change neither to suit the other.

**Other people's computers.** Lengths on a figure are in points, or multiplied
by `figure.dpi / 100`: on a scaled display a figure has more pixels to the
inch, not more inches. What is drawn does not depend on the user's own
matplotlibrc: a process that draws starts through
`processing/workers.start_worker()` or calls `plot_style.reset_settings()`.
A field for a number is a `ui/widgets.DecimalSpinBox`, or a line edit given to
`take_comma()`: the decimal sign is a point whatever the system's language,
and a typed comma becomes one.

**Words.** Oxford English: colour, centre, metre and catalogue, but normalize
and polarization; Matplotlib's own *colormap* and *colorbar*. Commands and
labels in sentence case, tools by common nouns ("the dynamic spectrum
viewer"), "folder" rather than "directory". One name for one thing, in windows, messages,
`--help` and documents: a window is called what its command is called in
`core/places.py`; a *picture* is what one sees (a `pane` in the code), an
*image* the data, a file; the *noise box* is where the noise is measured (`rms_box`);
the *strip* is what is under the picture (`timeline`); a difference is from *the
first image*, or from another by its time (`base`); what the program chooses
by itself is *Automatic*, of one or many *One for all* or *Each its own*; the ends
of a range are *Lowest* and *Highest*; times are in UTC, and the view beside
RA/Dec is Solar XY. Counts, sizes of files and durations are written by
`utils/words.py` and `utils/sizes.py`. `ONE_NAME` in
`tests/test_documents.py` has the names that are no longer used. What gets
another name in a window beside the main one has its row in `IN_WINDOWS` in
`core/moved.py`.

**Numbers in words.** How many there are of something is written by
`utils/words.counted()` ("1 channel", "1,200 channels"), a power of ten by
`superscript()`, and how long something takes by `duration()` or `roughly()`, all
there, as are several names in a sentence, `listed()`, and a long one, `shortened()`;
the size of a file by `utils/sizes.size_text()`, how much of it has come by
`progress_text()`, and where it is by `utils/words.told_path()` (the home folder as ~). A number to be read is written by
`dialogs/form.readable_number()`, with the sign for a minus; one that is copied or
written into a file has a hyphen, as programs read it.

**Settings and files.** Read a setting with
`utils/saved_settings.saved(key, default)`: a value that another version, or a
slip in the file, left in a form it cannot be read in is the default then, and
no reason not to start. Temporary files go in a folder of the process that
nobody else on the computer can read (`processing/temp_files.session_folder()`,
or `private_folder()` for what stays while a tab is open) and are removed when
their tab closes (`SolarRadioImageTab.cleanup`), or at the next start if the
process was killed. Text that a user or a header gives goes through
`processing/plot_style.drawable()` before Matplotlib draws it: a slip in TeX
is then drawn as typed.

## Pull requests

Keep each pull request to one change, describe what it fixes or adds and how
you checked it, and include before/after screenshots for visible changes.
