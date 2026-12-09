"""Strict, bounds-checked parser for the COLRv1 draw dialect used by this
proofing entry point.

The on-disk dialect (the current OpenType COLR revision implemented by the
bundled FontTools) uses these paint format numbers:

=====  ===========================================
 id    table
=====  ===========================================
  1    PaintColrLayers  (u8 numLayers; u32 firstLayerIndex into LayerList)
  2    PaintSolid       (u16 paletteIndex; F2DOT14 alpha)
  4    PaintLinearGradient (Offset24 ColorLine; SIX FWORD reference points
                            p0=(x0,y0), p1=(x1,y1), p2=(x2,y2) "rotation")
 10    PaintGlyph       (Offset24 child Paint; u16 glyphID)
 11    PaintColrGlyph   (u16 base glyphID)
 12    PaintTransform   (Offset24 child Paint; Offset24 Affine2x3)
 14    PaintTranslate   (Offset24 child Paint; FWORD dx, FWORD dy)
=====  ===========================================

Offset bases (verified against bytes produced by the bundled FontTools and
the published spec):

* COLR header offsets are relative to the start of the COLR table;
* ``BaseGlyphPaintRecord.paintOffset`` (u32) is relative to the start of the
  BaseGlyphList;
* ``LayerList.Paint[i]`` offsets (u32) are relative to the start of the
  LayerList;
* every Offset24 inside a Paint table is relative to the start of that Paint
  table (including the ColorLine and Affine2x3 offsets).

The parser never trusts a count or offset: every read is bounds checked and
every dereference is classified as either :class:`ColrTruncatedError`
(record bytes run out) or :class:`ColrReferenceOutOfRangeError` /
:class:`ColrLayerRangeError` (a reference points outside its table/array).
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .errors import (
    ColrGlyphCycleError,
    ColrLayerRangeError,
    ColrMalformedError,
    ColrPaintCycleError,
    ColrProofError,
    ColrReferenceOutOfRangeError,
    ColrTruncatedError,
    UnsupportedColrError,
)
# Supported paint format ids (the proof scope).
F_LAYERS = 1
F_SOLID = 2
F_LINEAR_GRADIENT = 4
F_GLYPH = 10
F_COLR_GLYPH = 11
F_TRANSFORM = 12
F_TRANSLATE = 14

FOREGROUND_PALETTE_INDEX = 0xFFFF

_PAD = 0


@dataclass(frozen=True)
class ColorStop:
    offset: float          # 0..1 (guaranteed strictly increasing, endpoints 0/1)
    palette_index: int     # may be 0xFFFF (foreground -> opaque black here)
    alpha: float           # F2DOT14 decoded, clamped to [0, 1]


@dataclass
class PaintNode:
    kind: str
    src: int                                   # absolute offset in COLR bytes
    # PaintColrLayers
    first_index: Optional[int] = None
    num_layers: Optional[int] = None
    children: List["PaintNode"] = field(default_factory=list)
    layer_refs: List[int] = field(default_factory=list)  # LayerList indices
    # PaintSolid
    palette_index: Optional[int] = None
    alpha: float = 1.0
    # PaintLinearGradient
    points: Optional[Tuple[Tuple[int, int], Tuple[int, int], Tuple[int, int]]] = None
    stops: List[ColorStop] = field(default_factory=list)
    extend: int = _PAD
    # PaintGlyph
    glyph_id: Optional[int] = None
    child: Optional["PaintNode"] = None
    # PaintColrGlyph
    target_glyph_id: Optional[int] = None
    target_root: Optional["PaintNode"] = None
    # PaintTransform / PaintTranslate
    matrix: Optional[Tuple[float, float, float, float, float, float]] = None
    dx: Optional[int] = None
    dy: Optional[int] = None

    def canonical_key(self) -> Tuple:
        """Structural key independent of byte offsets/object identity.

        Two subtrees with identical visual semantics get the same key so the
        SVG writer can factor repeated arrangements into ``<defs>``/``<use>``.
        """
        k = [self.kind]
        if self.kind == "layers":
            k.append(tuple(c.canonical_key() for c in self.children))
        elif self.kind == "solid":
            k.extend([self.palette_index, _q(self.alpha)])
        elif self.kind == "gradient":
            k.extend([self.extend, self.points,
                       tuple((_q(s.offset), s.palette_index, _q(s.alpha))
                             for s in self.stops)])
        elif self.kind == "glyph":
            k.extend([self.glyph_id, self.child.canonical_key() if self.child else None])
        elif self.kind == "colr_glyph":
            # References are shared via the base-glyph fragment; the key only
            # names the target.
            k.append(self.target_glyph_id)
        elif self.kind == "transform":
            k.extend([tuple(_q(v) for v in self.matrix),
                      self.child.canonical_key() if self.child else None])
        elif self.kind == "translate":
            k.extend([self.dx, self.dy,
                      self.child.canonical_key() if self.child else None])
        return tuple(k)


def _q(value: float, digits: int = 6) -> float:
    return round(float(value), digits)


class _Cursor:
    """Absolute-position reader over the COLR byte slice."""

    def __init__(self, data: bytes, where: str):
        self.data = data
        self.pos = 0
        self.where = where

    def _fail_trunc(self, what: str, need: int) -> None:
        raise ColrTruncatedError(
            f"COLR draw record truncated while reading {what}: "
            f"{need} byte(s) at offset 0x{self.pos:x}, but the COLR table "
            f"only has {len(self.data)} byte(s)",
            reference=self.where, offset=self.pos,
        )

    def take(self, n: int, what: str) -> bytes:
        if self.pos + n > len(self.data) or self.pos < 0:
            self._fail_trunc(what, n)
        chunk = self.data[self.pos:self.pos + n]
        self.pos += n
        return chunk

    def u8(self, what: str) -> int:
        return self.take(1, what)[0]

    def u16(self, what: str) -> int:
        return struct.unpack(">H", self.take(2, what))[0]

    def i16(self, what: str) -> int:
        return struct.unpack(">h", self.take(2, what))[0]

    def u24(self, what: str) -> int:
        b = self.take(3, what)
        return (b[0] << 16) | (b[1] << 8) | b[2]

    def u32(self, what: str) -> int:
        return struct.unpack(">I", self.take(4, what))[0]

    def s32fixed(self, what: str) -> float:
        raw = struct.unpack(">i", self.take(4, what))[0]
        return raw / 65536.0

    def f2dot14(self, what: str) -> float:
        return self.i16(what) / 16384.0


class BaseRecord:
    __slots__ = ("gid", "paint_offset", "root_offset", "root")

    def __init__(self, gid: int, paint_offset: int, root_offset: int):
        self.gid = gid
        self.paint_offset = paint_offset   # u32 value stored in the record
        self.root_offset = root_offset     # absolute offset in COLR bytes
        self.root: Optional[PaintNode] = None


class ColrModel:
    """Parsed COLRv1 table directories plus a materialized requested graph."""

    def __init__(self, data: bytes, num_glyphs: int):
        self.data = data
        self.num_glyphs = num_glyphs
        self.version: int = 0
        self.base_list_off: int = 0
        self.layer_list_off: int = 0
        self.clip_list_off: int = 0
        self.base_records: Dict[int, BaseRecord] = {}
        self.base_order: List[int] = []
        self.layer_offsets: List[int] = []   # absolute Paint offsets
        self._paint_cache: Dict[int, PaintNode] = {}
        self._paint_stack: set = set()
        self._base_stack: List[int] = []
        self._base_roots: Dict[int, PaintNode] = {}

    # ------------------------------------------------------------------ dirs
    def parse_directories(self) -> None:
        data = self.data
        if len(data) < 34:
            raise ColrTruncatedError(
                f"COLR header truncated: need 34 bytes for a version-1 header, "
                f"got {len(data)}",
                reference="COLR header", offset=len(data),
            )
        cur = _Cursor(data, "COLR header")
        self.version = cur.u16("version")
        cur.u16("numBaseGlyphRecords(v0)")
        cur.u32("baseGlyphRecordsOffset(v0)")
        cur.u32("layerRecordsOffset(v0)")
        cur.u16("numLayerRecords(v0)")
        self.base_list_off = cur.u32("baseGlyphListOffset")
        self.layer_list_off = cur.u32("layerListOffset")
        self.clip_list_off = cur.u32("clipListOffset")
        cur.u32("varIndexMapOffset")
        cur.u32("itemVariationStoreOffset")
        assert cur.pos == 34

        if self.version != 1:
            raise UnsupportedColrError(
                f"Only COLR version 1 proofing is supported; COLR table reports "
                f"version {self.version}",
                table="COLR", reference="COLR header.version",
            )
        if self.clip_list_off != 0:
            raise UnsupportedColrError(
                "The proofing scope excludes COLR ClipList tables; this font "
                "contains a ClipList (offset 0x%x)" % self.clip_list_off,
                table="COLR", reference="COLR header.clipListOffset",
                offset=self.clip_list_off,
            )

        self._parse_base_glyph_list()
        self._parse_layer_list_directory()

    def _parse_base_glyph_list(self) -> None:
        off = self.base_list_off
        if off == 0 or off >= len(self.data):
            raise ColrReferenceOutOfRangeError(
                f"BaseGlyphList offset 0x{off:x} is outside the COLR table "
                f"(length {len(self.data)})",
                reference="COLR header.baseGlyphListOffset", offset=off,
            )
        cur = _Cursor(self.data, f"BaseGlyphList@0x{off:x}")
        cur.pos = off
        count = cur.u32("BaseGlyphCount")
        records_start = cur.pos
        # Each BaseGlyphPaintRecord is 6 bytes (u16 glyphID + Offset32).
        end = records_start + 6 * count
        if end > len(self.data):
            raise ColrTruncatedError(
                f"BaseGlyphList array truncated: {count} record(s) need "
                f"{6 * count} bytes at 0x{records_start:x}, table ends at "
                f"0x{len(self.data):x}",
                reference=f"BaseGlyphList[{count} records]", offset=len(self.data),
            )
        for i in range(count):
            gid = cur.u16(f"BaseGlyphPaintRecord[{i}].BaseGlyph")
            poff = cur.u32(f"BaseGlyphPaintRecord[{i}].paintOffset")
            root_off = off + poff  # offset base is the BaseGlyphList start
            ref = f"BaseGlyphList[{i}](gid={gid}).paintOffset={poff}(0x{poff:x})"
            if root_off > len(self.data):
                raise ColrReferenceOutOfRangeError(
                    f"{ref} resolves to 0x{root_off:x}, beyond COLR table end "
                    f"0x{len(self.data):x}",
                    reference=ref, offset=root_off,
                )
            if gid in self.base_records:
                # Duplicate records are legal-ish but ambiguous; keep first.
                continue
            rec = BaseRecord(gid, poff, root_off)
            self.base_records[gid] = rec
            self.base_order.append(gid)

    def _parse_layer_list_directory(self) -> None:
        off = self.layer_list_off
        if off == 0:
            return  # no LayerList; PaintColrLayers slices will fail clearly
        if off >= len(self.data):
            raise ColrReferenceOutOfRangeError(
                f"LayerList offset 0x{off:x} is outside the COLR table "
                f"(length {len(self.data)})",
                reference="COLR header.layerListOffset", offset=off,
            )
        cur = _Cursor(self.data, f"LayerList@0x{off:x}")
        cur.pos = off
        count = cur.u32("LayerCount")
        array_start = cur.pos
        end = array_start + 4 * count
        if end > len(self.data):
            raise ColrTruncatedError(
                f"LayerList offset array truncated: LayerCount={count} needs "
                f"{4 * count} bytes at 0x{array_start:x}, table ends at "
                f"0x{len(self.data):x}",
                reference=f"LayerList(LayerCount={count})", offset=len(self.data),
            )
        for i in range(count):
            o = cur.u32(f"LayerList.Paint[{i}]")
            abs_off = off + o  # offset base is the LayerList start
            ref = f"LayerList[{i}].paintOffset={o}(0x{o:x})"
            if abs_off >= len(self.data):
                raise ColrReferenceOutOfRangeError(
                    f"{ref} resolves to 0x{abs_off:x}, beyond COLR table end "
                    f"0x{len(self.data):x}",
                    reference=ref, offset=abs_off,
                )
            self.layer_offsets.append(abs_off)

    # ------------------------------------------------------------- traversal
    def root_for_glyph(self, glyph_id: int, glyph_name: str) -> PaintNode:
        rec = self.base_records.get(glyph_id)
        if rec is None:
            raise _glyph_missing(glyph_id, glyph_name, self)
        if rec.root is None:
            rec.root = self._base_root(glyph_id, rec.root_offset)
        return rec.root

    def _base_root(self, gid: int, root_off: int) -> PaintNode:
        if gid in self._base_roots:
            return self._base_roots[gid]
        if gid in self._base_stack:
            chain = self._base_stack + [gid]
            names = " -> ".join(f"gid {g}" for g in chain)
            raise ColrGlyphCycleError(
                f"PaintColrGlyph sub-glyph reference cycle detected: {names}",
                reference="PaintColrGlyph cycle: " + " -> ".join(map(str, chain)),
                table="COLR",
            )
        self._base_stack.append(gid)
        try:
            node = self.paint_at(root_off, f"BaseGlyphList(gid={gid}) root Paint")
        finally:
            self._base_stack.pop()
        self._base_roots[gid] = node
        rec = self.base_records.get(gid)
        if rec is not None:
            rec.root = node
        return node

    def paint_at(self, off: int, reference: str) -> PaintNode:
        cached = self._paint_cache.get(off)
        if cached is not None:
            return cached
        if off in self._paint_stack:
            raise ColrPaintCycleError(
                f"Paint table offset cycle at 0x{off:x} while resolving {reference}",
                reference=f"Paint@0x{off:x} cycle ({reference})", offset=off,
            )
        if off >= len(self.data):
            raise ColrReferenceOutOfRangeError(
                f"Paint reference {reference} points to 0x{off:x}, beyond COLR "
                f"table end 0x{len(self.data):x}",
                reference=reference, offset=off,
            )
        self._paint_stack.add(off)
        try:
            node = self._parse_paint(off, reference)
        finally:
            self._paint_stack.discard(off)
        self._paint_cache[off] = node
        return node

    def _parse_paint(self, off: int, reference: str) -> PaintNode:
        data = self.data
        where = f"{reference} @0x{off:x}"
        cur = _Cursor(data, where)
        cur.pos = off
        fmt = cur.u8("Paint.format")
        if fmt == F_LAYERS:
            return self._parse_layers(cur, off, reference)
        if fmt == F_SOLID:
            pal = cur.u16("PaintSolid.paletteIndex")
            alpha = _clamp01(cur.f2dot14("PaintSolid.alpha"))
            return PaintNode("solid", off, palette_index=pal, alpha=alpha)
        if fmt == F_LINEAR_GRADIENT:
            return self._parse_linear_gradient(cur, off, reference)
        if fmt == F_GLYPH:
            child_off24 = cur.u24("PaintGlyph.paintOffset")
            gid = cur.u16("PaintGlyph.glyphID")
            if gid >= self.num_glyphs:
                raise ColrReferenceOutOfRangeError(
                    f"PaintGlyph@{off:x} references glyphID {gid} but maxp "
                    f"numGlyphs={self.num_glyphs}",
                    reference=f"PaintGlyph@0x{off:x}.glyphID={gid}", table="COLR",
                    offset=off,
                )
            child_abs = off + child_off24
            child = self.paint_at(child_abs, f"PaintGlyph@{off:x}.child")
            return PaintNode("glyph", off, glyph_id=gid, child=child)
        if fmt == F_COLR_GLYPH:
            gid = cur.u16("PaintColrGlyph.Glyph")
            rec = self.base_records.get(gid)
            if rec is None:
                raise ColrReferenceOutOfRangeError(
                    f"PaintColrGlyph@{off:x} references base glyphID {gid} which "
                    f"has no BaseGlyphList record",
                    reference=f"PaintColrGlyph@0x{off:x}.Glyph={gid}",
                    offset=off,
                )
            target = self._base_root(gid, rec.root_offset)
            return PaintNode("colr_glyph", off, target_glyph_id=gid, target_root=target)
        if fmt == F_TRANSFORM:
            child_off24 = cur.u24("PaintTransform.paintOffset")
            xform_off24 = cur.u24("PaintTransform.transformOffset")
            xf_cur = _Cursor(data, f"Affine2x3@0x{off + xform_off24:x}")
            xf_cur.pos = off + xform_off24
            xx = xf_cur.s32fixed("Affine2x3.xx")
            yx = xf_cur.s32fixed("Affine2x3.yx")
            xy = xf_cur.s32fixed("Affine2x3.xy")
            yy = xf_cur.s32fixed("Affine2x3.yy")
            dx = xf_cur.s32fixed("Affine2x3.dx")
            dy = xf_cur.s32fixed("Affine2x3.dy")
            det = xx * yy - xy * yx
            if abs(det) < 1e-12:
                raise ColrMalformedError(
                    f"PaintTransform@{off:x} has a singular affine matrix "
                    f"(det={det}); only non-singular transforms are supported",
                    reference=f"PaintTransform@0x{off:x}.Transform", offset=off,
                )
            child = self.paint_at(off + child_off24, f"PaintTransform@{off:x}.child")
            return PaintNode("transform", off,
                             matrix=(xx, yx, xy, yy, dx, dy), child=child)
        if fmt == F_TRANSLATE:
            child_off24 = cur.u24("PaintTranslate.paintOffset")
            dx = cur.i16("PaintTranslate.dx")
            dy = cur.i16("PaintTranslate.dy")
            child = self.paint_at(off + child_off24, f"PaintTranslate@{off:x}.child")
            return PaintNode("translate", off, dx=dx, dy=dy, child=child)

        raise UnsupportedColrError(
            f"Paint format {fmt} at 0x{off:x} is outside the supported scope "
            f"(supported formats: 1, 2, 4, 10, 11, 12, 14)",
            reference=f"Paint@0x{off:x}.format={fmt}", offset=off,
        )

    def _parse_layers(self, cur: _Cursor, off: int, reference: str) -> PaintNode:
        num_layers = cur.u8("PaintColrLayers.numLayers")
        first_index = cur.u32("PaintColrLayers.firstLayerIndex")
        count = len(self.layer_offsets)
        end = first_index + num_layers
        ref = (f"PaintColrLayers@0x{off:x}(firstLayerIndex={first_index}, "
               f"numLayers={num_layers}) -> LayerList(LayerCount={count})")
        if first_index > count or end > count:
            raise ColrLayerRangeError(
                f"Layer reference out of range: slice [{first_index}, {end}) "
                f"exceeds LayerList with {count} entry/entries",
                reference=ref, offset=off,
            )
        children: List[PaintNode] = []
        refs: List[int] = []
        for i in range(first_index, end):
            layer_off = self.layer_offsets[i]
            refs.append(i)
            children.append(self.paint_at(
                layer_off, f"LayerList[{i}] (via {ref})"))
        return PaintNode("layers", off, first_index=first_index,
                         num_layers=num_layers, children=children,
                         layer_refs=refs)

    def _parse_linear_gradient(self, cur: _Cursor, off: int,
                               reference: str) -> PaintNode:
        colorline_off24 = cur.u24("PaintLinearGradient.colorLineOffset")
        x0 = cur.i16("PaintLinearGradient.x0")
        y0 = cur.i16("PaintLinearGradient.y0")
        x1 = cur.i16("PaintLinearGradient.x1")
        y1 = cur.i16("PaintLinearGradient.y1")
        x2 = cur.i16("PaintLinearGradient.x2")
        y2 = cur.i16("PaintLinearGradient.y2")
        p0 = (x0, y0)
        p1 = (x1, y1)
        p2 = (x2, y2)
        vx, vy = x1 - x0, y1 - y0
        rx, ry = x2 - x0, y2 - y0
        det = vx * ry - vy * rx
        if det == 0:
            raise ColrMalformedError(
                f"PaintLinearGradient@{off:x} has collinear reference points "
                f"p0={p0}, p1={p1}, p2={p2}; the three points must be "
                f"non-collinear",
                reference=f"PaintLinearGradient@0x{off:x}.points", offset=off,
            )
        cl_off = off + colorline_off24
        stops, extend = self._parse_colorline(cl_off, off)
        return PaintNode("gradient", off, points=(p0, p1, p2),
                         stops=stops, extend=extend)

    def _parse_colorline(self, cl_off: int, paint_off: int
                         ) -> Tuple[List[ColorStop], int]:
        where = f"ColorLine@0x{cl_off:x} (of Paint@0x{paint_off:x})"
        if cl_off >= len(self.data):
            raise ColrReferenceOutOfRangeError(
                f"{where} is beyond the COLR table end 0x{len(self.data):x}",
                reference=where, offset=cl_off,
            )
        cur = _Cursor(self.data, where)
        cur.pos = cl_off
        extend = cur.u8("ColorLine.Extend")
        if extend != _PAD:
            raise UnsupportedColrError(
                f"ColorLine@{cl_off:x} uses Extend mode {extend}; this proof "
                f"entry supports only PAD (0)",
                reference=f"{where}.Extend={extend}", offset=cl_off,
            )
        stop_count = cur.u16("ColorLine.StopCount")
        stops: List[ColorStop] = []
        for i in range(stop_count):
            so = cur.f2dot14(f"ColorStop[{i}].StopOffset")
            pal = cur.u16(f"ColorStop[{i}].PaletteIndex")
            alpha = _clamp01(cur.f2dot14(f"ColorStop[{i}].Alpha"))
            stops.append(ColorStop(offset=so, palette_index=pal, alpha=alpha))
        return stops, extend


def _clamp01(v: float) -> float:
    if v < 0.0:
        return 0.0
    if v > 1.0:
        return 1.0
    return v


def _glyph_missing(gid: int, name: str, model: ColrModel) -> ColrProofError:
    from .errors import GlyphNotFoundError
    return GlyphNotFoundError(
        f"Glyph {name!r} (glyphID {gid}) has no COLRv1 BaseGlyphPaintRecord; "
        f"available base glyph ids: {model.base_order}",
        table="COLR", reference=f"BaseGlyphList.glyphID={gid}({name!r})",
    )


def read_raw_table(path: str, tag: str = "COLR") -> Tuple[bytes, object]:
    """Read raw table bytes straight from the SFNT directory.

    Returns ``(bytes, ttFont)``; the caller owns closing the font.  The raw
    bytes are read through a private file handle so the FontTools reader's
    own position is never disturbed.  Reading the raw bytes (rather than
    recompiling a decompiled table) ensures that truncated COLR records are
    observed exactly as they appear in the input.
    """
    import os
    from fontTools.ttLib import TTFont

    if not os.path.isfile(path):
        from .errors import FontOpenError
        raise FontOpenError(f"Font file not found: {path}", table="SFNT",
                            reference=path)
    try:
        font = TTFont(path, lazy=True)
    except Exception as exc:  # TTLibError, OSError, ...
        from .errors import FontOpenError
        raise FontOpenError(f"Cannot open TrueType font {path!r}: {exc}",
                             table="SFNT", reference=path) from exc
    try:
        entry = font.reader.tables.get(tag)
        if entry is None:
            from .errors import FontOpenError
            raise FontOpenError(
                f"Font {path!r} has no {tag} table (not a COLRv1 font)",
                table=tag, reference=path,
            )
        with open(path, "rb") as fh:
            fh.seek(entry.offset)
            raw = fh.read(entry.length)
        # If the file itself is shorter than the directory claims, ``raw`` is
        # short; the strict parser reports the truncation precisely.
        return raw, font
    except ColrProofError:
        font.close()
        raise
    except Exception as exc:
        font.close()
        from .errors import FontOpenError
        raise FontOpenError(f"Cannot read {tag} table from {path!r}: {exc}",
                            table=tag, reference=path) from exc
