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

"""Tests for manifest parsing and codepoint notation."""

import pytest

from fontTools.platefont.errors import ManifestError
from fontTools.platefont.manifest import (
    MAX_CODEPOINTS,
    format_codepoint,
    parse_codepoint,
    parse_manifest,
)


def test_parse_codepoint_hex_string():
    assert parse_codepoint("U+0041") == 0x41
    assert parse_codepoint("u+1f600") == 0x1F600


def test_parse_codepoint_integer():
    assert parse_codepoint(65) == 0x41
    assert parse_codepoint(0x1F600) == 0x1F600


def test_parse_codepoint_rejects_surrogates():
    with pytest.raises(ManifestError):
        parse_codepoint("U+D800")


def test_parse_codepoint_rejects_garbage():
    for bad in ("", "0041", "U+ZZ", 0x110000, -1, True):
        with pytest.raises(ManifestError):
            parse_codepoint(bad)


def test_format_codepoint_pads():
    assert format_codepoint(0x41) == "U+0041"
    assert format_codepoint(0x1F600) == "U+1F600"


def test_parse_manifest_basic():
    data = {
        "sources": {"a": "/tmp/a.ttf"},
        "codepoints": [
            {"codepoint": "U+0041", "sources": ["a", "b"]},
            {"codepoint": 66, "sources": ["b"]},
        ],
    }
    sources, requests = parse_manifest(data, known_source_ids={"b"})
    assert sources == {"a": "/tmp/a.ttf"}
    assert requests == [(0x41, ["a", "b"]), (0x42, ["b"])]


def test_parse_manifest_deduplicates_source_order():
    data = {
        "codepoints": [
            {"codepoint": "U+0041", "sources": ["a", "a", "b"]}
        ]
    }
    _sources, requests = parse_manifest(data, known_source_ids={"a", "b"})
    assert requests == [(0x41, ["a", "b"])]


def test_parse_manifest_rejects_duplicate_codepoint():
    data = {
        "codepoints": [
            {"codepoint": "U+0041", "sources": ["a"]},
            {"codepoint": "U+0041", "sources": ["a"]},
        ]
    }
    with pytest.raises(ManifestError):
        parse_manifest(data, known_source_ids={"a"})


def test_parse_manifest_rejects_unknown_source():
    data = {"codepoints": [{"codepoint": "U+0041", "sources": ["x"]}]}
    with pytest.raises(ManifestError):
        parse_manifest(data, known_source_ids={"a"})


def test_parse_manifest_rejects_empty_source_list():
    data = {"codepoints": [{"codepoint": "U+0041", "sources": []}]}
    with pytest.raises(ManifestError):
        parse_manifest(data, known_source_ids={"a"})


def test_parse_manifest_enforces_size_limit():
    data = {
        "codepoints": [
            {"codepoint": "U+%04X" % i, "sources": ["a"]}
            for i in range(MAX_CODEPOINTS + 1)
        ]
    }
    with pytest.raises(ManifestError):
        parse_manifest(data, known_source_ids={"a"})


def test_parse_manifest_accepts_exactly_the_limit():
    data = {
        "codepoints": [
            {"codepoint": "U+%04X" % (i + 1), "sources": ["a"]}
            for i in range(MAX_CODEPOINTS)
        ]
    }
    _sources, requests = parse_manifest(data, known_source_ids={"a"})
    assert len(requests) == MAX_CODEPOINTS
