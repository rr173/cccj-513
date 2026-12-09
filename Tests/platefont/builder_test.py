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

"""Integration tests for plate font assembly and source selection."""

import json
import os
import shutil

import pytest

from fontTools.ttLib import TTFont
from fontTools.pens.recordingPen import RecordingPen

from fontTools.platefont import build_plate_font
from fontTools.platefont.errors import ManifestError
from fontTools.platefont.source import SourceFont

from fontmaker import build_font
from corrupter import truncate_glyph_record


def _entry(codepoint, sources):
    return {"codepoint": codepoint, "sources": sources}


def _drawn_points(glyph_set, glyph_name):
    pen = RecordingPen()
    glyph_set[glyph_name].draw(pen)
    return [
        point
        for command, args in pen.value
        if command != "closePath"
        for point in args
    ]


def _report_for(report, codepoint_text):
    for entry in report["codepoints"]:
        if entry["codepoint"] == codepoint_text:
            return entry
    raise KeyError(codepoint_text)


def test_first_working_source_is_chosen_per_codepoint(
    source_paths, make_manifest, output_path
):
    manifest = make_manifest(
        [
            _entry("U+0041", ["srcA", "srcB"]),
            _entry("U+0047", ["srcA", "srcB"]),
        ]
    )
    report = build_plate_font(
        manifest, output_path, source_paths=source_paths
    )
    # A is present in both: srcA wins by priority.
    assert _report_for(report, "U+0041")["selected_source"] == "srcA"
    # G is absent from srcA, so srcB is used.
    assert _report_for(report, "U+0047")["selected_source"] == "srcB"

    font = TTFont(output_path)
    try:
        cmap = font.getBestCmap()
        assert set(cmap) == {0x41, 0x47}
        glyph_set = font.getGlyphSet()
        # Outline coordinates and (advance, lsb) metrics both come from the
        # selected source glyph.  A's source rendering (reader normalises by
        # lsb - xMin = 5 - 10) starts at x = 10 - 5 = 5.
        points_a = _drawn_points(glyph_set, cmap[0x41])
        assert points_a[0] == (5, 0)
        assert points_a[-1] == (85, 0)
        # G satisfies xMin == lsb == 5, so reader normalisation is zero.
        points_g = _drawn_points(glyph_set, cmap[0x47])
        assert points_g[0] == (5, 5)
        assert points_g[1] == (25, 5)
    finally:
        font.close()


def test_output_cmap_contains_only_selected_codepoints(
    source_paths, make_manifest, output_path
):
    manifest = make_manifest([_entry("U+0042", ["srcA"])])
    build_plate_font(manifest, output_path, source_paths=source_paths)
    font = TTFont(output_path)
    try:
        assert set(font.getBestCmap()) == {0x42}
        # .notdef plus the single selected glyph.
        assert font["maxp"].numGlyphs == 2
    finally:
        font.close()


def test_metrics_come_from_selected_glyph(
    source_paths, make_manifest, output_path
):
    manifest = make_manifest([_entry("U+0041", ["srcB", "srcA"])])
    report = build_plate_font(
        manifest, output_path, source_paths=source_paths
    )
    entry = _report_for(report, "U+0041")
    assert entry["selected_source"] == "srcB"
    assert entry["advance_width"] == 260
    assert entry["left_side_bearing"] == 0

    font = TTFont(output_path)
    try:
        name = font.getBestCmap()[0x41]
        assert font["hmtx"].metrics[name] == (260, 0)
    finally:
        font.close()


def test_damaged_glyph_falls_back_to_next_source(
    source_paths, make_manifest, output_path, workdir
):
    damaged_a = os.path.join(str(workdir), "fonts", "a-broken.ttf")
    shutil.copy(source_paths["srcA"], damaged_a)
    truncate_glyph_record(damaged_a, "A", 8)
    paths = dict(source_paths)
    paths["srcA"] = damaged_a

    manifest = make_manifest([_entry("U+0041", ["srcA", "srcB"])])
    report = build_plate_font(manifest, output_path, source_paths=paths)

    entry = _report_for(report, "U+0041")
    assert entry["selected_source"] == "srcB"
    assert entry["attempts"][0]["status"] == "glyph_unavailable"
    assert entry["attempts"][0]["reason"] == "truncated_outline"
    assert report["summary"]["codepoints_fulfilled"] == 1
    assert report["damage"]["srcA"]


def test_unfulfilled_codepoint_is_reported_and_absent_from_cmap(
    source_paths, make_manifest, output_path
):
    # 0x1234 exists in neither source.
    manifest = make_manifest(
        [
            _entry("U+1234", ["srcA", "srcB"]),
            _entry("U+0041", ["srcA"]),
        ]
    )
    report = build_plate_font(
        manifest, output_path, source_paths=source_paths
    )
    failed = _report_for(report, "U+1234")
    assert failed["status"] == "unfulfilled"
    assert failed["selected_source"] is None
    assert report["summary"]["codepoints_unfulfilled"] == 1

    font = TTFont(output_path)
    try:
        assert 0x1234 not in font.getBestCmap()
        assert 0x41 in font.getBestCmap()
    finally:
        font.close()


def test_cross_character_isolation_with_shared_component(
    source_paths, make_manifest, output_path, workdir
):
    damaged = os.path.join(str(workdir), "fonts", "a-shared.ttf")
    shutil.copy(source_paths["srcA"], damaged)
    truncate_glyph_record(damaged, "part", 4)
    paths = dict(source_paths)
    paths["srcA"] = damaged

    manifest = make_manifest(
        [
            # E and F both depend on the broken shared part.
            _entry("U+0045", ["srcA", "srcB"]),
            _entry("U+0046", ["srcA", "srcB"]),
            # A does not reference part and must still be selected from A.
            _entry("U+0041", ["srcA"]),
        ]
    )
    report = build_plate_font(manifest, output_path, source_paths=paths)

    # srcB lacks E/F, so both become unfulfilled rather than poisoning A.
    assert _report_for(report, "U+0045")["status"] == "unfulfilled"
    assert _report_for(report, "U+0046")["status"] == "unfulfilled"
    assert _report_for(report, "U+0041")["selected_source"] == "srcA"

    font = TTFont(output_path)
    try:
        cmap = font.getBestCmap()
        assert 0x45 not in cmap and 0x46 not in cmap
        assert 0x41 in cmap
    finally:
        font.close()


def test_component_interpretation_stays_local_to_source(
    source_paths, make_manifest, output_path
):
    # Both sources map U+0041 but only srcA has the composite C (U+0043).
    # Selecting A from srcB while C comes from srcA must not mix glyph ids.
    manifest = make_manifest(
        [
            _entry("U+0041", ["srcB", "srcA"]),
            _entry("U+0043", ["srcA"]),
        ]
    )
    report = build_plate_font(
        manifest, output_path, source_paths=source_paths
    )
    assert _report_for(report, "U+0041")["selected_source"] == "srcB"
    assert _report_for(report, "U+0043")["selected_source"] == "srcA"

    font = TTFont(output_path)
    try:
        glyph_set = font.getGlyphSet()
        cmap = font.getBestCmap()
        # C was flattened using srcA's own component definitions.
        points_c = _drawn_points(glyph_set, cmap[0x43])
        assert (95, 10) in points_c  # srcA B shifted by (100, 10), lsb 0
    finally:
        font.close()


def test_shared_component_damage_forces_independent_reselection(
    source_paths, make_manifest, output_path, workdir
):
    # E and F share the component "part" in srcA.  A second good source
    # carries its own E and F, so after part is damaged each character must
    # independently fall through to that source, while unaffected glyphs keep
    # their original priority selection.
    good = workdir / "fonts" / "good.ttf"
    build_font(
        str(good),
        {
            "E": ("simple", [(1, 1), (2, 2)], [1]),
            "F": ("simple", [(3, 3), (4, 4)], [1]),
        },
        {0x45: "E", 0x46: "F"},
        {"E": (50, 1), "F": (60, 3)},
    )

    damaged = workdir / "fonts" / "a-shared.ttf"
    shutil.copy(source_paths["srcA"], damaged)
    truncate_glyph_record(damaged, "part", 4)
    paths = dict(source_paths)
    paths["srcA"] = damaged
    paths["good"] = str(good)

    manifest = make_manifest(
        [
            _entry("U+0045", ["srcA", "good"]),
            _entry("U+0046", ["srcA", "good"]),
            # A does not depend on part and keeps the higher priority srcA.
            _entry("U+0041", ["srcA", "good"]),
        ]
    )
    report = build_plate_font(manifest, output_path, source_paths=paths)

    assert _report_for(report, "U+0045")["selected_source"] == "good"
    assert _report_for(report, "U+0046")["selected_source"] == "good"
    assert _report_for(report, "U+0041")["selected_source"] == "srcA"

    # Both dependent characters recorded their own failed attempt at srcA.
    for codepoint in ("U+0045", "U+0046"):
        entry = _report_for(report, codepoint)
        assert entry["attempts"][0]["source"] == "srcA"
        assert entry["attempts"][0]["status"] == "glyph_unavailable"

    font = TTFont(output_path)
    try:
        cmap = font.getBestCmap()
        assert {0x41, 0x45, 0x46} <= set(cmap)
    finally:
        font.close()


def test_unusable_source_due_to_bad_magic(
    make_manifest, output_path, workdir, source_paths
):
    bad = workdir / "fonts" / "garbage.ttf"
    bad.write_bytes(b"NOT-A-FONT" * 8)
    manifest = make_manifest([_entry("U+0041", ["bad", "srcA"])])
    report = build_plate_font(
        manifest,
        output_path,
        source_paths={
            "bad": str(bad),
            "srcA": source_paths["srcA"],
        },
    )
    source_report = {s["id"]: s for s in report["sources"]}
    assert source_report["bad"]["status"] == "unusable"
    assert source_report["bad"]["reason"] == "bad_font_structure"
    assert _report_for(report, "U+0041")["selected_source"] == "srcA"


def test_unusable_source_due_to_truncated_directory(
    make_manifest, output_path, workdir, source_paths
):
    good = source_paths["srcA"]
    truncated = workdir / "fonts" / "truncated-dir.ttf"
    truncated.write_bytes(open(good, "rb").read()[:18])
    manifest = make_manifest([_entry("U+0041", ["cut", "srcA"])])
    report = build_plate_font(
        manifest,
        output_path,
        source_paths={"cut": str(truncated), "srcA": good},
    )
    source_report = {s["id"]: s for s in report["sources"]}
    assert source_report["cut"]["status"] == "unusable"
    assert _report_for(report, "U+0041")["selected_source"] == "srcA"


def test_process_recovers_after_reading_bad_font(
    make_manifest, output_path, workdir, source_paths
):
    # A failing build attempt must leave no global state behind.
    bad = workdir / "fonts" / "garbage2.ttf"
    bad.write_bytes(b"XXXX" + b"\x00" * 40)
    first_manifest = make_manifest(
        [_entry("U+0041", ["bad"])], name="first.json"
    )
    first = build_plate_font(
        first_manifest,
        os.path.join(str(workdir), "first.ttf"),
        source_paths={"bad": str(bad)},
    )
    assert first["sources"][0]["status"] == "unusable"

    second_manifest = make_manifest(
        [_entry("U+0041", ["srcA"])], name="second.json"
    )
    second = build_plate_font(
        second_manifest, output_path, source_paths=source_paths
    )
    assert _report_for(second, "U+0041")["selected_source"] == "srcA"
    assert TTFont(output_path) is not None


def test_units_per_em_mismatch_makes_source_unusable(
    make_manifest, output_path, workdir, source_paths
):
    other = workdir / "fonts" / "other-upem.ttf"
    build_font(
        str(other),
        {"A": ("simple", [(0, 0), (1, 1)], [1])},
        {0x41: "A"},
        {"A": (10, 0)},
        units_per_em=2048,
    )
    manifest = make_manifest([_entry("U+0041", ["srcA", "other"])])
    report = build_plate_font(
        manifest,
        output_path,
        source_paths={"other": str(other), "srcA": source_paths["srcA"]},
    )
    source_report = {s["id"]: s for s in report["sources"]}
    # srcA (upem 1000) is loaded first and defines the reference value; the
    # 2048 upem font is then rejected for the mismatch.
    assert source_report["srcA"]["status"] == "usable"
    assert source_report["other"]["status"] == "unusable"
    assert source_report["other"]["reason"] == "units_per_em_mismatch"
    assert _report_for(report, "U+0041")["selected_source"] == "srcA"


def test_standalone_output_does_not_need_source_files(
    source_paths, make_manifest, output_path, workdir
):
    manifest = make_manifest(
        [_entry("U+0041", ["srcA"]), _entry("U+0043", ["srcA"])]
    )
    build_plate_font(manifest, output_path, source_paths=source_paths)
    # Remove every source file, then reopen the delivered font.
    for path in source_paths.values():
        os.remove(path)
    font = TTFont(output_path)
    try:
        assert set(font.getBestCmap()) == {0x41, 0x43}
        glyph_set = font.getGlyphSet()
        for name in font.getBestCmap().values():
            assert _drawn_points(glyph_set, name)
    finally:
        font.close()


def test_manifest_embedded_source_paths(
    source_paths, make_manifest, output_path
):
    manifest = make_manifest(
        [_entry("U+0041", ["srcA"])],
        sources={"srcA": source_paths["srcA"]},
    )
    report = build_plate_font(manifest, output_path)
    assert _report_for(report, "U+0041")["selected_source"] == "srcA"


def test_duplicate_codepoint_is_a_hard_manifest_error(
    source_paths, make_manifest, output_path
):
    manifest = make_manifest(
        [_entry("U+0041", ["srcA"]), _entry(65, ["srcA"])]
    )
    with pytest.raises(ManifestError):
        build_plate_font(manifest, output_path, source_paths=source_paths)


def test_unknown_source_is_a_hard_manifest_error(
    source_paths, make_manifest, output_path
):
    manifest = make_manifest([_entry("U+0041", ["ghost"])])
    with pytest.raises(ManifestError):
        build_plate_font(manifest, output_path, source_paths=source_paths)


def test_all_sources_unusable_still_emits_valid_empty_font(
    make_manifest, output_path, workdir
):
    bad = workdir / "fonts" / "all-bad.ttf"
    bad.write_bytes(b"XXXX" + b"\x00" * 30)
    manifest = make_manifest([_entry("U+0041", ["bad"])])
    report = build_plate_font(
        manifest, output_path, source_paths={"bad": str(bad)}
    )
    assert report["summary"]["codepoints_fulfilled"] == 0
    assert report["summary"]["sources_usable"] == 0
    font = TTFont(output_path)
    try:
        # A legal font with only .notdef and an empty cmap.
        assert font["maxp"].numGlyphs == 1
        assert font.getBestCmap() == {}
        assert "glyf" in font
    finally:
        font.close()


def test_corrupt_cmap_makes_source_unusable(
    source_paths, make_manifest, output_path, workdir
):
    from fontTools.ttLib import newTable

    damaged = workdir / "fonts" / "bad-cmap.ttf"
    shutil.copy(source_paths["srcA"], damaged)
    font = TTFont(str(damaged))
    table = newTable("cmap")
    table.data = b"\x00\x00\xff\xff"  # truncated after the header
    table.compile = lambda ttFont, _data=table.data: _data
    font.tables["cmap"] = table
    font.save(str(damaged))
    font.close()

    manifest = make_manifest([_entry("U+0041", ["bad", "srcA"])])
    report = build_plate_font(
        manifest,
        output_path,
        source_paths={"bad": str(damaged), "srcA": source_paths["srcA"]},
    )
    source_report = {s["id"]: s for s in report["sources"]}
    assert source_report["bad"]["reason"] == "bad_cmap"
    assert _report_for(report, "U+0041")["selected_source"] == "srcA"


def test_corrupt_loca_makes_source_unusable(
    source_paths, make_manifest, output_path, workdir
):
    from fontTools.ttLib import TTFont as _TTFont, newTable

    damaged = workdir / "fonts" / "bad-loca.ttf"
    original = _TTFont(source_paths["srcA"])
    short_loca = original.getTableData("loca")[:2]
    original.close()

    font = _TTFont(source_paths["srcA"])
    table = newTable("loca")
    table.data = short_loca
    table.compile = lambda ttFont, _data=short_loca: _data
    font.tables["loca"] = table
    font.save(str(damaged))
    font.close()

    manifest = make_manifest([_entry("U+0041", ["bad", "srcA"])])
    report = build_plate_font(
        manifest,
        output_path,
        source_paths={"bad": str(damaged), "srcA": source_paths["srcA"]},
    )
    source_report = {s["id"]: s for s in report["sources"]}
    assert source_report["bad"]["reason"] == "bad_glyph_locations"
    assert _report_for(report, "U+0041")["selected_source"] == "srcA"


def test_supplementary_plane_codepoint(
    source_paths, make_manifest, output_path, workdir
):
    # Add a font mapping an astral code point; output needs a format 12 cmap.
    extra = workdir / "fonts" / "astral.ttf"
    build_font(
        str(extra),
        {"X": ("simple", [(0, 0), (0, 10), (10, 10), (10, 0)], [3])},
        {0x1F600: "X"},
        {"X": (30, 0)},
    )
    manifest = make_manifest([_entry("U+1F600", ["astral"])])
    report = build_plate_font(
        manifest,
        output_path,
        source_paths={"astral": str(extra)},
    )
    assert _report_for(report, "U+1F600")["selected_source"] == "astral"
    font = TTFont(output_path)
    try:
        assert 0x1F600 in font.getBestCmap()
        formats = {table.format for table in font["cmap"].tables}
        assert 12 in formats
    finally:
        font.close()


def _stored_coordinates(font, glyph_name):
    glyph = font["glyf"][glyph_name]
    glyph.expand(font["glyf"])
    return list(glyph.coordinates), list(glyph.endPtsOfContours)


def test_rendered_geometry_matches_selected_source(
    source_paths, make_manifest, output_path
):
    # The output glyph's stored geometry must equal the selected source
    # glyph after our parser expands its components in the source's own
    # coordinate space, and its metrics must be the source glyph's records.
    from fontTools.platefont.source import SourceFont

    entries = [
        _entry("U+0041", ["srcA"]),
        _entry("U+0043", ["srcA"]),  # translation composite
        _entry("U+0044", ["srcA"]),  # multi level composite
        _entry("U+0020", ["srcA"]),  # legal empty glyph
    ]
    manifest = make_manifest(entries)
    report = build_plate_font(
        manifest, output_path, source_paths=source_paths
    )

    output = TTFont(output_path)
    try:
        out_cmap = output.getBestCmap()
        for entry in report["codepoints"]:
            codepoint = int(entry["codepoint"][2:], 16)
            source_id = entry["selected_source"]
            source = SourceFont(source_id, source_paths[source_id])
            source.load()
            try:
                gid = source.glyph_id_for_codepoint(codepoint)
                expected = source.evaluate_glyph(gid)
                width, lsb = source.metrics_for_gid(gid)
            finally:
                source.close()

            name = out_cmap[codepoint]
            if expected is None:
                # Legal empty glyph: zero length record and no contours.
                assert output["glyf"][name].numberOfContours == 0
            else:
                coords, end_pts = _stored_coordinates(output, name)
                assert coords == expected.coordinates, entry["codepoint"]
                assert end_pts == expected.end_pts, entry["codepoint"]
            assert output["hmtx"].metrics[name] == (width, lsb)
    finally:
        output.close()


def test_point_aligned_composite_geometry_and_metrics(
    source_paths, make_manifest, output_path
):
    # fontTools cannot draw point argument composites, so validate the
    # flattened coordinates the builder emits directly.
    from fontTools.platefont.source import SourceFont

    manifest = make_manifest([_entry("U+0048", ["srcB"])])
    build_plate_font(manifest, output_path, source_paths=source_paths)

    source = SourceFont("srcB", source_paths["srcB"])
    source.load()
    try:
        expected = source.evaluate_glyph(
            source.glyph_id_for_codepoint(0x48)
        )
    finally:
        source.close()

    output = TTFont(output_path)
    try:
        name = output.getBestCmap()[0x48]
        glyph = output["glyf"][name]
        glyph.expand(output["glyf"])
        assert list(glyph.coordinates) == expected.coordinates
        assert glyph.endPtsOfContours == expected.end_pts
        # Metrics come from the selected H record, not the components.
        assert output["hmtx"].metrics[name] == (320, 0)
    finally:
        output.close()


def test_report_is_json_serialisable(
    source_paths, make_manifest, output_path
):
    manifest = make_manifest([_entry("U+0041", ["srcA", "srcB"])])
    report = build_plate_font(
        manifest, output_path, source_paths=source_paths
    )
    rendered = json.dumps(report)
    assert "U+0041" in rendered
