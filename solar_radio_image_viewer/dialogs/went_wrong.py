"""
What crash_handler.py tells the user: an error that nobody foresaw, or that SolarViewer
or one of its windows stopped. What is still there comes first, then the way on; what
exactly went wrong is in a closed block, and a report of it goes out only by the user's
own hand (dialogs/report.py).
"""

import os

from PyQt5.QtCore import QTimer
from PyQt5.QtWidgets import QPlainTextEdit

from ..ui.snug import SnugDialog, Statement
from ..ui.styles import SPACE_L, SPACE_S
from ..ui.widgets import WrappedLabel, as_typed, button_bar, link_button
from ..ui.work_window import Block, closes_with_its_key
from .report import report

DETAILS_LINES = 5, 12  # the least and the most that are seen without scrolling


class WentWrong(SnugDialog):
    """``reason`` is the error in a line and ``details`` all there is to know of it;
    ``reports`` are the paths of what was written of it, the latest last, and ``log``
    that of its log. ``restore()`` opens again what was open."""

    def __init__(self, heading, text, parent=None, reason="", details="", reports=(), log=None, restore=None):
        super().__init__(heading, parent=parent, wide=480)
        closes_with_its_key(self)
        self.reports, self._details, self._restore = [str(path) for path in reports], details or reason, restore
        self.body.setSpacing(SPACE_L)
        self.status = Statement()
        self.status.say(heading, text, "warning")
        self.body.addWidget(self.status)

        self.details_block = Block("Details", " ".join(reason.split()), fold="went_wrong/details")
        self.details_block.body.setContentsMargins(0, 0, 0, 0)
        self.log_link = link_button("Show the log", lambda: parent.show_log(log), flush=True)
        self.log_link.setAutoDefault(False)
        self.log_link.setProperty("dense", "true")
        self.details_block.head.addSpacing(SPACE_S)
        self.details_block.head.addWidget(self.log_link)
        self.details = QPlainTextEdit(self._details)
        self.details.setObjectName("Console")
        self.details.setReadOnly(True)
        self.details.setAccessibleName("Details")
        self.details.ensurePolished()
        lines = min(max(self._details.count("\n") + 1, DETAILS_LINES[0]), DETAILS_LINES[1])
        self.details.setFixedHeight(lines * self.details.fontMetrics().lineSpacing() + 2 * SPACE_L)
        self.details_block.body.addWidget(self.details)
        self.body.addWidget(self.details_block)
        if hasattr(parent, "show_log") and log and os.path.exists(log):
            self.log_link.setToolTip(f"Open {as_typed(str(log))} in the Log files window")
        else:
            self.log_link.hide()  # (the window of a tool cannot open another)

        many = len(self.reports)
        self.kept = WrappedLabel(
            f"{'A report of it is' if many == 1 else f'{many} reports are'} kept on this computer. Nothing is sent by itself."
            if many else "No report of it could be saved.", "Hint",
        )
        self.body.addWidget(self.kept)
        self.body.addStretch()

        box, buttons = button_bar(
            primary=("Restore what was open", self._open_again) if restore else None,
            secondary=("Close", self.reject),
            extras=[("Report the problem…", self._report)],
        )
        self.close_button, self.report_button = buttons["Close"], buttons["Report the problem…"]
        self.layout().addWidget(box)
        main = buttons.get("Restore what was open", self.close_button)
        main.setDefault(True)
        main.setFocus()

    def _open_again(self):
        self.accept()
        QTimer.singleShot(0, self._restore)

    def _report(self):
        """What was written of it, or if that was not to be, what is known here."""
        path, text = self.reports[-1] if self.reports else None, ""
        if path:
            try:
                with open(path, encoding="utf-8") as file:
                    text = file.read()
            except OSError:
                path = None
        self.accept()
        report(self.parent(), text or f"{self.status.heading.text()}\n\n```\n{self._details}\n```", path)
