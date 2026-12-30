"""
What the commands typed in a terminal have in common (viewds, heliobrowser and
the others; solarviewer has its own in main.py): how their help reads, the
options all of them have, and a time typed after one. No Qt here.
"""

import argparse
from datetime import datetime, timezone

from ..version import __version__
from .typed_times import typed_time


def command(does, examples=""):
    """The parser of a command that ``does`` this. ``examples`` are lines of
    what can be typed, each with "# what that does" behind it."""
    parser = argparse.ArgumentParser(
        description=does,
        epilog=f"Examples:\n{examples}" if examples else None,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        add_help=False,  # (its line is not written like the others)
    )
    parser.add_argument("-h", "--help", action="help", help="Show this help and exit")
    parser.add_argument("--theme"
, choices=("dark", "light"), help="The theme (otherwise the one last used)")
    parser.add_argument(
        "-v", "--version", action="version", version=f"SolarViewer {__version__}", help="Show the version and exit"
    )
    return parser


def utc(text):
    """The time typed in ``text``, in UTC without a time zone ("2023-03-10T13:25",
    also with a space or a time zone), or the date if that is all there is.
    The ``type`` of an argument: what is no time ends the command with a word
    on how to type one."""
    typed = typed_time(text)
    when = typed and typed.on()
    if when is not None:
        return typed.day if typed.clock is None else when
    try:
        when = datetime.fromisoformat(text.strip())  # (what a script may write besides: an hour alone)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a time like 2023-03-10 or 2023-03-10T13:25") from None
    return when if when.tzinfo is None else when.astimezone(timezone.utc).replace(tzinfo=None)
