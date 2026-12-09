"""Construct small but distinctive static TrueType TTFont objects for tests.

Every generated face shares the same structure (so they can live in one
collection and share some tables) but differs in glyph outlines, cmap
mappings, names and horizontal metrics, which lets the tests prove that the
unpacker keeps per-face data distinct even when encoded payloads coincide.
"""

from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import newTable


def _glyph(pen_commands):
    pen = TTGlyphPen(None)
    for command in pen_commands:
        name = command[0]
        getattr(pen, name)(*command[1:])
    return pen.glyph()


def _square(size, lsb=0):
    # A square outline with the given size; coordinates chosen so the xMin
    # equals the requested lsb for tests that derive bearings from xMin.
    x0 = lsb
    x1 = lsb + size
    return _glyph(
        [
            ("moveTo", (x0, 0)),
            ("lineTo", (x1, 0)),
            ("lineTo", (x1, size)),
            ("lineTo", (x0, size)),
            ("closePath",),
        ]
    )


def _triangle(size):
    return _glyph(
        [
            ("moveTo", (0, 0)),
            ("lineTo", (size, 0)),
            ("lineTo", (size // 2, size)),
            ("closePath",),
        ]
    )


def build_face(
    family,
    style="Regular",
    glyph_specs=None,
    units_per_em=1000,
    vendor_tag=None,
    vendor_data=b"",
    extra_shared_tables=None,
):
    """Build one TTFont.

    glyph_specs: optional list of (glyph_name, unicode_or_None, advance, lsb,
    glyph) tuples.  When omitted a default A/B glyph set is generated from
    the family name so two faces never share outlines.
    """
    fb = FontBuilder(units_per_em, isTTF=True)
    fb.setupGlyphOrder([".notdef", "A", "B", "C"])
    fb.setupCharacterMap({ord("A"): "A", ord("B"): "B", ord("C"): "C"})

    seed = sum(ord(c) for c in family)
    if glyph_specs is None:
        width_a = 300 + (seed % 7)
        width_b = 400 + (seed % 11)
        width_c = 500 + (seed % 13)
        lsb_a = 20 + (seed % 5)
        lsb_b = 30 + (seed % 7)
        lsb_c = 40 + (seed % 3)
        glyphs = {
            ".notdef": _square(100 + seed % 50, lsb=0),
            "A": _square(200 + seed % 60, lsb=lsb_a),
            "B": _triangle(250 + seed % 40),
            "C": _square(180 + seed % 30, lsb=lsb_c),
        }
        metrics = {
            ".notdef": (500, 0),
            "A": (width_a, lsb_a),
            "B": (width_b, lsb_b),
            "C": (width_c, lsb_c),
        }
    else:
        order = [".notdef"]
        glyphs = {}
        metrics = {}
        cmap = {}
        for name, codepoint, advance, lsb, glyph in glyph_specs:
            order.append(name)
            glyphs[name] = glyph
            metrics[name] = (advance, lsb)
            if codepoint is not None:
                cmap[codepoint] = name
        fb.setupGlyphOrder(order)
        fb.setupCharacterMap(cmap)
        if ".notdef" not in glyphs:
            glyphs[".notdef"] = _square(100, lsb=0)
            metrics.setdefault(".notdef", (500, 0))

    fb.setupGlyf(glyphs)
    horizontal_metrics = {
        name: metrics[name] for name in fb.font.getGlyphOrder()
    }
    fb.setupHorizontalMetrics(horizontal_metrics)
    fb.setupHorizontalHeader(ascent=800, descent=-200)
    fb.setupNameTable(
        {
            "familyName": family,
            "styleName": style,
            "fullName": family + "-" + style,
            "psName": (family + "-" + style).replace(" ", ""),
        }
    )
    fb.setupOS2(sTypoAscender=800, sTypoDescender=-200, usWinAscent=800, usWinDescent=200)
    fb.setupPost()
    fb.setupMaxp()

    font = fb.font

    if vendor_tag is not None:
        table = newTable(vendor_tag)
        table.data = bytes(vendor_data)
        font[vendor_tag] = table

    for tag, data in (extra_shared_tables or {}).items():
        table = newTable(tag)
        table.data = bytes(data)
        font[tag] = table

    return font


def build_face_pair(vendor_size=0, vendor_tag="ZZZZ"):
    """Two faces with distinct outlines/metrics and optional vendor blobs."""
    vendor_a = bytes((i * 7 + 1) & 0xFF for i in range(vendor_size))
    vendor_b = bytes((i * 3 + 2) & 0xFF for i in range(vendor_size))
    fonts = [
        build_face(
            "FixtureAlpha",
            vendor_tag=vendor_tag,
            vendor_data=vendor_a,
        ),
        build_face(
            "FixtureBeta",
            vendor_tag=vendor_tag,
            vendor_data=vendor_b,
        ),
    ]
    return fonts


def build_derived_bearing_face(family, lsb, advances=None):
    """A face whose every lsb equals the glyph's xMin.

    With lsb == xMin for every glyph, the WOFF2 hmtx transform omits the
    side-bearing arrays and keeps only the shared advance widths, so two
    faces with identical advances but different lsb encode byte-identical
    transformed hmtx streams while reconstructing distinct bearings from
    their own glyf bounding boxes.
    """
    order = [".notdef", "A", "B", "C"]
    advances = advances or {"A": 600, "B": 600, "C": 600, ".notdef": 500}
    glyphs = {}
    metrics = {}
    for glyph_name in order:
        glyph_lsb = 0 if glyph_name == ".notdef" else lsb
        glyphs[glyph_name] = _square(200, lsb=glyph_lsb)
        metrics[glyph_name] = (advances[glyph_name], glyph_lsb)

    fb = FontBuilder(1000, isTTF=True)
    fb.setupGlyphOrder(order)
    fb.setupCharacterMap({ord("A"): "A", ord("B"): "B", ord("C"): "C"})
    fb.setupGlyf(glyphs)
    fb.setupHorizontalMetrics(metrics)
    fb.setupHorizontalHeader(ascent=800, descent=-200)
    fb.setupNameTable(
        {
            "familyName": family,
            "styleName": "Regular",
            "fullName": family + "-Regular",
            "psName": family + "-Regular",
        }
    )
    fb.setupOS2(
        sTypoAscender=800, sTypoDescender=-200, usWinAscent=800, usWinDescent=200
    )
    fb.setupPost()
    fb.setupMaxp()
    return fb.font
