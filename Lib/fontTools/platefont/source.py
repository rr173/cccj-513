# Copyright 2026 The FontTools Authors. All Rights Reserved.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Loading and per glyph validation of individual source fonts.

A :class:`SourceFont` wraps everything the plate builder may ask of one
input font: its Unicode cmap, its horizontal metrics, raw ``glyf``/``loca``
bytes and lazily validated glyph records.  Font level damage (bad sfnt
magic, unreadable directory/cmap/glyph locations) makes the whole source
unusable.  Glyph level damage is isolated: only candidate glyphs that depend
on a bad record fail, while every other glyph of the same font stays
selectable.
"""

import os
import struct

from fontTools.ttLib import TTFont, TTLibError

from .glyfparse import GlyphParseError, expand_glyph, parse_glyph, parse_loca

MAX_GLYPHS = 32768
REQUIRED_TABLES = ("cmap", "glyf", "head", "hhea", "hmtx", "loca", "maxp")
# Tables that mark colour fonts or variable fonts, both outside scope.
COLOR_TABLES = ("COLR", "CPAL", "CBDT", "CBLC", "sbix", "SVG ")


class FontUnusable(Exception):
    """The source as a whole cannot participate in the build."""

    def __init__(self, reason, message):
        super().__init__(message)
        self.reason = reason
        self.message = message


class GlyphUnavailable(Exception):
    """A particular glyph of an otherwise usable source cannot be selected."""

    def __init__(self, reason, message, *, component=None):
        super().__init__(message)
        self.reason = reason
        self.message = message
        self.component = component


class DamageRecord:
    """One distinct glyph level problem found in a source font."""

    __slots__ = ("kind", "glyph_id", "component_id", "message")

    def __init__(self, kind, glyph_id, message, component_id=None):
        self.kind = kind
        self.glyph_id = glyph_id
        self.component_id = component_id
        self.message = message

    def as_dict(self):
        return {
            "kind": self.kind,
            "glyph_id": self.glyph_id,
            "component_id": self.component_id,
            "message": self.message,
        }

    def __eq__(self, other):
        return (
            isinstance(other, DamageRecord)
            and self.kind == other.kind
            and self.glyph_id == other.glyph_id
            and self.component_id == other.component_id
        )

    def __hash__(self):
        return hash((self.kind, self.glyph_id, self.component_id))


class SourceFont:
    """A validated source font with on demand glyph parsing."""

    def __init__(self, source_id, path):
        self.source_id = source_id
        self.path = path
        self.font = None
        self.units_per_em = None
        self.num_glyphs = 0
        self._raw_glyf = None
        self._locations = None
        self._glyph_cache = {}
        self._damage = {}
        self._cmap = {}
        self._metrics_by_gid = {}

    # ------------------------------------------------------------------ load
    def load(self):
        """Open and structurally validate the font.

        Raises :class:`FontUnusable` for font level problems; on success the
        instance is ready for per glyph queries.
        """
        try:
            if not os.path.isfile(self.path):
                raise FontUnusable(
                    "unreadable_file",
                    "font file does not exist: %s" % self.path,
                )
            font = TTFont(
                self.path, recalcBBoxes=False, recalcTimestamp=False
            )
        except FontUnusable:
            raise
        except TTLibError as exc:
            raise FontUnusable("bad_font_structure", str(exc))
        except Exception as exc:  # pragma: no cover - defensive
            raise FontUnusable(
                "unreadable_file",
                "%s: %s" % (type(exc).__name__, exc),
            )

        self.font = font
        try:
            self._check_tables()
            self._check_font_kind()
            self.units_per_em = font["head"].unitsPerEm
            self.num_glyphs = font["maxp"].numGlyphs
            if self.num_glyphs <= 0 or self.num_glyphs > MAX_GLYPHS:
                raise FontUnusable(
                    "unsupported_font",
                    "numGlyphs %d is outside the supported range (1..%d)"
                    % (self.num_glyphs, MAX_GLYPHS),
                )
            self._load_cmap()
            self._load_locations()
            self._load_metrics()
        except FontUnusable:
            self.close()
            raise

    def _check_tables(self):
        missing = [tag for tag in REQUIRED_TABLES if tag not in self.font]
        if missing:
            raise FontUnusable(
                "bad_font_structure",
                "font is missing required table(s): %s" % ", ".join(missing),
            )
        if "CFF " in self.font or "CFF2" in self.font:
            raise FontUnusable(
                "unsupported_font",
                "CFF based OpenType fonts are not supported; a TrueType "
                "glyf font is required",
            )

    def _check_font_kind(self):
        if "fvar" in self.font:
            raise FontUnusable(
                "unsupported_font", "variable fonts (fvar) are not supported"
            )
        colour = [tag for tag in COLOR_TABLES if tag in self.font]
        if colour:
            raise FontUnusable(
                "unsupported_font",
                "colour font tables are not supported: %s" % ", ".join(colour),
            )

    def _load_cmap(self):
        try:
            cmap = self.font.getBestCmap()
        except (TTLibError, struct.error) as exc:
            raise FontUnusable("bad_cmap", "cannot read cmap table: %s" % exc)
        if cmap is None:
            raise FontUnusable(
                "bad_cmap", "font has no Unicode character map"
            )
        # Resolve glyph names to ids once; drop entries that do not resolve.
        glyph_order = self.font.getGlyphOrder()
        name_to_id = {name: i for i, name in enumerate(glyph_order)}
        resolved = {}
        for codepoint, glyph_name in cmap.items():
            gid = name_to_id.get(glyph_name)
            if gid is not None:
                resolved[int(codepoint)] = gid
        self._cmap = resolved

    def _load_locations(self):
        try:
            raw_glyf = self.font.getTableData("glyf")
            raw_loca = self.font.getTableData("loca")
        except (TTLibError, KeyError) as exc:
            raise FontUnusable(
                "bad_glyph_locations",
                "cannot read glyf/loca table bytes: %s" % exc,
            )
        long_format = bool(self.font["head"].indexToLocFormat)
        try:
            self._locations = parse_loca(
                raw_loca, self.num_glyphs, long_format
            )
        except GlyphParseError as exc:
            raise FontUnusable("bad_glyph_locations", exc.message)
        self._raw_glyf = raw_glyf

    def _load_metrics(self):
        hmtx = self.font["hmtx"]
        glyph_order = self.font.getGlyphOrder()
        metrics = {}
        for gid, name in enumerate(glyph_order):
            if name in hmtx.metrics:
                metrics[gid] = hmtx.metrics[name]
        self._metrics_by_gid = metrics

    # --------------------------------------------------------------- queries
    @property
    def damage(self):
        """All distinct :class:`DamageRecord` objects found so far."""
        return list(self._damage.values())

    def glyph_id_for_codepoint(self, codepoint):
        return self._cmap.get(codepoint)

    def metrics_for_gid(self, gid):
        """Return ``(advance_width, left_side_bearing)`` for glyph ``gid``."""
        return self._metrics_by_gid.get(gid, (0, 0))

    def _record_damage(self, gid, exc):
        component = exc.component
        key = (exc.kind, gid, component)
        if key not in self._damage:
            self._damage[key] = DamageRecord(
                exc.kind, gid, exc.message, component
            )

    def get_parsed_glyph(self, gid):
        """Return a validated :class:`~.glyfparse.ParsedGlyph`.

        Raises :class:`GlyphParseError` for damaged/unsupported records.
        Results are memoised, including failures, so a bad glyph is parsed
        exactly once.
        """
        if gid in self._glyph_cache:
            cached = self._glyph_cache[gid]
            if isinstance(cached, GlyphParseError):
                raise cached
            return cached
        try:
            start = self._locations[gid]
            end = self._locations[gid + 1]
            parsed = parse_glyph(
                gid, self._raw_glyf, start, end, self.num_glyphs
            )
        except GlyphParseError as exc:
            self._record_damage(gid, exc)
            self._glyph_cache[gid] = exc
            raise
        self._glyph_cache[gid] = parsed
        return parsed

    def evaluate_glyph(self, gid):
        """Validate glyph ``gid`` and all of its component dependencies.

        Returns a :class:`~.glyfparse.FlatOutline` (or ``None`` for a legal
        empty glyph).  Raises :class:`GlyphUnavailable` if the glyph or any
        dependency is damaged or unsupported.  All damage encountered is
        recorded on this source for the final report.
        """

        def get_glyph(dependency_gid):
            # get_parsed_glyph already records distinct damage against the
            # glyph that actually carries the bad record; cross character
            # isolation comes naturally from this per gid memoisation.
            return self.get_parsed_glyph(dependency_gid)

        try:
            return expand_glyph(gid, get_glyph)
        except GlyphParseError as exc:
            self._record_damage(gid, exc)
            raise GlyphUnavailable(
                exc.kind, exc.message, component=exc.component
            )

    def close(self):
        if self.font is not None:
            self.font.close()
            self.font = None
