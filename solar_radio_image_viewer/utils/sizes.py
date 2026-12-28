"""
How large files are, and what is held in memory: said in one way wherever it is
said, in kB, MB and GB of a thousand each, as the file managers of Linux and
macOS count them.
"""

UNITS = ((1e12, "TB"), (1e9, "GB"), (1e6, "MB"), (1e3, "kB"))


def size_text(count):
    """``count`` bytes: "312 bytes", "17 kB", "2.9 MB", "380 MB"."""
    for scale, unit in UNITS:
        if count >= 0.9995 * scale:  # (what would be "1000 kB" is "1.0 MB")
            value = count / scale
            return f"{value:.1f} {unit}" if value < 9.95 else f"{value:.0f} {unit}"
    return "1 byte" if count == 1 else f"{count:.0f} bytes"


def progress_text(done, total):
    """``done`` of ``total`` bytes, both in the unit of all: "142 of 380 MB", or "1.2 of
    11.7 GB" (a whole GB can take minutes to come). A ``total`` of 0 is not known."""
    if not total:
        return size_text(done)
    scale, unit = next(((scale, unit) for scale, unit in UNITS if total >= 0.9995 * scale), (1, "bytes"))
    digits = 1 if scale >= 1e9 or (scale > 1 and total / scale < 9.95) else 0
    return f"{done / scale:.{digits}f} of {total / scale:.{digits}f} {unit}"
