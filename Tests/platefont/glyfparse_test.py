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

"""Unit tests for the strict glyf/loca binary parser."""

import os
import shutil

import pytest

from fontTools.ttLib import TTFont

from fontTools.platefont import glyfparse
from fontTools.platefont.glyfparse import (
    GlyphParseError,
    expand_glyph,
    parse_glyph,
    parse_loca,
)
from fontTools.platefont.source import SourceFont

from fontmaker import build_font
from corrupter import (
    add_component_cycle,
    corrupt_component_gid,
    corrupt_component_point_args,
    glyph_record_range,
    raw_tables,
    truncate_glyph_record,
)


def _load_source(path):
    source = SourceFont("s", path)
    source.load()
    return source


def test_parse_loca_short_and_long_form():
    import struct

    offsets = [0, 0, 10, 24, 40]
    # Short loca stores half offsets (all values are even).
    raw_short = b"".join(struct.pack(">H", v // 2) for v in offsets)
    assert parse_loca(raw_short, len(offsets) - 1, False) == offsets
    raw_long = b"".join(struct.pack(">I", v) for v in offsets)
    assert parse_loca(raw_long, len(offsets) - 1, True) == offsets


def test_parse_loca_truncated_raises():
    with pytest.raises(GlyphParseError) as info:
        parse_loca(b"\x00\x00", num_glyphs=3, long_format=True)
    assert info.value.kind == "loca_truncated"


def test_simple_glyph_roundtrip(source_paths):
    source = _load_source(source_paths["srcA"])
    try:
        gid = source.glyph_id_for_codepoint(0x41)
        outline = source.evaluate_glyph(gid)
        assert outline.point_count == 5
        assert outline.end_pts == [4]
        # Coordinates survive the strict binary decode unchanged.
        assert outline.coordinates == [
            (10, 0),
            (10, 100),
            (50, 200),
            (90, 100),
            (90, 0),
        ]
    finally:
        source.close()


def test_repeated_flags_decode_with_correct_count(workdir):
    # Six collinear on-curve points make fontTools emit a flagRepeat run;
    # the repeat byte counts additional repeats, so the flag applies
    # 1 + count times.
    points = [(index, 0) for index in range(6)]
    path = os.path.join(str(workdir), "repeat.ttf")
    build_font(path, {"R": ("simple", points, [5])}, {0x52: "R"}, {"R": (20, 0)})

    font = TTFont(path)
    try:
        assert any(byte & 0x08 for byte in font.getTableData("glyf"))
    finally:
        font.close()

    source = _load_source(path)
    try:
        outline = source.evaluate_glyph(
            source.glyph_id_for_codepoint(0x52)
        )
        assert outline.point_count == 6
        assert outline.coordinates == points
    finally:
        source.close()


def test_empty_glyph_is_selectable(source_paths):
    source = _load_source(source_paths["srcA"])
    try:
        gid = source.glyph_id_for_codepoint(0x20)
        assert source.evaluate_glyph(gid) is None
    finally:
        source.close()


def test_translation_composite_flattening(source_paths):
    source = _load_source(source_paths["srcA"])
    try:
        gid = source.glyph_id_for_codepoint(0x43)
        outline = source.evaluate_glyph(gid)
        # A (5 points) followed by B translated by (100, 10) (4 points).
        assert outline.point_count == 9
        assert outline.end_pts == [4, 8]
        assert outline.coordinates[5:] == [
            (100, 10),
            (100, 80),
            (140, 80),
            (140, 10),
        ]
    finally:
        source.close()


def test_multilevel_composite_flattening(source_paths):
    source = _load_source(source_paths["srcA"])
    try:
        gid = source.glyph_id_for_codepoint(0x44)  # D -> C -> A, B
        outline = source.evaluate_glyph(gid)
        assert outline.point_count == 9
        assert outline.end_pts == [4, 8]
    finally:
        source.close()


def test_point_alignment_preserves_position_change(source_paths):
    source = _load_source(source_paths["srcB"])
    try:
        gid = source.glyph_id_for_codepoint(0x48)
        outline = source.evaluate_glyph(gid)
        # Parent point 2 = (200, 300); child point 0 = (5, 5); the aligned
        # G component is shifted by (195, 295), so its four points land at
        # (200,300), (220,300), (220,320), (200,320).  Two contours.
        assert outline.end_pts == [3, 7]
        aligned_block = outline.coordinates[4:]
        assert aligned_block == [
            (200, 300),
            (220, 300),
            (220, 320),
            (200, 320),
        ]
    finally:
        source.close()


def test_truncated_simple_glyph_is_isolated(source_paths, workdir):
    damaged = os.path.join(str(workdir), "damaged.ttf")
    shutil.copy(source_paths["srcA"], damaged)
    truncate_glyph_record(damaged, "B", 6)

    source = _load_source(damaged)
    try:
        good = source.glyph_id_for_codepoint(0x41)
        bad = source.glyph_id_for_codepoint(0x42)
        assert source.evaluate_glyph(good).point_count == 5
        with pytest.raises(Exception) as info:
            source.evaluate_glyph(bad)
        assert info.value.reason == "truncated_outline"
        kinds = {record.kind for record in source.damage}
        assert "truncated_outline" in kinds
    finally:
        source.close()


def test_component_index_out_of_range(source_paths, workdir):
    damaged = os.path.join(str(workdir), "damaged.ttf")
    shutil.copy(source_paths["srcA"], damaged)
    # C's component B is rewritten to a non existent glyph id.
    corrupt_component_gid(damaged, "C", 1, 9999)

    source = _load_source(damaged)
    try:
        cid = source.glyph_id_for_codepoint(0x43)
        with pytest.raises(Exception) as info:
            source.evaluate_glyph(cid)
        assert info.value.reason == "component_index_out_of_range"
        assert info.value.component == 9999
        # Independent glyphs of the same font remain valid.
        assert (
            source.evaluate_glyph(
                source.glyph_id_for_codepoint(0x41)
            ).point_count
            == 5
        )
    finally:
        source.close()


def test_invalid_point_reference_is_flagged(source_paths, workdir):
    damaged = os.path.join(str(workdir), "damaged.ttf")
    shutil.copy(source_paths["srcB"], damaged)
    # H aligns component G (4 points) to a parent point index far beyond the
    # four points of the first component.
    corrupt_component_point_args(damaged, "H", 1, 500, 500)

    source = _load_source(damaged)
    try:
        hid = source.glyph_id_for_codepoint(0x48)
        with pytest.raises(Exception) as info:
            source.evaluate_glyph(hid)
        assert info.value.reason == "invalid_point_reference"
    finally:
        source.close()


def test_component_cycle_is_detected(source_paths, workdir):
    damaged = os.path.join(str(workdir), "damaged.ttf")
    shutil.copy(source_paths["srcA"], damaged)
    # E references part; rewrite that reference back onto E itself.
    add_component_cycle(damaged, "E", "part")

    source = _load_source(damaged)
    try:
        eid = source.glyph_id_for_codepoint(0x45)
        with pytest.raises(Exception) as info:
            source.evaluate_glyph(eid)
        assert info.value.reason == "component_cycle"
    finally:
        source.close()


def test_shared_damaged_component_only_affects_dependents(
    source_paths, workdir
):
    damaged = os.path.join(str(workdir), "damaged.ttf")
    shutil.copy(source_paths["srcA"], damaged)
    # Both E and F use the shared 'part'; truncate part itself.
    truncate_glyph_record(damaged, "part", 4)

    source = _load_source(damaged)
    try:
        for codepoint in (0x45, 0x46):
            with pytest.raises(Exception):
                source.evaluate_glyph(
                    source.glyph_id_for_codepoint(codepoint)
                )
        # Glyphs that do not reference part stay fully usable.
        for codepoint in (0x41, 0x42, 0x43, 0x44):
            assert source.evaluate_glyph(
                source.glyph_id_for_codepoint(codepoint)
            ) is not None or codepoint == 0x20
    finally:
        source.close()


def test_loca_range_outside_glyf_is_truncation(source_paths):
    source = _load_source(source_paths["srcA"])
    try:
        glyf = source._raw_glyf
        locations = list(source._locations)
        bogus_end = len(glyf) + 50
        with pytest.raises(GlyphParseError) as info:
            parse_glyph(
                1, glyf, locations[1], bogus_end, source.num_glyphs
            )
        assert info.value.kind == "truncated_outline"
    finally:
        source.close()


def test_coordinate_range_enforced(workdir):
    glyphs = {
        "X": (
            "simple",
            [(-8193, 0), (0, 10), (10, 10)],
            [2],
        )
    }
    path = os.path.join(str(workdir), "range.ttf")
    build_font(path, glyphs, {0x58: "X"}, {"X": (20, -8193)})
    source = _load_source(path)
    try:
        with pytest.raises(Exception) as info:
            source.evaluate_glyph(source.glyph_id_for_codepoint(0x58))
        assert info.value.reason == "coordinate_out_of_range"
    finally:
        source.close()


def test_coordinate_range_boundaries_are_legal(workdir):
    glyphs = {
        "Y": (
            "simple",
            [(-8192, -100), (8191, 100), (0, 0)],
            [2],
        )
    }
    path = os.path.join(str(workdir), "boundary.ttf")
    build_font(path, glyphs, {0x59: "Y"}, {"Y": (200, -8192)})
    source = _load_source(path)
    try:
        outline = source.evaluate_glyph(
            source.glyph_id_for_codepoint(0x59)
        )
        assert outline.point_count == 3
    finally:
        source.close()


def test_simple_glyph_point_limit_enforced(workdir):
    points = [(i % 100, i // 100) for i in range(4097)]
    glyphs = {"X": ("simple", points, [4096])}
    path = os.path.join(str(workdir), "toobig.ttf")
    build_font(path, glyphs, {0x58: "X"}, {"X": (100, 0)})
    source = _load_source(path)
    try:
        with pytest.raises(Exception) as info:
            source.evaluate_glyph(source.glyph_id_for_codepoint(0x58))
        assert info.value.reason == "too_many_points"
    finally:
        source.close()


def _leaf_and_composite(workdir, component_count):
    # 300 points spread over 100 small contours so every delta stays inside
    # the int16 coordinate encoding.
    points = []
    end_pts = []
    for row in range(100):
        base = row
        points.extend([(base, 0), (base, 2), (base, 4)])
        end_pts.append(len(points) - 1)
    glyphs = {
        "L": ("simple", points, end_pts),
        "M": (
            "composite",
            [
                {"glyph": "L", "x": index * 200, "y": 0}
                for index in range(component_count)
            ],
        ),
    }
    path = os.path.join(str(workdir), "composite-limit.ttf")
    build_font(
        path,
        glyphs,
        {0x4C: "L", 0x4D: "M"},
        {"L": (300, 0), "M": (300, 0)},
    )
    return path


def test_composite_expansion_point_limit_enforced(workdir):
    # 14 components * 300 points = 4200 > 4096.
    path = _leaf_and_composite(workdir, 14)
    source = _load_source(path)
    try:
        with pytest.raises(Exception) as info:
            source.evaluate_glyph(source.glyph_id_for_codepoint(0x4D))
        assert info.value.reason == "too_many_points"
        # The leaf on its own is unaffected by the over sized composite.
        assert (
            source.evaluate_glyph(
                source.glyph_id_for_codepoint(0x4C)
            ).point_count
            == 300
        )
    finally:
        source.close()


def test_composite_under_point_limit_is_accepted(workdir):
    # 13 components * 300 points = 3900 <= 4096 and within coordinate range.
    path = _leaf_and_composite(workdir, 13)
    source = _load_source(path)
    try:
        outline = source.evaluate_glyph(
            source.glyph_id_for_codepoint(0x4D)
        )
        assert outline.point_count == 3900
    finally:
        source.close()


def test_scaled_component_is_unsupported_but_siblings_stay_valid(workdir):
    glyphs = {
        "A": ("simple", [(0, 0), (0, 10), (10, 10), (10, 0)], [3]),
        "S": (
            "composite",
            [
                {
                    "glyph": "A",
                    "x": 0,
                    "y": 0,
                    "transform": [[1.5, 0], [0, 1.5]],
                }
            ],
        ),
    }
    path = os.path.join(str(workdir), "scaled.ttf")
    build_font(path, glyphs, {0x41: "A", 0x53: "S"}, {"A": (20, 0), "S": (40, 0)})
    source = _load_source(path)
    try:
        with pytest.raises(Exception) as info:
            source.evaluate_glyph(source.glyph_id_for_codepoint(0x53))
        assert info.value.reason == "component_scaling"
        # Independent glyphs of the same font remain selectable.
        assert (
            source.evaluate_glyph(
                source.glyph_id_for_codepoint(0x41)
            ).point_count
            == 4
        )
    finally:
        source.close()


def test_multilevel_point_alignment_composite(workdir):
    # A point aligned composite M nested inside a translation composite T.
    glyphs = {
        "K": ("simple", [(0, 0), (10, 0), (10, 10)], [2]),
        "M": (
            "composite",
            [
                {"glyph": "K", "x": 0, "y": 0},
                # Align the second K's point 0 onto parent point 1.
                {"glyph": "K", "firstPt": 1, "secondPt": 0},
            ],
        ),
        "T": ("composite", [{"glyph": "M", "x": 100, "y": 5}]),
    }
    path = os.path.join(str(workdir), "multilevel-point.ttf")
    build_font(
        path,
        glyphs,
        {0x4B: "K", 0x4D: "M", 0x54: "T"},
        {"K": (20, 0), "M": (30, 0), "T": (60, 0)},
    )
    source = _load_source(path)
    try:
        mid = source.evaluate_glyph(
            source.glyph_id_for_codepoint(0x4D)
        )
        # Second K is shifted by parent point 1 (10,0) minus child point 0.
        assert mid.coordinates == [
            (0, 0), (10, 0), (10, 10),
            (10, 0), (20, 0), (20, 10),
        ]
        assert mid.end_pts == [2, 5]

        top = source.evaluate_glyph(
            source.glyph_id_for_codepoint(0x54)
        )
        assert top.coordinates == [
            (x + 100, y + 5) for (x, y) in mid.coordinates
        ]
    finally:
        source.close()


def test_glyph_numbering_is_local_to_each_source(workdir):
    # Two fonts where the same glyph id means different outlines.  Selecting
    # glyphs from both must not cross wire their component interpretations.
    first = {
        "P": ("simple", [(1, 1), (2, 2)], [1]),
        "Q": ("composite", [{"glyph": "P", "x": 3, "y": 4}]),
    }
    second = {
        "P": ("simple", [(7, 7), (8, 8), (9, 9)], [2]),
    }
    path_a = os.path.join(str(workdir), "num-a.ttf")
    path_b = os.path.join(str(workdir), "num-b.ttf")
    build_font(path_a, first, {0x50: "P", 0x51: "Q"}, {"P": (10, 1), "Q": (20, 1)})
    build_font(path_b, second, {0x50: "P"}, {"P": (30, 7)})

    source_a = _load_source(path_a)
    source_b = _load_source(path_b)
    try:
        # Gid 1 in font A is P with two points at (1,1),(2,2); the same gid 1
        # in font B is P with three different points.
        outline_a = source_a.evaluate_glyph(1)
        outline_b = source_b.evaluate_glyph(1)
        assert outline_a.point_count == 2
        assert outline_b.point_count == 3
        # Q (gid 2) in font A expands font A's own P, never font B's.
        outline_q = source_a.evaluate_glyph(2)
        assert outline_q.coordinates == [(4, 5), (5, 6)]
    finally:
        source_a.close()
        source_b.close()
