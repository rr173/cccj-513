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

"""Shared fixtures for the plate font tests."""

import json
import os
import shutil

import pytest

from fontmaker import build_font

# Composite flag bits mirrored from the glyf specification.
ARGS_ARE_XY_VALUES = 0x0002
ARG_WORDS = 0x0001


def _source_a_glyphs():
    return {
        "A": (
            "simple",
            [(10, 0), (10, 100), (50, 200), (90, 100), (90, 0)],
            [4],
        ),
        "B": ("simple", [(0, 0), (0, 70), (40, 70), (40, 0)], [3]),
        # Translation composite, including a multi level reference:
        # C -> A, B.
        "C": (
            "composite",
            [
                {"glyph": "A", "x": 0, "y": 0},
                {"glyph": "B", "x": 100, "y": 10},
            ],
        ),
        # Multi level composite: D -> C -> A, B.
        "D": (
            "composite",
            [{"glyph": "C", "x": 0, "y": 0}],
        ),
        # Shared simple component used by two separate composite glyphs.
        "part": ("simple", [(1, 1), (3, 1), (3, 3), (1, 3)], [3]),
        "E": (
            "composite",
            [{"glyph": "part", "x": 20, "y": 20}],
        ),
        "F": (
            "composite",
            [{"glyph": "part", "x": 40, "y": 40}],
        ),
        "space": ("empty",),
    }


def _source_a_metrics():
    return {
        "A": (120, 5),
        "B": (60, 0),
        "C": (200, 5),
        "D": (200, 5),
        "part": (10, 1),
        "E": (80, 2),
        "F": (90, 2),
        "space": (300, 0),
    }


def _source_a_cmap():
    return {
        0x41: "A",
        0x42: "B",
        0x43: "C",
        0x44: "D",
        0x45: "E",
        0x46: "F",
        0x20: "space",
    }


def _source_b_glyphs():
    return {
        # Deliberately different outline and width for the same code point.
        "A": ("simple", [(0, 0), (0, 300), (200, 300), (200, 0)], [3]),
        "G": ("simple", [(5, 5), (25, 5), (25, 25), (5, 25)], [3]),
        # Point aligned second component (first component supplies points).
        "H": (
            "composite",
            [
                {"glyph": "A", "x": 0, "y": 0},
                {"glyph": "G", "firstPt": 2, "secondPt": 0},
            ],
        ),
    }


def _source_b_metrics():
    return {"A": (260, 0), "G": (40, 5), "H": (320, 0)}


def _source_b_cmap():
    return {0x41: "A", 0x47: "G", 0x48: "H"}


@pytest.fixture
def workdir(tmp_path):
    fonts = tmp_path / "fonts"
    fonts.mkdir()
    return tmp_path


@pytest.fixture
def source_paths(workdir):
    a = workdir / "fonts" / "a.ttf"
    b = workdir / "fonts" / "b.ttf"
    build_font(
        str(a), _source_a_glyphs(), _source_a_cmap(), _source_a_metrics()
    )
    build_font(
        str(b), _source_b_glyphs(), _source_b_cmap(), _source_b_metrics()
    )
    return {"srcA": str(a), "srcB": str(b)}


@pytest.fixture
def make_manifest(workdir):
    def _make(entries, sources=None, name="manifest.json"):
        data = {"codepoints": entries}
        if sources is not None:
            data["sources"] = sources
        path = workdir / name
        path.write_text(json.dumps(data), encoding="utf-8")
        return str(path)

    return _make


@pytest.fixture
def output_path(workdir):
    return str(workdir / "plate.ttf")


@pytest.fixture
def report_path(workdir):
    return str(workdir / "report.json")
