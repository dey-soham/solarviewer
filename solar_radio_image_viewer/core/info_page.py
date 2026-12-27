"""
The inspector's page Info: the file, what its header says, and the Sun at its time.
"""


class InfoPageMixin:
    """Builds the page Info of a pane.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.
    """

    def _info_page(self):
        page, layout = self._blank_page()
        layout.addStretch()
        return page
