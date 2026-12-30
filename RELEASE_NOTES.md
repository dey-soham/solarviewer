# SolarViewer Release Notes

## Version 2.0.0

*   **New**: the window itself. What the mouse does is at the left, how the image looks and what is measured on it at the right, the folder it is of under it, and nothing else. A start page to begin from, an example to practise on, first steps on your own image, and one button for everything that puts images together.
*   **Nothing is lost**: every command of 1.4 and of 1.3 is there, with the key it had. Its name or its place may be another: **Help > Where is it now?** takes the old one and shows the new.
*   **Better throughout**: every window, message, icon and word was gone through again, in the dark theme and the light one.

### Coming From an Earlier Version
*   **Where Is It Now?** in the menu Help lists what the commands were called, in 1.3 and in 1.4, and what they are called now. Type the old name; a click on the row points at the place in the window. What the other windows had is in the list, too, under headings. **Find a command…** (Ctrl+K) takes the old names as well, and the programs of the terminal (`viewds`, `viewlogs`).
*   **Menus**: There are nine, by what you want to do: File, Edit, View, Image, Measure, Time, Combine, Tools and Help. None has more than fifteen rows, each shows the keys, and what cannot act now says why.
*   **Keys**: All are as they were but two. Space, which drew the picture again in 1.3, plays the images; Enter still draws it again. And while the whole image is shown, the arrow keys go through the images, Left and Right in time, Up and Down in frequency; once you have zoomed in they move the image as before. New are D for the difference, Ctrl+F to find an image, Ctrl+V for a path you copied, Ctrl+0, Ctrl++ and Ctrl+- to zoom, I to put the panel away and ? for the list of keys.
*   **Solar X in Images in RA/Dec** is 20″ larger than in any earlier version, a fiftieth of the Sun's radius: those put the Sun's centre as much too far west. This holds for images as CASA and WSClean make them; positions in those of the pipelines SIMPL and P-AIRCARS change by up to 9″, in those of MeerSOLAR by up to 29″. To correct a Solar X that you noted from an image of CASA or WSClean, add 20″. Images in Solar XY are as they were, also those that an earlier version converted. Under "Put Right" below stands why, and which files to make again.
*   **Files and Numbers**: But for that, figures, exported images, region files and tables are what 1.4 wrote. The size of a file is counted in thousands everywhere (kB, MB, GB), as the file managers do it; the downloaders and the files of a server counted in steps of 1,024, so the same file may seem a few per cent larger. The numbers of a region have plainer names on the screen (Peak, Noise, Dynamic range) and in what you copy; their order there, and names and order in files and scripts, are the old ones.
*   **What Comes Out Differently**: A dynamic spectrum that is cleaned keeps the front of its bursts, and its figure shows the mean of the samples in each pixel instead of one of them. The key of an image's own contours names their levels. Images that play are drawn each in its own range, as when you step; 1.4 kept to the range of the first of them, and **Same range for all images** gives them one that suits all. A new video has larger letters and one range for all of its images; with settings saved by 1.4 it is the same, byte for byte.
*   **The Icon** of the program has a clear ground now, at every size. For the one in the desktop's menu run `solarviewer --install` once more.
*   **Settings** of 1.3 and 1.4 and the sessions of 1.4 are read, and an earlier version can be used beside this one with the same settings. A composite saved by 2.0 with an image that stays at every step, or with a colormap of its own, cannot be read by 1.4.

### The Window
*   **More Room for the Image**: It takes 37% of a window of 1440 × 900 pixels, 28% before, and stands still while you step, zoom or play. Its time and frequency are in the line over it, not in a title on the picture; saved figures have their title as before.
*   **Tools at the Left**, with their names: Move, Region, Ruler, Profile and Annotate, and under them the zoom. After a region is drawn the mouse moves the image again, or the region with a drag in it, unless **Keep drawing** is on, on the card of the tool.
*   **Pages at the Right**: Display, Measure, Time and Info, and Images while there are several in the picture. The panel can be made wider, or put away with I.
*   **The Strip Under the Picture** has every image of the folder in time, with the light curve and a mark on the brightest. A strong burst no longer flattens the rest of the curve.
*   **On the Picture**: The solar limb is dashed, grids are quieter, and contours, regions and the beam have a thin dark edge that shows them on every colormap. With **Move** chosen, the pointer says what a line is. This is the screen alone: figures are drawn as before.
*   **Full Screen** (F11) shows the picture alone, with its time, frequency and day beside it.
*   **Tabs** are there from the second image on, and say time and frequency. A click with the right button on a recent file opens it in a tab of its own. The window opens as large as it was closed.
*   **Folders of Frequencies With One Image Each** have the strip as well, with the frequencies to go through.
*   **Files of One Moment**, as one observation cleaned in several ways: what their names have of their own stands in the line over the picture, on the tabs and in **All images**, and in the name proposed for a figure.
*   **A Time You Type** can be `13:26`, `13:26:41.7`, `1326` or have its day, `2023-03-10 13:26`, in every window. What cannot be read is said at the field.
*   **On Wayland With Two Monitors** menus, lists and cards open at their button on either screen. A window that is open already comes to the front when it is asked for again, which it could not do there before.
*   **What Went Wrong** stands where the image would be, with what to do about it, and not in a box to press away. What was done is said at the foot of the picture for some seconds, with **Undo** where there is something to undo, and so is what Undo and Redo took back.

### Beginning
*   **Start Page**: Open, Connect to a server, Get data or Try an example; under them the files and sessions you opened last, as small pictures with time, frequency and folder.
*   **Open…** (Ctrl+O) is one window for images, CASA images, dynamic spectra, regions and sessions. It shows time and frequency beside each name, a small picture, and what the header says. A folder of images opens as one, and so does a folder of frequencies. Where another window wants a folder of images, this one asks for it, with **Use this folder**.
*   **Files With Something Wrong** are told of in **Open** before you open them: cut short, and by how much, empty, or still being written. A folder opens at its first image that is whole, and of several paths that you copied those that are there open.
*   **Help > Try an example** makes a burst of 72 images at three frequencies and its dynamic spectrum. They are made up, and say so. The example has a tab of its own, and what you draw on it stays there.
*   **Help > First steps** shows the main things on the window itself, on your own image, on a few small cards.
*   **Find a Command** is a field at the right end of the menu bar. It takes everyday words ("brighter", "subtract"), an image's time or number, and settings.

### How an Image Looks
*   **Colours**: The list of colormaps has a search and shows each on the image while you go through it. The looks of AIA, HMI, LASCO and others are in the same list.
*   **Range**: The buttons are Full, 1–99% and 0.1–99.9%, and **More** has the others. The one you choose holds for the next image, too. **Same range for all images** is one switch in place of three, and finds a range that suits them all. Numbers you type are for the image you see; to have them for all, press Enter in one of the two fields and turn the switch on, or press **Keep** under it.
*   **EUV Images** open brighter: between 1% and 99.7% of the values above 0, and not up to the brightest pixel.
*   **K and Solar XY** are grey for an image that lacks what they need, a beam, a frequency, a time or a telescope, and say which. They could be pressed and ended in an error.
*   **What Lies on the Picture** has a row each: beam, solar disk, solar grid, coordinate grid, contours and scale bar. The settings of each are a card beside its switch that acts at once; Esc takes back what was changed.
*   **Even Out the Fall-Off With Distance**: Its ways are called Divided by the median, σ from the median (NRGF) and σ from local mean (FNRGF). The settings of a video saved by 1.4 are read as before.
*   **Contours** of another image follow in time: with each step the image of its folder that is nearest is taken, and the key says how far off it is.
*   **Title, Labels and Fonts** are set in a small window beside the picture, which draws each change.

### All Images
*   **All Images** (O), **Overview** before, shows the whole folder at once, each picture as large as fits, in order of time or by time and frequency. The brightest is marked, and so are those that seem broken. The one under the pointer is shown larger, with its peak. Type a time or a number to go to it.
*   **What You Select** can be put side by side, made into a composite, a figure or a video, or stepped through alone: the foot of the page has a button for each. Its range is found from the images selected, so that no burst is cut off. Side by side, images whose brightness differs say that each is drawn in its own range, and one click gives them the same.
*   **By Time and Frequency** is there about a second after it is asked for, with ten thousand images, too. It took 25 seconds.

### Measuring
*   **The Page Measure** opens by itself when a region is drawn, and its numbers change while it is dragged. It gives the place of the peak, and a click on a number copies it with all its digits. With **Move** the region goes with a drag in it, as long as all of it is in view; with **Region** a drag in it draws another one there.
*   **Fit a Source** (Ctrl+G) fits at once and draws the ellipse on the picture. The fit follows the region and the image, and a saved session has it again. A background that came out far below what is there makes the flux too large: the page says so.
*   **Ruler and Profile** show their length and their curve at the line, whose ends can be dragged. The profile follows the images, keeps an earlier one in grey, and fits a Gaussian.
*   **The Noise Box** is put on the picture and dragged to where there is no source.
*   **The Page Info** says when, where and with what the image was taken, and the Sun's centre, distance, radius and angles at its time.
*   **Annotations** have a card beside them in place of a window, and the arrow keys move them.

### Combining Images
*   **One Button, Combine** (C): a composite, images side by side, or a difference. It lists what can be made of the images there are, and says why not of others.
*   **Side by Side**: this time at every frequency, which then go on to the next time together, or before, now and after, in one click; **With other images…** takes files. Three images can stand in a row. An EUV image beside a radio image is upright, at the same scale.
*   **Differences**: D shows the last kind and goes back to the image. A label on the picture says what is taken away. **Minus the first image** takes the first in time, and no longer the one that was chosen last; another can still be chosen, and its time stands over the picture.
*   **An Image of Another Kind** opened while one is there offers to go on top of it, beside it or in its place. If the folder has an image nearer to it in time, a line says so, and a click goes there.
*   **The Page Images** has all that is in the picture. A layer taken out comes back with **Undo**, and an EUV image under contour lines can have a colormap of its own.

### Saving
*   **Save Figure…** (Ctrl+S; Ctrl+E as well) has a large preview, sizes drawn as they are (a column, a page, a slide), and the rest in blocks that say what is set in them. The images selected in **All images** and those side by side are saved as one figure in the same window.
*   **Names** of figures, videos and sessions begin with time and frequency: `2023-03-10 13.25.00 UTC 110.74 MHz.png`.
*   **An Image Is Saved Beside Your Work**, as FITS or CASA image, in K or in Solar XY: you can go on to other images meanwhile, or stop it, which leaves nothing half written. A figure that is being saved can be stopped, too.

### Saving a Video
*   **Save Video…** (menu File) begins with what the window shows, and draws the picture at once as the video will have it. Seven rows are enough for most: times, what is shown, brightness, speed, size, what stands around the image, and the file. The rest is in blocks under them, each of which says what is set.
*   **One Range for All Images** is how it begins, so that brightness can be compared from picture to picture. Broken images do not count for it, and a line says how many there are: those whose peak is more than ten times that of both images beside them, taken within 25 seconds.
*   **While It Is Made** you see its pictures, how long it will take, and **Stop**. Then **Open video** and **Show in folder** are there.
*   **Its Name** says time and frequency, and it goes to the folder of your last video. Letters are as large as a slide needs them.

### New Files of Many Images
*   **Convert Files…** (menu Tools) does in one window, and in one run, what three did: K or Jy/beam, Solar XY or RA/Dec, Stokes planes by themselves, FITS or CASA images. It says how many files you will get, what they are called and where they go, and beforehand why an image cannot be had in K or Solar XY.
*   **Move the Sun to Its Place…** (Ctrl+P), **Solar phase centre shift** before, shows the image under a ring that is the Sun's true place, before and after, and says how far it is from it. The Sun can be dragged into the ring by hand, and a folder moved each image by its own shift.
*   **A Run That Was Stopped** goes on with **Convert the rest**. What became of each file stands in the table; what failed is first, with the reason and **Try again**.
*   **Solar Radio Calculator**: seven sums on one page, each of which folds. Frequency, beam and time of the open image stand in the fields and go along from image to image, until you type something else. Every value is copied with its unit by a click.

### Dynamic Spectra
*   **A First Page** says what a dynamic spectrum is and leads to a file, a server, the archives, an example, or to making one from Measurement Sets. The spectra you opened last are there as small pictures with their bursts.
*   **Interference No Longer Hides the Sun**: A file opens in colours that leave out the channels with interference. The buttons for 0.5–99.5% and for the full range are beside it. A range set by hand holds for the file it was set in.
*   **Clean** is one switch for interference and background together, from **Gentle** to **Strong**. **Steps** has the two apart, with the masks; the settings act at once.
*   **The Front of a Burst Stays In**: The search for interference took it out, 28% of the burst in the example, as it rises as steeply as interference comes on. Now sharp edges are left in where a burst rises; the panel says so, and a link takes them out all the same.
*   **Spectra of One Channel** were an empty plot. Now they are drawn, and **Show the light curve** is one click away.
*   **Zoomed In**, the window says which part of the file is in view, and a click with the right button copies the time, the frequency and the value there, shows the curves through it, or masks its channel.
*   **Drift**: Draw a line along a burst, or click its two ends. It gives heights in solar radii beside the rate and the speeds, and can be saved as a table.
*   **At This Time** leads from the pointer to the image of that time, to Solar activity and to Images of the Sun. An image of another day is no longer shown for it; the window says of when the images are.
*   **Save Figure…** offers sizes for a paper or a slide, with a preview. The names of the times no longer run into each other in a figure one column wide.

### Dynamic Spectra From Measurement Sets
*   **You Will Get**: Once the data is chosen, the window (**Create dynamic spectra** before) says how many times and channels the spectrum will have, how large the files are, where they go and how long it takes, with a picture of what the data covers and what your ranges take of it.
*   **Seven Settings** are enough for most: where it runs, the data, the bins of time and frequency, the baselines, the product and the file. The others are in three blocks that say what is set in them. Terms are explained where they stand.
*   **While It Runs** it says in plain words what it is at and how long it will still take; the log is one click away. Then the plot is there, and **Open it**.
*   **On a Server** a job goes on when the window is closed. The next time a card says how it stands, and offers what suits: **Follow it**, **Get the result** or **See why**.
*   **Files** are those of 1.4 for the same settings, byte for byte.

### Light Curves and Spectra
*   **The Window That Was Called Time Series** (Ctrl+Shift+T) says in its first line what is measured, and **Change…** beside it sets images, frequencies, times and regions. Its pages are Light curves, Spectrum, Dynamic spectrum, Along a line and Position of the source, and only those that these images can give are there.
*   **What a Broken Image Does**: One that stands out ten times over those beside it no longer flattens every curve. It is marked at the edge and named under the plot, and can be shown, or left out of means and fits.
*   **In the Dynamic Spectrum of Your Images** those that stand out of all others have an arrow, and their times are named below: a broken image is not taken for a burst.
*   **Names Stand at the Curves**, the value under the pointer can be read, and a click goes to that image. A fit says how sure it is in words: "no clear change" where the slope is less than twice its error.
*   **Save Figure…** is the window you know from the image; **Save numbers…** writes the tables of 1.4. Where a broken image is left out of the mean of one region and not of another, the table of the mean spectrum has a column of image counts for each.
*   **At This Time** leads from the image you are at to Solar activity, to Images of the Sun and to the archives' dynamic spectra.

### Every Plot
*   **The Same Hands Everywhere**: In light curves, spectra, profiles, histograms, the X-ray curve and calibration tables scrolling zooms at the pointer, a drag moves, a double-click goes closer, and a drag with the right button marks a part to zoom to; along time any drag does while all of it is in view. Backspace goes back to the view before, Shift+Backspace forward again, and a button shows the whole plot. This was Matplotlib's toolbar, which only some of the plots had. A double-click over light curves showed all times, and a drag with the right button stretched the axes of a dynamic spectrum.
*   **Saved Alike**: Each window with a plot has **Save figure…**, with sizes for a paper, a slide and the screen. The profile over the picture and the histogram of a region can be saved, too, as a figure and as numbers.
*   **What Can Be Read**: Times stand as 13:25, 13:26 and no longer run into each other in a figure one column wide. More than seventeen names of curves are no longer cut off. A value with a gap on both sides is a dot, and a curve that you point at in the list stands out.
*   **Waterfall of a Calibration Table**: The amplitudes of X and Y had each a range of their own beside one scale, which was that of Y. Both go by the scale now.

### Data From the Archives
*   **Get Data** is one window with a side for solar images and one for dynamic spectra. Opened from an image it begins with the one image nearest to it in time, and a line of ticks shows every other there is. It says beforehand how many files come, how large they are and where they go.
*   **While It Downloads** the main window says how far it is. Then the image nearest to yours opens, and can be put on top of yours at once.
*   **A Time Without Data** is no dead end: links lead to a day, a station or an archive that has some.
*   **Solar Activity** fetches a day as soon as it is chosen. Two lines say what was on at the time of your image, and every event leads to its spectrum, to your nearest image, to its place on your image and to the pictures of that time. Active regions can be marked on your image, and a picture of the Sun of that day goes under it with one click.
*   **Images of the Sun (Helioviewer)** opens with the one picture nearest in time to your image and says how far from it that is. **Put under my image** makes a composite of the two, **Beside it** shows them side by side. A movie of the time around it comes second. The list has the instruments that have images of that day, each with what it shows.
*   **Out of Step With the Archive**: Being offline or an archive that does not answer is said once, with one **Try again**, and what was fetched before is still shown.

### Files on a Server
*   **Connect to a Server** has your saved servers as cards: one click connects. A new one needs an address, a user name and a password, or **Use a key instead**; port, gateway and name are folded away.
*   **What Goes Wrong Is Said in Plain Words** with the way out beside it: a wrong password, a name that is not known, no answer, a key that has changed. Before the first connection you are asked whether it is the right computer, and told what to compare its key with.
*   **The Same Window as Open** shows the files of the server, with times, frequencies and what folders hold. A whole folder opens at once: the first image is fetched, the others as you go to them. What is fetched is kept on this computer, and the window says how much that is.
*   **A Lost Connection** has a banner with **Connect again**; what is open stays open.
*   **Ctrl+O** always opens files of this computer, also while you are connected. Ctrl+Shift+R leads to those of the server, and a switch at the top of the window goes from one to the other.

### Calibration Tables and Log Files
*   **Calibration Tables** finds out by itself what kind of table it opens. **Over frequency**, **Over time**, **By antenna** and **Waterfall** are the views (keys 1 to 4), each with amplitude, phase or both; Ctrl+F finds an antenna. **One scale for all** shows which antenna stands out. The plots zoom and move as the image does, and **Save figure…** has the sizes for a paper or a slide.
*   **Log Files** has the levels side by side, marks what you search for, can fold long lines, and follows a log that is being written.

### Preferences, Messages and Help
*   **Preferences** (Ctrl+,) has pages, and what you change acts at once. New in it are the range that images open with, how many images are worked on at once, and one folder to save in.
*   **Storage** in the menu Edit, **Manage cache** before, says what SolarViewer keeps on this computer, how much room it takes and what comes back by itself. Each kind has a button to clear it.
*   **Messages of SolarViewer** (Ctrl+L), **Log console** before, can show warnings or errors alone, finds a text and has the times in a column.
*   **When Something Goes Wrong**, the window says first what is still there, and after a crash it offers **Restore what was open**. **Help > Report a problem…** shows the whole report, and you can change it: SolarViewer sends nothing by itself.
*   **Opening a Session** leaves what is open where it is. Its images come in new tabs, unless you choose **Replace what is open**.

### Speed
*   **Going Through Images** in K or in Solar XY keeps the window busy for less than half the time: each image is converted first and drawn once. It was read, drawn as it is in the file, converted, and drawn again.
*   **What You Do Most** is quicker than in 1.4. On one laptop the next image took 0.16 s in place of 0.24, a new range 0.07 in place of 0.10, a second image beside the first 0.5 in place of 0.8, and the other theme with three tabs open 0.6 in place of 1.8.
*   **The First Change to Solar XY** took 6.5 s on a laptop busy with other work, and takes 1.6 there: what it needs is loaded a second after an image has opened.
*   **Windows**: **Save video**, **Light curves and spectra**, **Solar activity**, the dynamic spectrum viewer and the calibration tables open in about half the time.

### Put Right
*   **The Place of the Sun** in images in RA/Dec was taken 20″ too far west by every version so far. Solar X was 20″ too small, and Solar Y up to 3″ off, also in files converted to Solar XY; the solar disk, the grids, and contours laid over an image in Solar XY were as far off. The position used had the aberration of light in it: the Earth's motion makes the Sun appear 20″ from its true place. CASA and WSClean take that out when they make an image.
*   **Files That an Earlier Version Made**: Images that it converted to Solar XY keep the Sun 20″ beside Solar X = Y = 0 (those of SIMPL and P-AIRCARS up to 9″, of MeerSOLAR up to 29″). Convert the images again; the settings of **Solar disk** say when a file is one of these. Region files in Solar XY that it saved from an image in RA/Dec lie as far beside what they mark: draw the regions again, or add 20″ to their Solar X. Files in RA/Dec that 1.3 or 1.4 converted from Solar XY, or moved the Sun in, are known by their header, and SolarViewer has the Sun right in them; in another program they lie 20″ beside other radio images. But an image of SIMPL that 1.3 took to Solar XY and back, or one of P-AIRCARS or MeerSOLAR that 1.3 or 1.4 did, no longer says where it is from: the Sun is about 20″ beside in it (up to 9″ in one of MeerSOLAR). Make it again. Those of 1.0 to 1.2 can be up to two pixels off by faults of their own: make them again. CASA images in which an earlier version moved the Sun do not say so, and files that its `move_phasecenter` wrote with `--ra` and `--dec` say that the Sun was moved to its place, which it was not: SolarViewer cannot tell either from others, and has the Sun 20″ off in them. And an earlier version has the Sun 20″ beside its place in the files in RA/Dec that this one makes.
*   **Images of SIMPL, P-AIRCARS and MeerSOLAR**: These pipelines have the Sun's centre where they compute it, on the reference pixel in the images that they have centred on it, and there it is taken to be now. It was up to 9″ beside that place, and up to 29″ in images of MeerSOLAR.
*   **RA/Dec of 1950**: The solar disk, light curves, differences and videos of such images had the Sun 0.7° beside its place, and the pointer was as far off in an image beside one of 2000. The axes said J2000; they say B1950, and the fields for the place of a region have those of 1950 there, too. (Where an image has RA/Dec of the year it was taken in, as some older ones of the Sun do, these fields and the Sun's centre on the page **Info** name that year, J1991.5.) The conversion to Solar XY was right in 1.4, but for the 20″ above.
*   **Move the Sun to Its Place** of a folder whose images follow the Sun, by what one of them shows, gave each the place that the Sun had in that one: 2.5″ beside its own for each minute between the two. Each moves as far as that one now, from where it is. Make such files again.
*   **Regions off the Limb** that you drew on an image in RA/Dec came back beside their place, or not at all, after an image from another spacecraft. They are where you drew them.
*   **Contour Levels in K** were multiplied again at each step to the next image. They stay as you typed them. In **Save video** a range and levels that you typed are converted with the unit; they kept their numbers.
*   **An Image Without a Time** among others had the time of the one before it. It says **No time** now, and has the name of its file in **All images**.
*   **Names of What Is Saved**: A curve or a comparison that was kept open got the name of the spectrum opened after it, and an image or movie from Helioviewer that of the instrument still loading. Each has its own name now.
*   **An Image That Came In Behind an Open Save Window**, asked for from the spectrum viewer, say, was saved under the name of the one before it. It waits now until the window is closed.
*   **A File Written Again** since it was opened was saved as it had become, unseen. Now you are asked whether to read it again first.
*   **Fast Load** changed two things that it should leave alone: the noise box came back a pixel beside its place, and a fraction (Lfrac, Vfrac) was saved with some pixels more than without it.
*   **Headers With an Odd Line** are read, as AIA images of level 1 have them: such an image had no time and no place on the Sun. A LASCO image whose history has tabs can be shown in RA/Dec. A FITS file with a letter like ö or ° in its header opens; CASA cannot read one, and that was taken for a lack of memory.
*   **A Number Still Being Typed** as Max, Min or Gamma counts for what Ctrl+S saves. The one before it was saved.
*   **A Full Disk** is said wherever something is saved. A short video that no longer fitted on it was said to be saved, was cut short, and could take the place of a whole one.
*   **Started With `&` in a Terminal**, SolarViewer stood still with all its windows once **Solar activity** made the first picture of a movie.
*   **A Region With Nothing to Fit**, blank or all of one value, says so at once. The fit ran for up to 19 seconds there.
*   **A Range Typed in the Dynamic Spectrum Viewer** was taken for the next file as well, which could be all black.
*   **A File That Does Not Open**: It is said what is wrong with it: cut short, and by how much; still being written; empty; or a web page that was saved under the name of an image.
*   **Folders**: One link that leads round in a circle, or into a folder that is closed to you, no longer keeps the images beside it from opening; hidden files that macOS leaves on a disc (`._name.fits`) are not taken for images; and a CASA image can be saved as FITS where the name of a folder has brackets.
*   **K or Solar XY** stays chosen from image to image. The choice was lost once a conversion was stopped, and after an image that is in K by its own file.
*   **Your Own Files Stay**: An EUV image whose name has no ending, and an archive that you had put there, were deleted when a download had made use of them.
*   **Names That Are Not UTF-8**, from an old disk, say: a dynamic spectrum with such a name did not open, and with one such file or folder among the tabs no session was kept.
*   **A Label Near the Edge** of the image is whole in a figure, where its letters are larger than on the screen.
*   **Closing SolarViewer** while it looked through a large folder on a slow disk left its process at work until the disk had answered for every file. It ends at once.

## Version 1.4.0

The names below are those of 1.4: **Help > Where is it now?** has the new ones.

*   **New**: composite images, a timeline that plays a folder with its light curve, the planes of a cube, difference images, time series and dynamic spectra of the images, a Sun grid and other overlays, an export window for figures, an overview of a folder, sessions and a command palette.
*   **Put right**: numbers and positions that 1.3 gave wrong. Read the next four sections if you measured with it.
*   **Better throughout**: every window was gone through, for its looks, its words and what it does when something fails.

### Results That Change: The Image
*   **For Whoever Measured With 1.3**: These four sections say what it gave wrong, or in another way, and how far off it was.
*   **Images That Are Turned**: Images with a roll of their own (raw HMI, SOHO, STEREO) were converted between RA/Dec and Solar XY as if north were up, up to 1,900″ off. The conversion agrees with SunPy's now, to a tenth of a pixel. Coordinates of images described by a CD matrix, or with turned pixels that are not square, were up to half a degree off, and lengths measured on the latter up to twice or half as long. Images with SOLAR-X and SOLAR-Y axes, such as LASCO's as the archive has them, were shown and measured without their roll: with SOHO upside down every position had the opposite sign.
*   **Gaussian Fits**: In Solar XY the position angle was mirrored, and the size without the blur of the beam wrong with it: 309 × 117″ for a source of 270 × 190″. The flux of Stokes Q, U and V was 0, and so was that of an image in K. Where the pixels are not square the size was up to 15% off. Fits of Stokes I in RA/Dec and Jy/beam were right.
*   **Contours in σ**: σ was not the RMS shown but that of a band of their own, up to 9% lower in LOFAR images, in videos too. An RMS box set before the contours were switched on was left out, and one chosen in their own settings was dropped with the next image: in two examples the levels were 28% and 21% too low.
*   **Contours of Another Image**: Contours of a STEREO or Solar Orbiter image over one taken from Earth lay beside their source, some 140″ for STEREO-A in March 2023 and more the farther apart the two are. They lie on it now, as SunPy has it. Between two RA/Dec images of different times they follow the Sun; they stayed at their place among the stars.
*   **Brightness Temperature**: Images in mJy/beam were 1,000 times too hot in K. A channel cut out of a cube, or a cube whose reference channel is not its first, was converted at the frequency of the reference channel, which also stood in the title: the 60 MHz channel of a cube that begins at 20 MHz came out 9 times too hot.
*   **Regions**: A region holds the pixels whose middles it holds. Upright rectangles took in up to a pixel more on each side, and the position under the cursor was up to one pixel beside the value shown.
*   **Regions in Solar XY**: A region stays at its place on the Sun when you step through images that are all of one place in RA/Dec, and so do annotations and a zoomed view. They kept their pixels, through which the Sun moves 2.5′ an hour. In EUV cut-outs that follow the Sun's rotation they stay on the active region, as before. On an image that another spacecraft took they lie on the same part of the Sun's surface; a region that is behind the Sun there comes back on the next image that shows its place.
*   **Regions at Other Frequencies**: A region stays at its place on the Sun, and as large, when you step to an image whose pixels are of another size or number. It kept its pixels: with pixels of 20″ after 30″ it covered less than half the area.
*   **Colorbars**: With the stretches Square root and Arcsinh, and with a gamma other than 1, each colour of the colorbar stood beside the number of another value. The images themselves were right.
*   **Times**: Times in TAI, TT or GPS are given in UTC: an HMI image was 37 s late. The date a file was written is never taken for that of the image.
*   **Day and Time Apart**: Where a header has the time apart from the day (TIME-OBS), or the day alone, as AIPS writes it, the Sun was taken where it was at 0:00: positions in Solar XY, the solar disk and the phase centre shift were up to a degree off, 35′ for an image of 14:30. An image with the day alone is not converted now, and SolarViewer says why.
*   **A File Written Again** under its name, such as `latest.fits`, kept the time and the frequency of the one before in its title, and the solar disk with them, also after **Reload**. The pixels and the axes were right.
*   **CASA Images With a Mask**: The pixels that the mask leaves out, such as those of tclean beyond the primary beam, were counted with the 0 that is stored there. Where the RMS box reached into them the RMS was too low, and the dynamic range up to twice too high.
*   **Solar Disk**: On images from SOHO, STEREO and Solar Orbiter the disk, and circles in solar radii, had the size the Sun has from the Earth, in videos too: 1% too small for SOHO, 2 to 6% for STEREO-A, up to 8% too large for STEREO-B, and less than a third of its size for Solar Orbiter at 0.3 AU. A disk placed by hand went back to the middle with the next image.
*   **Beam**: On images whose north is not up, that are mirrored, or whose pixels are not square, it was drawn as if they were upright and square.
*   **Value Under the Cursor**: After a step to the next image from the keyboard, or to another Stokes product or unit, the readout kept the value of the image before until the mouse moved.
*   **Ratios and Polarization Angle**: In Solar XY the limit round the Sun lay round the middle of the image, wherever the Sun was in it, and about 20 March beside the Sun, which could itself be blank.
*   **Radial Filters**: On images in RA/Dec they were centred on the reference pixel instead of the Sun: 1.5 pixels off in a series of LOFAR images, 7′ after three hours of one pointing.
*   **RA/Dec of 1950**: Such images were converted to Solar XY, and laid over others as contours, as if they were of 2000, 0.7° beside their place.

### Results That Change: Files
*   **Solar Phase Centre Shift**: The Sun's centre was rounded to a whole pixel, so positions in shifted images are up to half a pixel off on each axis: 11″ with pixels of 22″. In a folder, images with pixels of another size or number than the reference image's got its pixel for the Sun all the same, which put the Sun minutes of arc from its place. They are left out now, with the reason. What the shift moved out at one edge came in again at the opposite one: that strip is blank now.
*   **Stokes in the Batch Tools**: The files for Q, U and V that Solar phase centre shift made, and Transform coordinates to RA/Dec, held all the Stokes planes, I first. Make them again if you read them with a program that takes the first plane.
*   **Region Files**: A CASA region file saved while an RA/Dec image was shown in Solar XY had the pixels of the turned copy on screen: in a LOFAR image it lay over a degree beside the source. An ellipse from an image whose pixels are not square held other pixels in CASA than in SolarViewer.
*   **CASA Images of Solar XY**: Those made by Convert image format, and sub-images saved from the Solar XY view, were placed near RA 0h, Dec 0° instead of at the Sun. Make them again.
*   **One Stokes Plane in Solar XY**: An image of Q, U or V alone that was exported to Solar XY opened as Stokes I. Its values are right.
*   **SDO Images in RA/Dec**: An AIA or HMI image turned to RA/Dec has the Sun where SDO saw it. 1.3 put it up to 57″ from there, about where it is seen from the Earth's centre, so files of the two versions do not lie on each other. To lay an SDO image over a radio image in another program, convert the radio image to Solar XY.
*   **Downloaded STEREO and SOHO Images**: EUVI images that were summed on board, such as those of 1,024 pixels, came out 4 or 16 times too bright. EIT images that the archive has only as level 0 were 3,600 times too large, dated almost two minutes late, and upside down for about half of each year since 2003. Download such images again.

### Results That Change: Videos
*   **Region and Line Plot**: In Solar XY they stay at their place on the Sun. They kept their pixels, through which the Sun moves 2.5′ an hour in images that are all of one place in RA/Dec: the light curve of a steady source in a box of 10′ was a third too low after two hours. Through images whose pixels are of another size or number, as those of another frequency, they measured another part of the sky.
*   **Follow Solar Rotation**: The region follows in all images in Solar XY. In those with SOLAR-X and SOLAR-Y axes (EIT, LASCO), or whose header does not say where they were taken from, it stayed where it was, up to 9″ an hour behind. A region that has gone behind the limb is not measured any more: 1.3 went on with the place on this side that has the same Solar X and Y.
*   **Difference Movies**: Images in RA/Dec were subtracted pixel by pixel while the Sun moves through them by 2.5′ an hour: after half an hour a source 3′ wide that had not changed left a bright and a dark side, each of half its brightness. They are laid on each other by the Sun now. Differences of images seconds apart, or whose pointing follows the Sun, were right.
*   **A Part of the Image**: With a recent Astropy (8.0) the axes had the coordinates of the image's lower left corner instead of those of the part. The picture was right.
*   **Annotations** stay on what they mark, as in the main window. In images that are each pointed at the Sun they kept their RA and Dec, and in EUV cut-outs that follow the Sun's rotation their Solar X and Y.

### Results That Change: Dynamic Spectra, Calibration Tables and Helioviewer
*   **Cleaned Spectra**: The header gave even steps from the first channel to the last, also across a gap or between bands of other channel widths: 102.6 MHz for the 75.0 MHz channel of an RSTN spectrum. The same held for times with a gap, and a part saved alone kept the start and end of the whole file. The tables of times and frequencies in the file, which SolarViewer reads, were right.
*   **RFI Flagging**: The channels on both sides of a blank one were flagged at all times, and so were the samples beside a gap in a burst. With one channel in ten blank, a fifth of the good samples was missing from the cleaned file. Clean such spectra again.
*   **Divided by the Background**: Spectra in decibels came out upside down, and channels of mostly zeros had values up to 10²⁴, in cleaned files too. Such channels are blank now.
*   **Image at Cursor** opens the image that was being taken at the time clicked. Of images less than a second apart it opened one up to 1.25 s too early and said "0 s from"; where the header has the exposure, it opened the next image for a time in the second half of one.
*   **Times in Other Units**: Times that a spectrum's table gives in milliseconds, minutes, hours or days were read as seconds: an hour given in minutes stood as one minute, and drift rates came out 60 times too high. The numbers beside the colorbar are the values at their places: they were rounded to three digits.
*   **Create Dynamic Spectra** left out about one channel in eighty when its own frequency was typed as the end of the range, and a row's own time likewise. RSTN spectra have the receiver's own frequencies; they were rounded to 0.1 MHz. In the picture saved beside the FITS file the channels at the edges of a gap were drawn to its middle. Measurement Sets of the same times and channels in one folder, such as a calibrator's beam beside the Sun's, are averaged into one spectrum, which 1.3 did not say: the window names them before the run now.
*   **Calibration Tables**: The rows of a table were taken for its antennas, and the frequencies of its first spectral window for all. In the view Median difference phases were up to 360° off where the antennas' phases pass 180°, and the fit to a crossphase file took in flagged channels. The closure phases of a bandpass table were sums of three antennas' phases, which say nothing about the calibration: that view is gone.
*   **Helioviewer**: Flares, regions and the radio field drawn on SOHO images were 1% off, and the field loaded for **Radio map** up to 1.7%. Archive images whose header has a CD matrix came out of **Use in viewer** at a quarter of their size in arcsec, unless they were taken whole. The field of an image in Solar XY that reaches east of the Sun's centre got a wrong edge: **Radio map** asked for one a hundred times too wide. A base difference exported from a part of the range without its base frame had the part's first frame subtracted. Over a whole day the band under the picture leaves out short flares, and says now how short.

### Composite Images
*   **Several Images in One Picture** (C): Press C over an image, or the button at the right end of the bar under it, and choose what to make of it: every frequency of the folder at that time, each in a colour of its own; the radio sources over an EUV image, with a coronagraph image round both; the contours of every frequency; three times, or three EUV channels, as red, green and blue; Stokes I with the polarization coloured by its sign.
*   **Each in Its Place on the Sun**: Images of different sizes, coordinates and spacecraft are put together by what their headers say, to a fraction of a pixel. An image that is missing, or was taken at another time, is named, with how far off it is.
*   **A Key With the Numbers**: Beside the picture stands every image with its colour, its peak and, where it was taken at another time, how far off that is. It also says what the colours and the contours begin at.
*   **Layers**: The inspector lists the images with their values under the pointer. Hide one or show it alone, give it another colour, take it out; set from what part of the peak on there is colour and where the contours lie; compare all of them on one scale in brightness temperature.
*   **It Goes Along**: `[` and `]` take every image to its next time, Space plays the composite, and **Create video…** films it. In a folder that is followed, an image that comes late joins it. C shows the one image in its own colours, in the same view, and the composite again.

### Timeline
*   **The Images in Time**: A strip under the image has the images of its folder, each at the time it was taken, with their light curve. Click to go to an image, or drag along and they pass as you go; rest the pointer there for a small picture with its time and value.
*   **Play** (Space): Shows the images one after another, up to 25 a second (large ones as fast as they can be read), in one range of values, so that their brightness can be compared, or each in its own (**One range** in the **…** menu), as for a burst that is many times brighter than the Sun before it. Zoom, or change the colormap or the Stokes product, while they play. Shift+drag marks a part to play alone.
*   **Light Curve**: Peak, mean, flux density, peak brightness temperature or RMS, of the whole image or of the selected region. In Solar XY a region stays at its place on the Sun from image to image; in RA/Dec it has the same pixels in every image, or, where those of another frequency have another size, the same place on the Sun.
*   **Several Frequencies**: In a folder with images at several frequencies the strip has those at the one on screen. Its menu, Alt+Up and Alt+Down go to another, to the image nearest in time, with the view, the regions and the part marked to play; images that play go on there. Where each frequency has a folder of its own (`FREQ_110.74MHz`), they go from folder to folder, on a server too.
*   **Follow the Folder**: Images written into the folder are added once they are complete, and each new one is shown while the last is on screen. One that is written again under its name is read again.
*   **Quick Steps**: `[` and `]` show the next image at once, and a held key goes through a folder without waiting for each. With **Frame stepping** on, the panes of a compare page go along, each to its image nearest in time.

### Overview
*   **A Folder at a Glance** (O): **View > Overview** shows all images of the folder as small pictures, each with its time, in the colours and over the part of the sky the pane shows. Enter or a double-click goes to that image.
*   **Times and Frequencies**: With images at several frequencies there is a row for each and a column for each time: a burst that drifts down in frequency is seen as a diagonal.
*   **Where the Burst Is**: In **Times**, put the brightest images first, or those that changed most since the one before. All the images of a frequency are in one range, so that their brightness can be compared, or each is in its own. A range you set by hand is that of all of them.
*   **Go On With a Selection**: Compare up to six images in the panes of a new tab, put the frequencies of one time, or three times, into one composite, make a figure of up to 24 for a paper or a video of them, or copy their names.

### Cubes and Difference Images
*   **Planes of a Cube**: An image with several channels or times has a control under it, "Channel 3 / 64 · 102.30 MHz". Its arrows, or `,` and `.`, step through the planes with the view, the regions and the display as they are; press the name to go to a number, a frequency, a wavelength or a time. Only the first plane could be seen before.
*   **Difference Images**: **Image > Difference** shows the image minus the one before it (**Running**, or **Running over…** so many images or seconds), minus a base, or divided by it. The title names both times, and `[` and `]` go on from difference to difference. In RA/Dec the two are laid on each other by the Sun, which moves 2.5′ an hour there. EUV cut-outs that follow an active region are compared pixel by pixel.
*   **Played Like Images** (Space): The times of a cube, the channels of one that is alone in its folder, and the differences of a folder. **Create video…** films the planes of a cube, too.
*   **One Plane Alone**: **File > Export image as > Plane of the cube…** saves the plane shown, with its own frequency or time, as FITS or as a CASA image. A difference saved as FITS opens as one again.
*   **Everything Measures What Is Seen**: The value under the cursor, statistics, regions, profiles, fits and exports are those of the plane and of the difference on screen.
*   **No Wrong Differences**: Images of another size, unit or pointing, or without the Stokes product on screen, are not compared: the image itself is shown, and the status bar says why. A running difference keeps to one frequency; a base at another is subtracted, and the title names both.

### Time Series
*   **Time Series Window** (**Tools > Time series…**, Ctrl+Shift+T): Measures all images of the open folder, or all planes of a cube of times, in the background, beside the main window. It follows the image you work with: another folder, Stokes product or region shows there by itself.
*   **Light Curves**: A curve for each region and for the whole image, or for each frequency: peak, mean, flux density, brightness temperature, RMS or noise, linear or logarithmic, as measured or divided by the median.
*   **Spectrum**: The same against frequency, at the time on screen or averaged over several, with a power law fitted to the band you choose, its index and error. Also over the channels or wavelengths of a cube.
*   **Dynamic Spectrum**: The images at all frequencies as a map of time and frequency, of the whole image or of one region: the dynamic spectrum of a source by itself. Linear or logarithmic, as measured or divided by the median of each frequency. Click on it, and the image of that time and frequency is on screen. It opens in the dynamic spectrum viewer, and is saved for it as FITS.
*   **Time–Distance**: Draw a line on the image, along the way of a burst or a jet, and see what passes along it in time. It is shown as measured, as a running difference or divided by the median. A line drawn over a track there gives its speed in the plane of the sky in km/s, with the error.
*   **Source Position**: Where the source in a region is in every image, how far from the Sun's centre and how large, with the speed of a straight line through the places, which can be shown on the image. Every value has its error, the size is without the beam, and the window says when the source jumps or is cut by its region.
*   **Linked Both Ways**: The image on screen is marked in the plots. Click a point, drag the mark or use the arrow keys to go to another.
*   **Regions Follow the Sun**: In a series in RA/Dec a region, or the line of a map, stays at its place on the Sun, also in images of another size. In cut-outs that follow the Sun's rotation it stays on the active region.
*   **Take It Along**: A CSV file that says what was measured and how, a figure for a paper, or the numbers on the clipboard.

### Overlays and Calculator
*   **Sun Grid**: Heliographic longitudes and latitudes on the disk, Stonyhurst or Carrington, as the image's observer saw them on that day: also for STEREO and Solar Orbiter, and on RA/Dec images.
*   **Scale Bar and Compass**: A bar of a round length that fits the zoom, in solar radii, minutes or seconds of arc, or Mm; north and east, and in RA/Dec the Sun's north.
*   **Plasma Levels**: Circles at the heights where the corona's plasma frequency is the image's frequency, or half of it, in the density model you choose.
*   **Contours of Another Image**: The legend says at what frequency and when that image was taken, and how long before or after the one shown, also while images play and in each frame of a video.
*   **Solar Radio Calculator** (Tools menu): Plasma frequency, density and height; the speed of a burst's source from its drift; resolution, Jy/beam and K, and solar flux units; the Sun's angular radius, P, B0 and L0 on a date. It takes the frequency, beam and date of the image shown, and names the source of every formula.

### Figures
*   **Export Figure…** (Ctrl+S): Shows the file as it will be, and asks what it is for: one or two columns of a paper, a slide, or as on the screen, light or dark, with text of the size you set. All panes of a compare page become one figure, with letters, one name for each axis and one colorbar where the ranges agree. PDF, PNG, SVG or TIFF; a PDF or SVG keeps text as text.
*   **Copy Picture** (Ctrl+C): **Image > Copy picture** puts the image as it is shown on the clipboard, at twice the resolution of the screen.
*   **Copy as Python**: A short script with astropy and Matplotlib that draws the same picture from the file.
*   **Region Files**: **Image > Regions** opens the region files of DS9 and CASA, and saves all regions in RA/Dec or pixels, for DS9 in Solar XY, too. **File > Export region as** saves one alone.
*   **Table of Regions**: With more than one region the Statistics tab lists them all with their numbers, to copy or to save.
*   **Right-Click Menu**: On the image, what one wants at that spot: copy its coordinates or its value, centre there, a region's numbers.

### Sessions and Command Palette
*   **Sessions**: **File > Save session…** keeps what is open, as you arranged it: tabs, panes, ranges, colours, overlays, contours, zoom, regions, annotations, the line of a time–distance map with its speeds. It opens again from the File menu, by dropping it on the window or with `solarviewer burst.svsession`. Saved in the folder of its images, it can be moved or given to others with that folder.
*   **Nothing Lost in a Crash**: After a crash the next start offers **Restore what was open**. **File > Reopen last session** brings back what was open when SolarViewer was last closed, and Preferences can open that at every start.
*   **Command Palette** (Ctrl+K): Type a few letters to find any command of the menus, a switch, a Stokes product, a colormap, an open tab, a recent file or an image of the folder. What cannot be used now says why.
*   **Start Page**: A tab without an image shows what you can start with, and the files opened last, each with a small picture.
*   **What's New** (Help menu): The main things of this version, each with a link that does it in the main window.

### The Image in the Dynamic Spectrum
*   **Where the Image Is**: A dynamic spectrum opened from SolarViewer (Apps menu) shows the time and the frequency of the image on screen, and of every image of a compare page. The marks move along as you step or play.
*   **Drag the Line**: SolarViewer's images pass as you drag, and it stays at the one where you let go. With **View > Follow the image** the part of the spectrum shown moves along by itself.
*   **Image at Cursor**: Shows the image that was being taken at the time clicked, at the frequency nearest to the one clicked: also one in the folder of that frequency, or the channel of a cube. If all your images are of another time or day, the status bar says of which, and none opens.

### The Image and Its Display
*   **Titles, Axes and Colorbar**: "2023-03-10 13:25:00.3 UTC · 110.74 MHz", with the Stokes product when it is not I, and the instrument for other images: SDO/AIA 171 Å, STEREO-A EUVI 195 Å, SOHO LASCO C2. Axis labels are as precise as the zoom needs, large values are counted in a power of ten ("10⁶ K"), and the colorbar is as tall as the image.
*   **Log Stretch**: Noise and negative values are drawn in the lowest colour instead of as holes, and the scale starts at a thousandth of the Max when the Min is zero or below.
*   **HMI and MDI**: Continuum and Doppler images open in a range and colours of their own; both were drawn in the magnetogram's range, the Sun a white disk.
*   **Images of Other Observatories**: Those of the Nançay and Nobeyama Radioheliographs, EIT, Hinode, TRACE, Yohkoh, GONG, SOLIS and ASO-S are in Solar XY, with the solar disk, the Sun grid and the conversion to RA/Dec. Maps of the Sun's surface have Carrington longitude and latitude at their axes, which said Right Ascension and Declination.
*   **Beam**: Drawn as a point source looks in the image, also where north is not up, and that of the channel shown in a cube with a beam for each.
*   **Contours**: Why contours are not drawn is said beside the switch, not in a box at every redraw. σ levels use the RMS box, which is drawn on the image while you choose it and can take the region you drew. Contours of another image, such as radio on EUV, are there at once; its file was converted first, which took seconds. Of a cube you choose the channel.
*   **Inspector**: Everything on the Display tab shows without scrolling on a 900 pixel high window. **Plot style…** is beside Overlays; **Fast load**, **RMS box…** and **Reload** are in the Image block. A click on a switch's name switches it, everywhere.
*   **Linked Panes**: Linking a pane again, **Sync all**, and switching on **Zoom & pan** or **Intensity range** bring the panes to one part of the sky and one range at once. A pane that keeps its own range, or has nothing to step to, says why at its link button.
*   **Tabs**: Images of a series can be told apart: a tab shows the time and frequency when the file name is too long for it. Tabs can be dragged into another order and closed with a middle click, a right-click renames one, and an arrow beside the **+** lists them all when they do not fit.

### Regions and Measuring
*   **Undo**: Ctrl+Z and Ctrl+Shift+Z for regions: drawn, moved, resized, turned, renamed, edited, imported, deleted. Linked panes share it.
*   **Regions Stay**: A region that an image does not reach is there again on the next that does; it was deleted for good.
*   **Statistics**: Every table has the same values in the same order, with the number of pixels and of blank ones, and says when Fast load has read only a part of them.
*   **Ruler and Profile**: Zoom and pan while you measure; the lines stay on the image and on the sky when you step on. The profile's CSV file has the pixel and the sky position of each value.
*   **Gaussian Fit**: Gives the size as FWHM, the position in Solar XY too, and says in plain words why a fit failed.

### Solar XY, K and Exports
*   **Views, Not Copies**: Solar XY and K are views of the file you opened. Going back shows the file itself, and Compare, Create video and the metadata take the file, where they took a temporary copy. The range, the RMS box and the contour levels go along into the new unit. An image that cannot be converted, because it has no time or no beam, is shown as it is, and the next ones of its folder are in Solar XY or K again.
*   **Exports**: Start in the image's folder, under a name made from its (`sun_hpc.fits`, `sun_TB.fits`, `sun_region.fits`). Regions of an ellipse or a turned box are blank outside it.
*   **Nothing to Close After an Export**: What was saved, and where, is said over the image for a few seconds, with a link to its folder, instead of in a box.
*   **Batch Tools**: Solar phase centre shift, Transform coordinates, Convert units and Convert image format share one window. It asks once whether to replace the files that are there; no image is ever written over by its own result, and Stop leaves none half written. Images in a folder with square brackets in its name were not found.

### Opening Images
*   **A Faster Start**: The first image is on screen after 1.9 s instead of 2.3 s, on the laptop it was measured on.
*   **Large Images**: Stepping through images of 4096 × 4096 pixels, such as those of AIA and HMI, is more than ten times as fast: 20 of them pass in 1.2 s, where it took 17 s. A video of them is made in half the time, with half the memory.
*   **Several at Once**: `solarviewer a.fits b.fits folder/ spectrum.fits` and a drop of several files open each where it belongs, a dynamic spectrum in its viewer.
*   **A File That Does Not Open Changes Nothing**: The image shown stays, with its name and its range, and the message says what the file is: a Measurement Set, a calibration table, a table, an empty folder.
*   **New Files Are Found**: Next and Last look at the folder again for images written since, and pass over dynamic spectra, files that cannot be read and files still being written.
*   **Compressed Files**: `.fits.gz` and `.fz` images are in the Open window's list and keep their coordinates, beam and frequency.
*   **Image Metadata**: FITS and CASA images say the same things in the same words. The Header tab has the comments, and a field that finds a line at once.

### Windows, Menus and Preferences
*   **Greyed Commands Say Why**: The tooltip, and the status bar when a command's key is pressed, say what it needs, also when that is CASA, which is not installed. A tool that cannot start or crashes tells the reason.
*   **Preferences**: New are the theme, the colormap, stretch and gamma of images without a preset, and a switch that keeps CASA from looking for newer data while SolarViewer starts.
*   **Mouse Wheel and Enter**: The wheel scrolls the inspector or a window's settings without changing the values it passes over. Enter presses a window's main button; in Plot style it made every font a point smaller.
*   **Small Screens**: The main window fits a 1080p laptop at 150% (1280 × 720), where the bar under the image was below the edge, and at 200% (960 × 540).
*   **Numbers**: A comma works as the decimal sign, too, and is written as a point. On a computer set to a language that writes 12,5, typing 12.5 gave 125.
*   **Scaled Displays**: The name of the axis under the image is no longer cut off where the display is scaled to 150% or more.
*   **Light Theme**: A switch that is off is paler than one that is on. It stood out more.
*   **Your Own Matplotlib Settings** (a matplotlibrc file) no longer change SolarViewer's plots. With LaTeX switched on there, no image appeared at all. A time zone set there put local times on axes that say UTC, in saved dynamic spectra, light curves and videos.
*   **Closing**: SolarViewer asks once before it stops a download or a video. Ctrl+C in the terminal it was started from closes it, too, at once also while it reads or converts an image; pressed twice, it ends without a question. Pressed while CASA replaces its tables at a start, it ends when that is done: the tables were left cut short, of no use to any program. If yours were, SolarViewer says so once, and what to do.
*   **Crashes**: SolarViewer no longer ends without a word when an image is drawn in a pane that has no height yet, when **Show details…** of an error is pressed, when several times are asked for in quick succession in the dynamic spectrum, or, rarely, when a tab, a dialog or a tool opens while something is read in the background.
*   **Keyboard Shortcuts** (F1): The field finds a key ("Ctrl+S"), several words in any order, and what a command's tip says of it.
*   **Commands**: `heliobrowser 2023-03-10T13:25` and `viewsolaractivity 2023-03-10` open on that time, `--theme light` or `dark` starts any of them in that theme, and `--help` reads alike for every command.

### Create Video
*   **Frames as the Main Window Draws Them**: Every Stokes product with its threshold, in K or Jy/beam, in RA/Dec or Solar XY, with the background taken away, the radial filters, and the same stretches, title, axes and colorbar.
*   **Starts From the View**: The window opens with the images of the open image's folder and its display, and **Use current view** takes them again at any time, with the contours and the part of the image in view.
*   **A Part of the Image**: In Solar XY the region stays at its place on the Sun, also through images that are all of one place in RA/Dec, or follows the rotation, as you choose. In RA/Dec it has the same pixels in every image, or, where those of another frequency have another size, the same place on the Sun. In EUV cut-outs that follow the rotation themselves the region and the annotations stay on the active region, as in the main window.
*   **Annotations**: Drawn as in the main window. A turned rectangle was turned round its corner, beside its place; in a video of a part of the image texts ran on over the axes and the colorbar, and an arrow that pointed out of the part was not drawn.
*   **Difference Movies**: Running over so many frames or seconds, minus a base you choose, or divided by it, among images of one frequency and laid on each other by the Sun. A running one took the frame before in the list, whatever its frequency.
*   **Earlier Videos Are Safe**: A video that is cancelled or fails leaves the earlier one of that name as it was; it used to be deleted.
*   **It Says Why**: An image that cannot be shown is named with its reason, and settings that do not count are greyed and say why.
*   **Range**: Min and Max hold any value. They were cut to two decimals, which turned images with small values into one flat colour.
*   **Settings Kept**: Opened again on the same view, the window has the settings it closed with. A new colormap, stretch or overlay no longer reads every frame again.

### Servers
*   **Stepping Through a Server's Folder**: `[` and `]` step through a server's images as through those of this computer, `.fits.gz` and CASA images too. Each image is fetched once, and again only if it has changed there.
*   **Lost Connections**: The status bar says "Connection lost" and a click connects again at once. Create video and the spectrum window go on after a reconnection.
*   **Composites**: The images at the other frequencies are found by their names, within seconds on a slow connection too, and only those in the composite are fetched.
*   **Gateways and ~/.ssh/config**: A server's port, user, keys, ProxyJump, ProxyCommand, Include and Match are followed as ssh does. A code or a second password the server asks for is typed in a window.
*   **Passwords**: Turning "Remember" off removes the saved password at once, and testing a connection stores nothing.
*   **Path Field**: Shows a server's image as me@server:/folder/image.fits, and such a path can be typed or pasted.
*   **Downloads**: Cancel works at once, a server that sends nothing is given up on after 2 minutes, and the time left is shown. Other accounts of this computer cannot read the copies.

### Helioviewer Browser
*   **Stays Open** when the image tab or the window it was opened from is closed. That used to close it, and crashed SolarViewer while a list of images was on its way.
*   **When the Network Fails**: It says so in words, with what to do and **Try again**, instead of "no images for this range". It opens without a network, with what was saved before.
*   **Exports as Shown**: A difference exported from part of the range is the one on screen, and **Save frame…** saves the frame with its overlays. Nothing is overwritten without a question.
*   **Use in Viewer**: LASCO, EIT and other 1,024 px images are no longer shrunk to 256 px, and **Full size** says how many pixels an image has.
*   **Where You Were**: Another instrument of the same range stays at the time you were looking at and, zoomed in, on the same part of the Sun. **Until now** in Start's calendar moves the whole range so that it ends now.

### Solar Activity
*   **No Connection Is Not a Quiet Day**: What could not be fetched is named, where it used to read "No data available" or "No bursts listed". A list saved earlier stands in for one that cannot be had.
*   **Weak Networks**: The archives of a date are asked all at once, and one that does not answer holds up none of the others: on a network that reached none of them the window waited for minutes. Through a phone's hotspot, the Kp and F10.7 of dates more than a month ago could not be had. A server that hangs up on a request is asked once more.
*   **Recent Dates**: Fetch asks the archives again for today and the few days before it.
*   **GOES Plot**: Works for today and the last days, for dates with 1-minute data only, and while the Virtual Solar Observatory is down.
*   **CMEs**: NASA DONKI is asked at its new address. The one that version 1.3 knows no longer answers: all CMEs there are the CDAW catalogue's, without a position. The predicted arrival at Earth has a column of its own, and CMEs without an analysis yet are listed. Dates before April 2010 use the CDAW LASCO catalogue.
*   **Events and Regions**: No event loses its time or its place on the band. Regions have their full NOAA number (AR13245), and Kp 3 and 4 read "Unsettled" and "Active" instead of "Quiet".

### Downloading Solar Data and Radio Spectra
*   **Whole Files Only**: A download gets its name once it is complete. Halves that earlier versions left in the folder, which the next download took for complete, are recognized and fetched again.
*   **Files in the Folder Stay**: Preparing a download no longer deletes originals that were there before it, and the same image processed in another way gets a name of its own.
*   **What There Is, Before the Download**: Both windows say which files of the time range are in the folder already. Where there is nothing they say why, and lead to a time that has data.
*   **What Failed, and Why**: An archive that cannot be reached is no longer said to have no data, and can be asked again with a click. That goes for the archives behind the VSO, too, and for a sign-in page or a notice that comes in place of an answer.
*   **Uncalibrated Images Say So**: LASCO, COR1, COR2 and EUVI images whose calibration files cannot be fetched have `_uncalibrated` in their names, and an AIA image whose degradation could not be corrected has `_nodeg`.
*   **IRIS**: A time range gives the exposures taken in it; it used to give the whole observation, which can last for hours.
*   **JSOC Exports**: A mistyped email address is refused before anything is asked for, and the address no longer ends up in the log beside the images.
*   **In the Background**: The window can be left while it downloads, and the first image opens in a tab of its own.
*   **On the Command Line**: `python -m solar_radio_image_viewer.solar_data_downloader` refuses what cannot be done, and options of another instrument, before it asks an archive. GONG gives NSO's synoptic maps, and those alone.

### Dynamic Spectrum Viewer
*   **Saved as Shown**: A cleaned file is what you see: from Range too, with the averaging going on over the pages. Its history names the masks, the flagging and the background.
*   **RFI Flagging and Background**: The flagging says how much it flags, and leaves what lies beside a blank channel or a gap. Channels of zeros, or in decibels, no longer blacken the spectrum.
*   **Profile Window**: Light curve and spectrum in one window that follows your clicks and the cleaning. One that you let go of keeps its curves, to compare with the next.
*   **Export Figure…** (Ctrl+E): The view as PNG, PDF or SVG, with round times and frequencies along its axes.
*   **Colours a File Opens In**: A few strong interference lines no longer leave the rest almost black, and Log reaches from the lowest to the highest value of the range.
*   **More Files**: Stokes cubes, `.fits.gz` and `.fz`, frequencies in Hz, times written as text, bands or times out of order.
*   **Undo and Revert**: Revert takes off masks, Keep boxes, flags, background and averaging in one step that can be undone. It has no key any more: Ctrl+R was the one that exports a region in the main window.
*   **Without OpenGL**, over `ssh -X` for example, the plot is drawn all the same. At rest the window no longer keeps a whole processor core busy.

### Create Dynamic Spectra
*   **What You Will Get**: Once the data is read, the window says how many times and channels the spectrum will have, how large it is, and about how long the run takes, on this computer or on the server.
*   **Problems Before the Run**: A range that holds no data, an output that cannot be written, a spectrum too large for the memory, a limit beyond the partition's and Measurement Sets that overlap are told first.
*   **No Lost Jobs**: While the server does not answer, the window says so and asks on; after three minutes it used to stop asking. An earlier job is offered again, and a result left on the server can be downloaded later. The window closes with SolarViewer, unless a run is going.
*   **CPUs and Time Limit**: Kept for this computer, the login node and Slurm apart. A Slurm job got one CPU when they stood on Auto. A time limit typed in 1.3 has to be typed once more.
*   **The End of a Run**: Says how long it took, where the files are, how much of the spectrum is blank and why. A failed run says what to change, and on which tab.
*   **Getting Data In**: Drop Measurement Sets, or the folder of them, on the window, or type them behind the command (`createds *.ms`). An output given by its name alone is saved in the folder of the data.

### Calibration Tables and Logs
*   **Antennas, Spectral Windows and Times**: Choosers for the spectral window and the time, unwrapped phases, and the value under the cursor in every plot. Antennas have their names, and flagged solutions are blank. A table can be typed on the command line (`viewcaltable table.cal`) or dropped on the window. However it is opened, it comes up on the tab for its kind.
*   **Log Viewer, Every Line**: Lines of a form it did not know were dropped: every traceback, and the whole log of CASA or of SolarViewer itself.
*   **Crossphase Files**: Only the numbers in one are read. A prepared file could run a program as it was opened.

### Installation
*   **First Start**: Without CASA's data folder, `~/.casa/data`, SolarViewer did not start and told you to check the dependencies. It offers to make the folder now, and says how far CASA's download is. After one that was broken off CASA does not start any more: SolarViewer says so, and which folder to empty.
*   **Requirements**: Matplotlib 3.10 or later, which pip installs with the update. seaborn is no longer needed.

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
