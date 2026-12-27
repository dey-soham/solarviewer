"""
The inspector's page Time: the images a pane goes through.
"""


class TimePageMixin:
    """Builds the page Time of a pane.

    Mixed into :class:`SolarRadioImageTab`; relies on its attributes via ``self``.
    """

    def _time_page(self):
        page, layout = self._blank_page()
        layout.addStretch()
        return page
