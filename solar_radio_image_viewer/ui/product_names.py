"""
What the user reads for a product of the Stokes parameters. The program has
names of its own for some ("Vfrac": in its settings, its sessions and the files
it writes); in a window that one is "V/I" everywhere. Without Qt, for the
processes that make videos.
"""

from ..processing.stokes import STANDARD_STOKES

_NAMES = {"Lfrac": "L/I", "Vfrac": "V/I", "PANG": "Angle"}
_WORDS = {"L": "linear polarization", "PANG": "the polarization angle"}


def product_name(product):
    """The ``product`` on a button or in a list: "V", "V/I", "Angle"."""
    return _NAMES.get(product, product)


def product_words(product, first=False):
    """The ``product`` in a sentence: "Stokes V", "V/I", "the polarization
    angle"; ``first`` as the first words of one."""
    words = f"Stokes {product}" if product in STANDARD_STOKES else _WORDS.get(product, product_name(product))
    return words[:1].upper() + words[1:] if first else words
