"""Font fixtures for the ``colr_proof`` test-suite.

All fonts are built with the FontTools shipped under ``/workspace/deps`` (the
same COLRv1 dialect the proofing entry targets).  The factory is also useful
as a reference for the font shapes described in the task:

* :func:`build_texture_font` builds the 128x128 print-texture font: one
  8x8 two-layer emblem reused through nested ``PaintColrGlyph`` groups
  (row glyph -> grid glyph), origins 10 units apart.
* :func:`build_clip_refs_font` builds the two-position shared sub-glyph
  scenario with per-site outline clips and different translations.
* :func:`build_feature_font` covers alpha solids, a three-point PAD linear
  gradient, nested outline clipping and a TrueType composite outline.
* :func:`inject_raw_colr` / :func:`patch_colr_bytes` build the malformed
  inputs used by the error-class tests.
"""

from __future__ import annotations

import os
import struct
import sys
from typing import Optional

# Importing colr_proof runs its FontTools bootstrap (adds /workspace/deps).
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import colr_proof  # noqa: F401,E402


def _fonttools():
    from fontTools.fontBuilder import FontBuilder
    from fontTools.colorLib import builder as cb
    from fontTools.ttLib.tables import otTables as ot
    from fontTools.pens.ttGlyphPen import TTGlyphPen
    return FontBuilder, cb, ot, TTGlyphPen


def _rect_pen(TTGlyphPen, x0, y0, x1, y1):
    p = TTGlyphPen(None)
    p.moveTo((x0, y0))
    p.lineTo((x1, y0))
    p.lineTo((x1, y1))
    p.lineTo((x0, y1))
    p.closePath()
    return p.glyph()


def _base_builder(units=1000):
    FontBuilder, *_ = _fonttools()
    fb = FontBuilder(units, isTTF=True)
    return fb


def _finish(fb, out_path, palettes, family="ProofFixture"):
    fb.setupHorizontalHeader(ascent=1000, descent=-200)
    fb.setupNameTable({"familyName": family, "styleName": "Regular"})
    fb.setupOS2(sTypoAscender=1000, sTypoDescender=-200,
               usWinAscent=2000, usWinDescent=200)
    fb.setupPost()
    if palettes is not None:
        fb.setupCPAL(palettes)
    fb.save(out_path)
    return out_path


TWO_PALETTES = [
    [(1.0, 0.0, 0.0, 1.0), (0.0, 0.0, 1.0, 1.0)],
    [(0.0, 0.6, 0.1, 1.0), (1.0, 0.85, 0.0, 1.0)],
]


def build_logo_font(out_path: str) -> str:
    """Small valid font: glyph LOGO = red square layer + gradient inner."""
    FontBuilder, cb, ot, TTGlyphPen = _fonttools()
    fb = FontBuilder(1000, isTTF=True)
    order = [".notdef", "OUT", "IN", "LOGO"]
    fb.setupGlyphOrder(order)
    fb.setupCharacterMap({})
    empty = TTGlyphPen(None).glyph()
    fb.setupGlyf({
        ".notdef": _rect_pen(TTGlyphPen, 0, 0, 100, 100),
        "OUT": _rect_pen(TTGlyphPen, 0, 0, 100, 100),
        "IN": _rect_pen(TTGlyphPen, 20, 20, 80, 80),
        "LOGO": empty,
    })
    fb.setupHorizontalMetrics({n: (1000, 0) for n in order})
    grad = {
        "Format": ot.PaintFormat.PaintLinearGradient,
        "ColorLine": {"Extend": ot.ExtendMode.PAD,
                      "ColorStop": [
                          {"StopOffset": 0.0, "PaletteIndex": 0, "Alpha": 1.0},
                          {"StopOffset": 1.0, "PaletteIndex": 1, "Alpha": 0.7}]},
        "x0": 0, "y0": 0, "x1": 100, "y1": 100, "x2": 0, "y2": 100,
    }
    logo = {"Format": ot.PaintFormat.PaintColrLayers, "Layers": [
        {"Format": ot.PaintFormat.PaintGlyph, "Glyph": "OUT",
         "Paint": {"Format": ot.PaintFormat.PaintSolid, "PaletteIndex": 0,
                   "Alpha": 0.9}},
        {"Format": ot.PaintFormat.PaintGlyph, "Glyph": "IN", "Paint": grad},
    ]}
    fb.font["COLR"] = cb.buildCOLR({"LOGO": logo}, version=1)
    return _finish(fb, out_path, TWO_PALETTES, "LogoFixture")


def build_texture_font(out_path: str, n: int = 128, step: int = 10) -> str:
    """The task's print-texture representative font (n x n emblems)."""
    FontBuilder, cb, ot, TTGlyphPen = _fonttools()
    fb = FontBuilder(1000, isTTF=True)
    order = [".notdef", "EM_OUT", "EM_IN", "EMBLEM", "ROW", "GRID"]
    fb.setupGlyphOrder(order)
    fb.setupCharacterMap({})
    empty = TTGlyphPen(None).glyph()
    fb.setupGlyf({
        ".notdef": _rect_pen(TTGlyphPen, 0, 0, 8, 8),
        "EM_OUT": _rect_pen(TTGlyphPen, 0, 0, 8, 8),
        "EM_IN": _rect_pen(TTGlyphPen, 2, 2, 6, 6),
        "EMBLEM": empty, "ROW": empty, "GRID": empty,
    })
    fb.setupHorizontalMetrics({name: (1000, 0) for name in order})
    fb.setupHorizontalHeader(ascent=1000, descent=-200)
    fb.setupNameTable({"familyName": "Texture", "styleName": "Regular"})
    fb.setupOS2(sTypoAscender=1000, sTypoDescender=-200,
                usWinAscent=n * step, usWinDescent=200)
    fb.setupPost()
    fb.setupCPAL(TWO_PALETTES)

    grad = {
        "Format": ot.PaintFormat.PaintLinearGradient,
        "ColorLine": {"Extend": ot.ExtendMode.PAD,
                      "ColorStop": [
                          {"StopOffset": 0.0, "PaletteIndex": 0, "Alpha": 1.0},
                          {"StopOffset": 1.0, "PaletteIndex": 1, "Alpha": 1.0}]},
        "x0": 1, "y0": 1, "x1": 7, "y1": 7, "x2": 1, "y2": 7,
    }
    emblem = {"Format": ot.PaintFormat.PaintColrLayers, "Layers": [
        {"Format": ot.PaintFormat.PaintGlyph, "Glyph": "EM_OUT",
         "Paint": {"Format": ot.PaintFormat.PaintSolid, "PaletteIndex": 0,
                   "Alpha": 1.0}},
        {"Format": ot.PaintFormat.PaintGlyph, "Glyph": "EM_IN", "Paint": grad},
    ]}
    row = {"Format": ot.PaintFormat.PaintColrLayers, "Layers": [
        {"Format": ot.PaintFormat.PaintTranslate, "dx": c * step, "dy": 0,
         "Paint": {"Format": ot.PaintFormat.PaintColrGlyph, "Glyph": "EMBLEM"}}
        for c in range(n)]}
    grid = {"Format": ot.PaintFormat.PaintColrLayers, "Layers": [
        {"Format": ot.PaintFormat.PaintTranslate, "dx": 0, "dy": r * step,
         "Paint": {"Format": ot.PaintFormat.PaintColrGlyph, "Glyph": "ROW"}}
        for r in range(n)]}
    fb.font["COLR"] = cb.buildCOLR(
        {"EMBLEM": emblem, "ROW": row, "GRID": grid}, version=1)
    fb.save(out_path)
    return out_path


def build_clip_refs_font(out_path: str) -> str:
    """Same SUB referenced twice; square vs triangle site clips + translations."""
    FontBuilder, cb, ot, TTGlyphPen = _fonttools()
    fb = FontBuilder(1000, isTTF=True)
    order = [".notdef", "CLIP_A", "CLIP_B", "SUB_OUT", "SUB", "MAIN"]
    fb.setupGlyphOrder(order)
    fb.setupCharacterMap({})

    def triangle():
        p = TTGlyphPen(None)
        p.moveTo((0, 0)); p.lineTo((80, 0)); p.lineTo((40, 80)); p.closePath()
        return p.glyph()

    empty = TTGlyphPen(None).glyph()
    fb.setupGlyf({
        ".notdef": _rect_pen(TTGlyphPen, 0, 0, 10, 10),
        "CLIP_A": _rect_pen(TTGlyphPen, 0, 0, 80, 80),
        "CLIP_B": triangle(),
        "SUB_OUT": _rect_pen(TTGlyphPen, 0, 0, 100, 100),
        "SUB": empty, "MAIN": empty,
    })
    fb.setupHorizontalMetrics({n: (1000, 0) for n in order})
    sub_paint = {"Format": ot.PaintFormat.PaintGlyph, "Glyph": "SUB_OUT",
                 "Paint": {"Format": ot.PaintFormat.PaintLinearGradient,
                           "ColorLine": {"Extend": ot.ExtendMode.PAD,
                                         "ColorStop": [
                                             {"StopOffset": 0.0,
                                              "PaletteIndex": 0, "Alpha": 1.0},
                                             {"StopOffset": 1.0,
                                              "PaletteIndex": 1, "Alpha": 1.0}]},
                           "x0": 0, "y0": 0, "x1": 100, "y1": 0,
                           "x2": 0, "y2": 100}}
    main_paint = {"Format": ot.PaintFormat.PaintColrLayers, "Layers": [
        {"Format": ot.PaintFormat.PaintTranslate, "dx": 0, "dy": 0,
         "Paint": {"Format": ot.PaintFormat.PaintGlyph, "Glyph": "CLIP_A",
                   "Paint": {"Format": ot.PaintFormat.PaintColrGlyph,
                             "Glyph": "SUB"}}},
        {"Format": ot.PaintFormat.PaintTranslate, "dx": 160, "dy": 0,
         "Paint": {"Format": ot.PaintFormat.PaintGlyph, "Glyph": "CLIP_B",
                   "Paint": {"Format": ot.PaintFormat.PaintColrGlyph,
                             "Glyph": "SUB"}}},
    ]}
    fb.font["COLR"] = cb.buildCOLR({"SUB": sub_paint, "MAIN": main_paint},
                                    version=1)
    return _finish(fb, out_path,
                    [[(1, 0, 0, 1), (0, 0, 1, 1), (0, 0.8, 0, 1)]],
                    "ClipRefs")


def build_composite_font(out_path: str) -> str:
    """A PaintGlyph whose outline is a TrueType composite, plus alpha/nesting."""
    FontBuilder, cb, ot, TTGlyphPen = _fonttools()
    fb = FontBuilder(1000, isTTF=True)
    order = [".notdef", "PART_A", "PART_B", "COMP", "COMPDEMO"]
    fb.setupGlyphOrder(order)
    fb.setupCharacterMap({})
    pen_a = TTGlyphPen(None)
    pen_a.moveTo((0, 0)); pen_a.lineTo((40, 0)); pen_a.lineTo((40, 40))
    pen_a.lineTo((0, 40)); pen_a.closePath()
    part_a = pen_a.glyph()
    pen_b = TTGlyphPen(None)
    pen_b.moveTo((30, 30)); pen_b.lineTo((70, 30)); pen_b.lineTo((70, 70))
    pen_b.lineTo((30, 70)); pen_b.closePath()
    part_b = pen_b.glyph()
    comp_pen = TTGlyphPen({name: None for name in order})
    comp_pen.addComponent("PART_A", (1, 0, 0, 1, 0, 0))
    comp_pen.addComponent("PART_B", (1, 0, 0, 1, 0, 0))
    comp = comp_pen.glyph()
    empty = TTGlyphPen(None).glyph()
    fb.setupGlyf({".notdef": part_a, "PART_A": part_a, "PART_B": part_b,
                  "COMP": comp, "COMPDEMO": empty})
    fb.setupHorizontalMetrics({n: (1000, 0) for n in order})
    demo = {"Format": ot.PaintFormat.PaintGlyph, "Glyph": "COMP",
            "Paint": {"Format": ot.PaintFormat.PaintSolid, "PaletteIndex": 2,
                      "Alpha": 0.5}}
    fb.font["COLR"] = cb.buildCOLR({"COMPDEMO": demo}, version=1)
    return _finish(fb, out_path,
                   [[(1, 0, 0, 1), (0, 0, 1, 1), (0, 0.8, 0, 1)]],
                   "CompositeDemo")


# ----------------------------------------------------------------- malformed IO

class _RawCOLRTable:
    """Minimal TTFont table stand-in that serializes prebuilt COLR bytes."""

    def __init__(self, data: bytes):
        self._data = data

    def compile(self, ttFont=None):
        return self._data


def inject_raw_colr(base_font_path: str, out_path: str, colr_bytes: bytes) -> str:
    """Save a copy of ``base_font_path`` whose COLR table is exactly
    ``colr_bytes`` (directory length/checksum rebuilt by FontTools)."""
    from fontTools.ttLib import TTFont
    font = TTFont(base_font_path)
    font["COLR"] = _RawCOLRTable(colr_bytes)
    font.save(out_path)
    font.close()
    return out_path


def raw_colr_of(font_path: str) -> bytes:
    from colr_proof.colr_reader import read_raw_table
    data, font = read_raw_table(font_path, "COLR")
    font.close()
    return data


def _sfnt_table_entry(path: str, tag: bytes):
    with open(path, "rb") as fh:
        header = fh.read(12)
        if header[:4] not in (b"\x00\x01\x00\x00", b"OTTO", b"true"):
            raise ValueError(f"not an SFNT font: {path}")
        num = struct.unpack(">H", header[4:6])[0]
        directory = fh.read(16 * num)
    for i in range(num):
        rec = directory[i * 16:(i + 1) * 16]
        if rec[:4] == tag:
            checksum, offset, length = struct.unpack(">III", rec[4:16])
            return offset, length
    raise KeyError(tag)


def patch_colr_in_place(src: str, dst: str, patches) -> str:
    """Copy ``src`` to ``dst`` and apply ``(colr_relative_offset, bytes)``
    patches inside the COLR table (same-length binary mutation)."""
    offset, length = _sfnt_table_entry(src, b"COLR")
    data = bytearray(open(src, "rb").read())
    for rel, blob in patches:
        pos = offset + rel
        data[pos:pos + len(blob)] = blob
    with open(dst, "wb") as fh:
        fh.write(data)
    return dst


def cycle_colr_bytes() -> bytes:
    """Hand-built COLRv1 with two base glyphs whose PaintColrGlyph refs
    form a cycle: gid 1 (CYCA) -> gid 2 (CYCB) -> gid 1."""
    # Header (34 bytes), BaseGlyphList at 0x22 with 2 records (12 bytes),
    # then two 3-byte PaintColrGlyph records.
    hdr = bytearray(34)
    struct.pack_into(">H", hdr, 0, 1)          # version 1
    struct.pack_into(">H", hdr, 2, 0)           # num v0 records
    struct.pack_into(">I", hdr, 4, 0)           # v0 base offset
    struct.pack_into(">I", hdr, 8, 0)           # v0 layer offset
    struct.pack_into(">H", hdr, 12, 0)          # num v0 layers
    base_list_off = 34
    struct.pack_into(">I", hdr, 14, base_list_off)
    struct.pack_into(">I", hdr, 18, 0)          # LayerList NULL
    struct.pack_into(">I", hdr, 22, 0)          # ClipList NULL
    struct.pack_into(">I", hdr, 26, 0)          # VarIndexMap NULL
    struct.pack_into(">I", hdr, 30, 0)          # VarStore NULL

    a_off = base_list_off + 4 + 12              # 50: paint for gid1
    b_off = a_off + 3                           # 53: paint for gid2
    bl = bytearray()
    bl += struct.pack(">I", 2)                  # BaseGlyphCount
    # record 0: gid=1, paintOffset relative to BaseGlyphList start
    bl += struct.pack(">HI", 1, a_off - base_list_off)
    # record 1: gid=2
    bl += struct.pack(">HI", 2, b_off - base_list_off)
    assert len(bl) == 16  # count(4) + 2*6
    paint_a = bytes([11]) + struct.pack(">H", 2)  # PaintColrGlyph -> gid 2
    paint_b = bytes([11]) + struct.pack(">H", 1)  # PaintColrGlyph -> gid 1
    return bytes(hdr) + bytes(bl) + paint_a + paint_b


def truncated_colr_bytes(good_colr: bytes, cut: int) -> bytes:
    return good_colr[:cut]
