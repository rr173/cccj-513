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

"""Plate font assembly (``fontTools.platefont``).

This package builds a standalone "plate" TrueType font from several
identified source fonts and a usage manifest.  For every requested Unicode
code point the manifest lists allowed sources in priority order; the first
source that can fully deliver the glyph, including every component it
references inside that same source, wins.  The resulting font contains only
the selected code points, with each glyph's outline and horizontal metrics
taken verbatim from its chosen source.  Composite glyphs are fully
flattened, so component interpretation always stays local to the
originating source even when the component's own stand alone character is
sourced elsewhere.

Typical use::

    from fontTools.platefont import build_plate_font

    report = build_plate_font("manifest.json", "plate.ttf")

The command line entry point is ``python -m fontTools.platefont`` (also
available as the ``fonttools platefont`` subcommand).
"""

from .builder import build_plate_font
from .errors import ManifestError, PlateFontError
from .manifest import load_manifest, parse_manifest
from .source import FontUnusable, GlyphUnavailable, SourceFont

# Public re-exports of the machine readable failure codes.
from .glyfparse import (
    MAX_EXPANDED_POINTS,
    GlyphParseError,
)

__all__ = [
    "build_plate_font",
    "load_manifest",
    "parse_manifest",
    "PlateFontError",
    "ManifestError",
    "FontUnusable",
    "GlyphUnavailable",
    "GlyphParseError",
    "SourceFont",
    "MAX_EXPANDED_POINTS",
]
