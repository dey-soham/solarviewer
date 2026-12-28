"""
The window Light curves and spectra: what the images of the folder measure,
beside the viewer, whose active pane it follows.
"""

import os

from PyQt5 import sip
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QKeySequence
from PyQt5.QtWidgets import (
    QApplication,
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..core.places import menu_path
from ..pipeline.spectra_common import file_stem, write_replacing
from ..processing.workers import reason
from ..ui.background import Cancelled, run_in_thread
from ..ui.errors import show_error
from ..ui.messages import JobLine, job_bar, toast
from ..ui.plot_window import MovesOnTop, add_files, add_moves, zoom_buttons, zoom_keys
from ..ui.saving import why_not_written
from ..ui.styles import SPACE_L, SPACE_M, SPACE_S, theme_manager, themed
from ..ui.widgets import ElidedLabel, keeps_its_room, segmented
from ..ui.work_window import ViewWindow
from .dynamic_spectrum import DynamicSpectrumPage
from .light_curves import LightCurvesPage
from .measured_card import MeasuredCard
from .measuring import images
from .model import Model
from .output import as_text
from .page import way
from .source_position import SourcePositionPage
from .spectrum import SpectrumPage
from .time_distance import TimeDistancePage

TITLE = "Light curves and spectra"
# (a page is a module of its own, and a word here)
PAGES = (LightCurvesPage, SpectrumPage, DynamicSpectrumPage, TimeDistancePage, SourcePositionPage)
FOOT = 36  # px


class _Foot(QFrame):
    """The last line: how far the measuring is, or what there is to know of the
    plot, and what can be done about it, or how the plot is read. It is there
    with something to say."""

    def __init__(self):
        super().__init__()
        self.setObjectName("WorkFoot")
        self.setFixedHeight(FOOT)
        self.bar = job_bar(self)  # (along its upper edge)
        self.job = JobLine(bar=self.bar)
        self.job.stop_button.setProperty("dense", "true")
        self.job.stop_button.setAutoDefault(False)
        self.said = ElidedLabel(role="Label", mode=Qt.ElideRight)
        self.said.setSizePolicy(self.job.text.sizePolicy())
        self._does = None
        self.way = way("", lambda: self._does())
        self.at_rest = QWidget()
        for widget, parts in ((self.at_rest, (self.said, self.way)), (self, (self.job, self.at_rest))):
            row = QHBoxLayout(widget)
            row.setSpacing(SPACE_S)
            row.setContentsMargins(0, 0, 0, 0)
            for part in parts:
                row.addWidget(part)
        self.at_rest.layout().addStretch(1)
        self.layout().setContentsMargins(SPACE_L, 0, SPACE_L, 0)
        self.job.hide()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.bar.setGeometry(0, 0, self.width(), self.bar.sizeHint().height())

    def at_work(self, text, done, total, stop):
        """``text`` ("Measuring") goes on, and is ``done`` with some of the ``total``."""
        if self.job.isHidden():
            self.job.start(text, stop)
            self.job.show()
            self.at_rest.hide()
            self.show()
        self.job.say(text)
        self.job.progress(done, total)

    def say(self, text, tip="", link=None):
        """``link``: (a verb, what it does), or None."""
        if not self.job.isHidden():
            self.job.end()
            self.job.hide()
            self.at_rest.show()
        self.said.setFullText(text)
        self.said.setToolTip(tip)
        verb, self._does = link or ("", None)
        self.way.setText(verb)
        self.way.setVisible(bool(verb))
        self.setVisible(bool(text))


class TimeSeriesWindow(ViewWindow):
    """The one window of the main window ``viewer``."""

    def __init__(self, viewer):
        super().__init__(TITLE, "light_curves", viewer)
        self._viewer = viewer
        self.model = model = Model(viewer, self)
        # (Each part is made in its place: what comes into another widget Qt goes
        # through again, with all that is in it.)
        body = QWidget()
        self.set_view(body)
        self.stack = QStackedWidget(body)
        self.pages = [page(model) for page in PAGES]
        self._asked = False  # whether the page on screen is one that the user has chosen
        self._closed = False
        self._warned = ""  # what the banner says went wrong: "measuring" or "saving"
        self._build_head()
        column = QVBoxLayout(body)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        for page in self.pages:
            self.stack.addWidget(page)
            page.turned_to.connect(self.show_page_called)
            page.changed.connect(self._page_changed)
        column.addWidget(self._build_choice())
        column.addWidget(self.stack, 1)
        self.foot = _Foot()
        column.addWidget(self.foot)
        model.renewed.connect(self._renew)
        model.grown.connect(self._grow)
        model.moved.connect(self._move)
        themed(self, lambda _palette: self._renew())

    # --------------------------------------------------------- how it is made
    def _build_head(self):
        """What is measured, and what can be taken along of it."""
        self.badge = self.head.add_lead(QLabel())  # of the pane followed, where there are several
        self.badge.setObjectName("PaneBadge")
        self.head.subject.setMode(Qt.ElideRight)
        self.card = MeasuredCard(self, self.model, lambda: self.page.open_image(), lambda: self.page.draw_region())
        # Each with the name of what a page says of it
        self.copy_button = self.add_step("Copy", self.copy, icon="copy")
        self.save_button = self.add_step("Save numbers…", self.save_data, icon="table")
        self.figure_button = self.add_step("Save figure…", self.export_figure, icon="save")
        self.taking = {self.copy_button: "copies", self.save_button: "saves", self.figure_button: "exports"}

    def _build_choice(self):
        """What to see of it: a button for each page that these images can give."""
        line = self._choice = QWidget()
        row = QHBoxLayout(line)
        row.setContentsMargins(SPACE_L, SPACE_M, SPACE_L, SPACE_M)
        row.setSpacing(SPACE_M)
        group = QButtonGroup(self)
        self.page_buttons = []
        for number, page in enumerate(self.pages):
            button = QPushButton(page.word)
            button.setCheckable(True)
            button.setAutoDefault(False)
            button.setToolTip(page.tip)
            group.addButton(button, number)
            self.page_buttons.append(button)
        self.page_buttons[0].setChecked(True)
        group.idClicked.connect(self.show_page)
        self._switch = segmented(self.page_buttons)
        keeps_its_room(self._switch)
        # The plot of the page is moved by the same buttons as every other (R shows all times
        # again). Of one that is not along time that is said by itself
        self.moves = MovesOnTop([plot.moves for page in self.pages for plot in page.plots], lambda: self.page.plot.moves, self)
        self.moves.menuRequested.connect(self._show_menu)
        self.moves.rested.connect(self._say_progress)
        zoom_keys(self, self.moves, but=("Home", "Backspace"))
        self.zoom = zoom_buttons(self.moves)
        self.whole_button = way("Show all times", lambda: self.model.choose_part(None), "The images of all times again")
        row.addWidget(self._switch)
        row.addStretch()
        row.addWidget(self.whole_button)
        row.addWidget(self.zoom)
        return line

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._make_room()

    def _make_room(self):
        """The names of the pages can be read in a narrow window, too: first the buttons that zoom
        out and in give way (the wheel does that, and the keys), then the longest of the names."""
        row, spare = self._choice.layout(), self.zoom.findChildren(QToolButton)[1:3]
        parts = [self._switch, self.zoom, *([] if self.whole_button.isHidden() else [self.whole_button])]
        sides = row.contentsMargins()
        room = self.width() - sides.left() - sides.right() - row.spacing() * (len(parts) - 1)

        def over():
            return sum(part.sizeHint().width() for part in parts) - room

        for button, page in zip(self.page_buttons, self.pages):
            button.setText(page.word)
        there = over() + sum(button.sizeHint().width() for button in spare if button.isHidden()) <= 0
        for button in spare:
            button.setVisible(there)
        for button, page in reversed([*zip(self.page_buttons, self.pages)]):
            if page.short and over() > 0:
                button.setText(page.short)
        for part in parts:
            part.updateGeometry()
        row.activate()  # (at once: else one sees the names cut first)

    @property
    def page(self):
        return self.stack.currentWidget()

    def show_page(self, number):
        """The user wants that one."""
        self._asked = True
        self._turn_to(number)
        self._renew()

    def show_page_called(self, name):
        self.show_page([page.name for page in PAGES].index(name))

    def _turn_to(self, number):
        if self.pages[number] is not self.page:
            self.page.leave()
            self._over("saving")  # (its way out would save what is on the other page)
        self.stack.setCurrentIndex(number)
        self.page_buttons[number].setChecked(True)
        self.moves.changed.emit()

    def show_curve_of(self, region=None, quantity=None):
        """Show the light curve of ``region`` (its key, or page.WHOLE) and of no
        other, in ``quantity``; None leaves them as they are."""
        self.model.look()  # (it may have been drawn or selected just now)
        page = self.pages[0]
        if quantity in page.offered:
            page.choose_quantity(quantity)
        if region is not None:
            page.show_only(region)
        self.show_page(0)

    # ------------------------------------------------------- what it says
    def _renew(self):
        """There may be something else to show."""
        self._offer_pages()
        self.page.renew()
        self.page.show_time()
        self._show_head()
        self.model.mark_regions()
        self._say_progress()

    def _grow(self):
        self.page.grow()
        self.page.show_time()
        self.model.mark_regions()
        self._say_progress()

    def _page_changed(self):
        if self._closed:  # (a field says what was typed as the window goes, whose picture is let go by then)
            return
        self._show_head()
        self._say_progress()

    def _move(self):
        self.page.move()
        self.page.show_time()
        self.model.mark_regions()

    def _offer_pages(self):
        """A button for each page that these images can give, and for the one that
        is on screen; until the user has asked for one it is the first of them."""
        there = [page.possible() for page in self.pages] if self.model.series is not None else [False] * len(self.pages)
        if any(there) and not self._asked and not self.page.possible():
            self._turn_to(there.index(True))
        for page, button, possible in zip(self.pages, self.page_buttons, there):
            button.setVisible(possible or page is self.page)
        self._switch.setVisible(sum(there) > 1 or any(there) and not self.page.possible())
        self.whole_button.setVisible(self.model.part is not None and any(there) and not self.page.plot.along_time)
        self._make_room()

    def _show_head(self):
        """The first line, which says what is measured, and its card."""
        model = self.model
        title = model.title if model.series is not None else ""
        self.setWindowTitle(f"{title} — {TITLE}" if title else TITLE)
        letter = model.pane.page.letter(model.pane) if model.series is not None and len(model.pane.page.panes) > 1 else ""
        self.badge.setText(letter)
        self.badge.setVisible(bool(letter))
        self.badge.setToolTip(f"The images of picture {letter}: click another picture to have its images here")
        if self.badge.property("letter") != letter:
            self.badge.setProperty("letter", letter)
            self.badge.style().unpolish(self.badge)
            self.badge.style().polish(self.badge)
        self.card.renew(self.page)
        self.head.setVisible(model.series is not None)
        if model.series is None:
            self.set_subject("")
            return
        self.set_subject(self.page.subject(), lambda: self.card.open_at(self.head.change_button, "below"))
        self.head.subject.setToolTip(self.page.in_full())

    def _say_progress(self):
        """How far the measuring is, while it goes on; then what there is to know
        of the plot, or how it is read."""
        model, measurer = self.model, self.model.measurer
        done, total = measurer.progress()
        self._say_what_to_take()
        if not measurer.failed:
            self._over("measuring")
        elif self._warned != "measuring":
            self._warn(
                "measuring", f"The images could not be measured: {menu_path('messages')} says why.", ("Try again", model.try_again)
            )
        if measurer.reading:
            self.foot.at_work("Reading the headers", done, total, model.stop)
        elif measurer.measuring:
            self.foot.at_work("Measuring", done, total, model.stop)
        elif model.stopped:
            what = f"Stopped: {done:,} of {images(total)} measured" if model.series is not None else "Stopped"
            self.foot.say(what, link=("Go on", model.go_on))
        elif model.placing:
            names = " and ".join(model.placing)
            self.foot.say(f"Finding where {names} {'is' if len(model.placing) == 1 else 'are'} in the images")
        else:
            self._say_remarks()

    def _warn(self, doing, text, way_out):
        """Say in the banner what went wrong in ``doing`` something, until it is
        done after all; ``way_out`` is (a verb, what it does)."""
        self._warned = doing
        self.banner.say(text, "error", way_out)

    def _over(self, doing):
        """That went well now."""
        if self._warned == doing:
            self._warned = ""
            self.banner.hide()

    def _say_remarks(self):
        model, page = self.model, self.page
        there = page.has_numbers()
        remarks = [(*model.unmeasured(page.found_as()), None), *page.remarks()]
        remarks = [remark for remark in remarks if remark[0]]
        if not remarks and model.subject.differs:
            remarks = [("The images themselves are measured, not the differences shown", "", None)]
        if not remarks:
            self.foot.say(page.how_to() if there else "")
            return
        self.foot.say(
            " · ".join(text for text, _tip, _way in remarks), "\n".join(filter(None, (tip for _text, tip, _way in remarks))),
            next((way for _text, _tip, way in remarks if way), None),
        )

    def _say_what_to_take(self):
        """The buttons at the right of the head are there with the numbers."""
        there = self.page.has_numbers()
        self.zoom.setVisible(there)
        for button, says in self.taking.items():
            button.setVisible(there)
            button.setToolTip(getattr(self.page, says))

    def activity_area(self):
        """(ui.activity, ui.messages: over the plot.)"""
        return self.page.plot_area

    # ------------------------------------------------- what is taken along
    def _show_menu(self, at, plot):
        """What there is to do with the ``plot``, at that place of it."""
        menu = QMenu(self)
        add_moves(menu, self.moves)
        add_files(menu, self._copy_picture, self.export_figure, self.copy, self.save_data)
        menu.exec_(plot.mapToGlobal(at))
        menu.deleteLater()

    def _copy_picture(self):
        QApplication.clipboard().setPixmap(self.page.plot.grab())
        toast(self, "Copied the picture")

    def copy(self):
        """The numbers shown, on the clipboard."""
        if self.page.has_numbers():
            sheet = self.page.sheet()
            QApplication.clipboard().setText(as_text(sheet))
            toast(self, f"Copied {len(sheet.columns[0].values):,} rows")

    def save_data(self):
        """The numbers as a file."""
        if not self.page.has_numbers():
            return
        name = f"{self.page.stem()}.csv"
        path, kind = self._viewer.ask_where_and_how(self.model.pane, "Save numbers", name, *self.page.data_kinds, parent=self)
        if path is None:
            return
        self._over("saving")
        why = self.page.why_not_written_as(kind)
        if why:
            self._warn("saving", why, ("Save as CSV…", self.save_data))
            return
        said, how, write = "Numbers saved", {"path": path}, self.page.written_as(kind)

        def save():
            try:
                write_replacing(path, write, lambda: False)
            except OSError as e:
                raise OSError(why_not_written(e, path)) from e

        try:
            run_in_thread(self, f"Saving {file_stem(path)}…", save)
        except Cancelled:
            said, how = "Saving cancelled", {"tone": "info"}
        except Exception as e:
            why = f"{os.path.basename(path)} could not be saved: {reason(e)}."
            if sip.isdeleted(self):  # (closed while it was saved)
                show_error(self._viewer, "Not saved", why, e)
            else:
                self._warn("saving", why, ("Save elsewhere…", self.save_data))
            return
        if not sip.isdeleted(self):
            toast(self, said, **how)

    def export_figure(self):
        """The plot as a figure: a window asks how it is to look."""
        if not self.page.has_numbers():
            return
        from ..dialogs.figure_window import save_plot  # (it writes PDF: a quarter of a second to load)
        from .save_figure import OfPage

        save_plot(self, OfPage(self.page), os.path.join(self.model.pane.source_folder(), self.page.stem()))

    # ------------------------------------------------------- the keys
    def keyPressEvent(self, event):
        """The keys of the timeline: along time, along frequency, and play;
        and those that undo a change to the regions or to the line, which are
        drawn on the image, but this window comes to the front after."""
        model, key = self.model, event.key()
        undoes = {Qt.ControlModifier: "undo_annotation", Qt.ControlModifier | Qt.ShiftModifier: "redo_annotation"}
        does = {
            Qt.Key_Left: lambda: model.step(-1),
            Qt.Key_Right: lambda: model.step(1),
            Qt.Key_Up: lambda: model.step_frequency(1),
            Qt.Key_Down: lambda: model.step_frequency(-1),
            Qt.Key_Home: lambda: model.go_to_end(False),
            Qt.Key_End: lambda: model.go_to_end(True),
            Qt.Key_Space: model.play,
            Qt.Key_Backspace: self.moves.go_back,
            Qt.Key_Escape: self._escape,
        }.get(key)
        if event.matches(QKeySequence.Copy):
            self.copy()
        elif event.matches(QKeySequence.Save):
            self.export_figure()
        elif key == Qt.Key_Z and event.modifiers() in undoes:
            if model.pane is not None:
                getattr(model.pane, undoes[event.modifiers()])()
        elif self.page.take_key(key):
            self.page.changed.emit()
        elif does is None or event.modifiers() & ~Qt.KeypadModifier:
            super().keyPressEvent(event)
        else:
            does()

    def _escape(self):
        """Give up a drag, else leave."""
        if not self.moves.cancel():
            self.close()

    def closeEvent(self, event):
        if not self._closed:  # (it may be told to close once more before it is gone)
            self._closed = True
            self.page.leave()
            self.model.close()
            theme_manager.forget_with(self)
        super().closeEvent(event)
