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

"""Helpers for synthesising small TrueType source fonts in tests.

The fonts are real, reader-valid TTF binaries built with FontBuilder, so the
plate builder's strict parser is exercised against production style glyf
encodings rather than hand crafted byte arrays.
"""

from array import array

from fontTools.fontBuilder import FontBuilder
from fontTools.ttLib import TTFont
from fontTools.ttLib.tables._g_l_y_f import (
    Glyph,
    GlyphComponent,
    GlyphCoordinates,
    MORE_COMPONENTS,
)
from fontTools.ttLib.tables import ttProgram


def _simple_glyph(points, end_pts, flags=None):
    glyph = Glyph()
    glyph.numberOfContours = len(end_pts)
    glyph.coordinates = GlyphCoordinates(points)
    if flags is None:
        flags = [1] * len(points)
    glyph.flags = array("B", flags)
    glyph.endPtsOfContours = list(end_pts)
    glyph.program = ttProgram.Program()
    glyph.program.fromBytecode(b"")
    return glyph


def _empty_glyph():
    glyph = Glyph()
    glyph.numberOfContours = 0
    glyph.coordinates = GlyphCoordinates([])
    glyph.flags = array("B")
    glyph.endPtsOfContours = []
    glyph.program = ttProgram.Program()
    glyph.program.fromBytecode(b"")
    return glyph


def _composite_glyph(component_specs, glyph_order, is_last):
    glyph = Glyph()
    glyph.numberOfContours = -1
    glyph.components = []
    for index, spec in enumerate(component_specs):
        component = GlyphComponent()
        component.glyphName = spec["glyph"]
        component.flags = spec.get("flags", 0)
        if not is_last(index):
            component.flags |= MORE_COMPONENTS
        if "firstPt" in spec:
            component.firstPt = spec["firstPt"]
            component.secondPt = spec["secondPt"]
        else:
            component.x = spec["x"]
            component.y = spec["y"]
        if "transform" in spec:
            component.transform = spec["transform"]
        glyph.components.append(component)
    return glyph


def build_font(path, glyph_specs, cmap, metrics, *, units_per_em=1000):
    """Write a small TTF.

    ``glyph_specs`` maps glyph name to one of:

    * ``("empty",)``
    * ``("simple", points, end_pts)`` or
      ``("simple", points, end_pts, flags)``
    * ``("composite", [component_spec, ...])`` where each component spec is
      a dict with ``glyph`` plus either ``x``/``y`` translation or
      ``firstPt``/``secondPt`` point alignment (and optional ``flags`` and
      ``transform``).

    ``metrics`` maps glyph name to (advance, lsb).
    """
    glyph_order = [".notdef"] + list(glyph_specs.keys())
    glyphs = {".notdef": _empty_glyph()}
    last_index = len(glyph_specs) - 1
    for index, (name, spec) in enumerate(glyph_specs.items()):
        kind = spec[0]
        if kind == "empty":
            glyphs[name] = _empty_glyph()
        elif kind == "simple":
            glyphs[name] = _simple_glyph(*spec[1:])
        elif kind == "composite":
            glyphs[name] = _composite_glyph(
                spec[1],
                glyph_order,
                is_last=lambda i, index=index: i == len(spec[1]) - 1,
            )
        else:  # pragma: no cover - test helper sanity
            raise AssertionError(kind)

    fb = FontBuilder(units_per_em, isTTF=True)
    fb.setupGlyphOrder(glyph_order)
    fb.setupCharacterMap(cmap)
    fb.setupGlyf(glyphs)
    full_metrics = {".notdef": (0, 0)}
    full_metrics.update(metrics)
    fb.setupHorizontalMetrics(full_metrics)
    fb.setupHorizontalHeader()
    fb.setupNameTable(
        {
            "familyName": "TestFont",
            "styleName": "Regular",
            "fullName": "TestFont Regular",
            "psName": "TestFont-Regular",
        }
    )
    fb.setupOS2()
    # Keep glyph names (post format 2) so unencoded component glyphs such as
    # "part" keep stable names when the file is reloaded by test helpers.
    fb.setupPost(keepGlyphNames=True)
    fb.save(path)
    return path


def reload_font(path):
    return TTFont(path, recalcBBoxes=False)
