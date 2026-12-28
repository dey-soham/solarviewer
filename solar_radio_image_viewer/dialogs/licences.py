"""
The licences of SolarViewer and of what is in it that others made, its fonts and its
icons: the whole texts, from the link in About SolarViewer.
"""

import re
from importlib import metadata
from pathlib import Path
from typing import NamedTuple

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QDialog, QLabel, QPlainTextEdit, QStackedWidget

from ..ui.icons import get_resource_path
from ..ui.styles import themed
from ..ui.widgets import button_bar, dialog_layout, segmented
from ..ui.work_window import closes_with_its_key
from ..utils.update_checker import PACKAGE, PROJECT_PAGE


class Part(NamedTuple):
    name: str
    says: str  # what it is, with a link for each {}
    links: tuple  # of (name, address)
    text: str = ""  # the file with its licence, "" for SolarViewer's own


PARTS = (
    Part("SolarViewer", "Anybody may use, change and pass on SolarViewer. Its code is on its {}.",
         (("project page", PROJECT_PAGE),)),
    Part("Fonts", "The font is {}, with figures of one width, and {} for signs that it lacks.",
         (("Inter", "https://rsms.me/inter/"), ("Noto Emoji", "https://fonts.google.com/noto/specimen/Noto+Emoji")),
         "LICENSE-fonts.txt"),
    Part("Icons", "The icons are {}'s, and some drawn for SolarViewer in the same way.",
         (("Lucide", "https://lucide.dev/"),),
         "icons/LICENSE-lucide.txt"),
)


def own_licence():
    """The licence of SolarViewer, as it was installed or in the folder it runs from."""
    try:
        installed = metadata.distribution(PACKAGE)
        for name in ("licenses/LICENSE", "LICENSE"):
            if text := installed.read_text(name):
                return text
    except metadata.PackageNotFoundError:
        pass
    here = Path(__file__).parents[2] / "LICENSE"
    return here.read_text(encoding="utf-8") if here.is_file() else f"MIT License: {PROJECT_PAGE}/blob/HEAD/LICENSE"


def flowing(text):
    """``text`` with a line for each paragraph, and for its heading, which a window
    breaks where it ends."""
    paragraphs = []
    for part in re.split(r"\n\s*\n", re.sub(r"^-+$", "", text, flags=re.M)):
        lines = part.strip().splitlines()
        if len(lines) > 1 and lines[0].isupper() and len(lines[0].split()) < 5:
            paragraphs.append(lines.pop(0))
        if lines:
            paragraphs.append(" ".join(line.strip() for line in lines))
    return "\n\n".join(paragraphs)


def linked(text, links):
    """A label of ``text`` with a link, (name, address), in the place of each {}."""
    label = QLabel()
    label.setWordWrap(True)
    label.setOpenExternalLinks(True)
    label.setTextInteractionFlags(Qt.TextBrowserInteraction)  # (to be copied, too)
    # (a label keeps the link colour it first laid out with)
    themed(label, lambda palette: label.setText(text.format(*(
        f'<a href="{address}" style="color: {palette["accent_text"]}">{name}</a>' for name, address in links
    ))))
    return label


class LicencesDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Licences")
        closes_with_its_key(self)
        layout = dialog_layout(self)
        self.choice = segmented([part.name for part in PARTS])
        layout.addWidget(self.choice, 0, Qt.AlignLeft)
        self.says = QStackedWidget()
        for part in PARTS:
            self.says.addWidget(linked(part.says, part.links))
        layout.addWidget(self.says)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setAccessibleName("The licence")
        layout.addWidget(self.text, 1)
        layout.addWidget(button_bar(secondary=("Close", self.accept))[0])
        self.choice.chosen.connect(self.show_part)
        self.choice.layout().itemAt(0).widget().setChecked(True)
        self.show_part(0)
        self.resize(560, 480)

    def show_part(self, index):
        file = PARTS[index].text
        self.says.setCurrentIndex(index)
        self.text.setPlainText(flowing(
            Path(get_resource_path("assets", *file.split("/"))).read_text(encoding="utf-8") if file else own_licence()
        ))
