"""Glyph outline extraction through FontTools pens.

COLR ``PaintGlyph`` references a glyph ID and uses the *raw* glyf/CFF outline
coordinates in the font design grid.  FontTools' public
``TTFont.getGlyphSet()`` drawing path applies an ``hmtx.lsb - glyph.xMin``
alignment offset (identity for conventionally-built fonts whose lsb equals
xMin, but not for every fixture), so this module draws directly from the
raw ``glyf`` table through a tiny glyph-set adapter.  ``SVGPathPen`` (via
``DecomposingPen``) resolves and transforms TrueType composite components,
including nested ones, into one path ``d`` in the referenced glyph's design
coordinate system (Y-up, matching the COLR space).
"""

from __future__ import annotations

from typing import Dict, Optional, Tuple

from .errors import ColrReferenceOutOfRangeError


class _RawGlyph:
    __slots__ = ("_glyph", "_glyf")

    def __init__(self, glyph, glyf) -> None:
        self._glyph = glyph
        self._glyf = glyf

    def draw(self, pen) -> None:
        # offset stays 0: COLR consumes the stored outline coordinates.
        self._glyph.draw(pen, self._glyf, 0)


class _RawGlyfSet:
    """Minimal glyph set backed directly by the raw glyf table."""

    def __init__(self, font) -> None:
        self._glyf = font["glyf"]

    def __getitem__(self, glyph_name: str) -> _RawGlyph:
        return _RawGlyph(self._glyf[glyph_name], self._glyf)

    def __contains__(self, glyph_name: str) -> bool:
        return glyph_name in self._glyf.glyphs


class OutlineStore:
    def __init__(self, font) -> None:
        self._font = font
        self.glyph_order = list(font.getGlyphOrder())
        self.num_glyphs = len(self.glyph_order)
        self._glyph_set = _RawGlyfSet(font)
        self._d_cache: Dict[int, str] = {}
        self._bounds_cache: Dict[int, Optional[Tuple[float, float, float, float]]] = {}

    def name_for_gid(self, gid: int) -> str:
        if 0 <= gid < len(self.glyph_order):
            return self.glyph_order[gid]
        return f"glyph{gid:05d}"

    def path_d(self, gid: int) -> str:
        cached = self._d_cache.get(gid)
        if cached is not None:
            return cached
        if gid < 0 or gid >= self.num_glyphs:
            raise ColrReferenceOutOfRangeError(
                f"Paint references glyphID {gid} but the font has "
                f"{self.num_glyphs} glyphs",
                table="glyf", reference=f"glyphID={gid}",
            )
        name = self.glyph_order[gid]
        from fontTools.pens.svgPathPen import SVGPathPen
        try:
            # FontTools >= 4.6x supports compact coordinate rounding.
            pen = SVGPathPen(self._glyph_set, precision=4)
        except TypeError:  # older FontTools: no ``precision`` parameter
            pen = SVGPathPen(self._glyph_set)
        try:
            self._glyph_set[name].draw(pen)
        except Exception as exc:  # malformed outline table etc.
            raise ColrReferenceOutOfRangeError(
                f"Cannot extract outline for glyph {name!r} (gid={gid}): {exc}",
                table="glyf", reference=f"glyphID={gid}({name!r})",
            ) from exc
        d = pen.getCommands() or ""
        self._d_cache[gid] = d
        return d

    def bounds(self, gid: int) -> Optional[Tuple[float, float, float, float]]:
        if gid in self._bounds_cache:
            return self._bounds_cache[gid]
        result: Optional[Tuple[float, float, float, float]] = None
        if 0 <= gid < self.num_glyphs:
            try:
                from fontTools.pens.boundsPen import BoundsPen
                pen = BoundsPen(self._glyph_set)
                self._glyph_set[self.glyph_order[gid]].draw(pen)
                if pen.bounds is not None:
                    xMin, yMin, xMax, yMax = pen.bounds
                    result = (float(xMin), float(yMin), float(xMax), float(yMax))
            except Exception:
                result = None
        self._bounds_cache[gid] = result
        return result
