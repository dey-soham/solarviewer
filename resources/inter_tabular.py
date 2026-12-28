"""The fonts "Inter Tabular" of the windows, made of the Inter beside them.

    python resources/inter_tabular.py

Inter has figures of different widths, so that numbers dance as they change
and do not stand under each other. It has others that are all of one width,
which Qt 5 cannot ask for: here they take the place of the first, and so do
the signs that stand among them. Hyphens, stops and brackets stay as they are:
those of the other set are as wide as a figure, and "X-ray" fell apart.

Inter is under the SIL Open Font License 1.1, and what is made of it too.
"""

from pathlib import Path

from fontTools.ttLib import TTFont

ASSETS = Path(__file__).resolve().parents[1] / "solar_radio_image_viewer/assets"
AMONG_FIGURES = "0123456789+−±×÷=≠<>≤≥≈~"
NAMES = (1, 3, 4, 6, 16, 21)  # (FreeType takes the family from 21, where there is one)


def tabular_forms(font):
    """{glyph: the one that takes its place} of the feature "tnum"."""
    rules, forms = font["GSUB"].table, {}
    for record in rules.FeatureList.FeatureRecord:
        if record.FeatureTag == "tnum":
            for index in record.Feature.LookupListIndex:
                for table in rules.LookupList.Lookup[index].SubTable:
                    forms.update(getattr(table, "ExtSubTable", table).mapping)
    return forms


for weight in ("Regular", "Medium", "SemiBold"):
    font = TTFont(ASSETS / f"Inter-{weight}.ttf")
    forms = tabular_forms(font)
    for table in font["cmap"].tables:
        for sign in map(ord, AMONG_FIGURES):
            if sign in table.cmap:
                table.cmap[sign] = forms.get(table.cmap[sign], table.cmap[sign])  # (tables share what they hold)
    for record in font["name"].names:
        if record.nameID in NAMES:
            family = "InterTabular" if record.nameID in (3, 6) else "Inter Tabular"
            record.string = record.toUnicode().replace("Inter", family)
    font.save(ASSETS / f"InterTabular-{weight}.ttf")
