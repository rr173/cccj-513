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

"""Parsing and validation of the plate font usage manifest.

The manifest is a JSON document.  Its top level object contains a
``sources`` mapping (source id -> font file path, optional when sources are
supplied programmatically) and a ``codepoints`` list, one entry per needed
Unicode code point::

    {
      "sources": {"foundry-a": "fonts/a.ttf", "foundry-b": "fonts/b.ttf"},
      "codepoints": [
        {"codepoint": "U+0041", "sources": ["foundry-a", "foundry-b"]},
        {"codepoint": 66, "sources": ["foundry-b"]},
        {"codepoint": "U+1F600", "sources": ["foundry-a"]}
      ]
    }

Each source list is an ordered preference: the first source that can fully
deliver the glyph wins.
"""

import json

from .errors import ManifestError

MAX_CODEPOINTS = 2000
MAX_UNICODE = 0x10FFFF
SURROGATE_HIGH = 0xD800
SURROGATE_LOW = 0xDFFF


def parse_codepoint(value):
    """Parse an int or ``"U+...."`` string into a Unicode code point."""
    if isinstance(value, bool):
        raise ManifestError(
            "codepoint must be an integer or U+ string, not bool"
        )
    if isinstance(value, int):
        codepoint = value
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            raise ManifestError("empty codepoint string")
        if text[:2].upper() != "U+":
            raise ManifestError(
                "codepoint %r must use the U+XXXX notation" % value
            )
        try:
            codepoint = int(text[2:], 16)
        except ValueError:
            raise ManifestError("codepoint %r is not valid hexadecimal" % value)
    else:
        raise ManifestError(
            "codepoint must be an integer or U+ string, got %r" % type(value)
        )
    if not 0 <= codepoint <= MAX_UNICODE:
        raise ManifestError(
            "codepoint U+%04X is outside Unicode range" % codepoint
        )
    if SURROGATE_HIGH <= codepoint <= SURROGATE_LOW:
        raise ManifestError(
            "U+%04X is a surrogate code point and cannot be mapped" % codepoint
        )
    return codepoint


def format_codepoint(codepoint):
    """Canonical ``U+XXXX`` representation used throughout the report."""
    return "U+%04X" % codepoint


def load_manifest(path_or_file):
    """Load a manifest from a path or an open text/binary file object."""
    if hasattr(path_or_file, "read"):
        raw = path_or_file.read()
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
    else:
        with open(path_or_file, "r", encoding="utf-8") as handle:
            raw = handle.read()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ManifestError("manifest is not valid JSON: %s" % exc)
    if not isinstance(data, dict):
        raise ManifestError("manifest root must be a JSON object")
    return data


def parse_manifest(
    data, known_source_ids=None, *, max_codepoints=MAX_CODEPOINTS
):
    """Validate a decoded manifest and return ``(sources, requests)``.

    ``sources`` maps source id -> path (may be empty when paths are supplied
    by the caller).  ``requests`` is a list of ``(codepoint, [source ids])``
    tuples in manifest order, with duplicates rejected.
    """
    sources = data.get("sources", {})
    if sources is None:
        sources = {}
    if not isinstance(sources, dict):
        raise ManifestError("'sources' must be an object of id -> path")
    normalised_sources = {}
    for source_id, source_path in sources.items():
        if not isinstance(source_id, str) or not source_id:
            raise ManifestError("source ids must be non-empty strings")
        if not isinstance(source_path, str) or not source_path:
            raise ManifestError(
                "source %r must map to a non-empty file path" % source_id
            )
        normalised_sources[source_id] = source_path

    entries = data.get("codepoints")
    if not isinstance(entries, list) or not entries:
        raise ManifestError("'codepoints' must be a non-empty list")
    if len(entries) > max_codepoints:
        raise ManifestError(
            "manifest lists %d codepoints, limit is %d"
            % (len(entries), max_codepoints)
        )

    allowed_ids = set(normalised_sources)
    if known_source_ids is not None:
        allowed_ids |= set(known_source_ids)

    requests = []
    seen = set()
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise ManifestError(
                "codepoints[%d] must be an object" % index
            )
        if "codepoint" not in entry:
            raise ManifestError("codepoints[%d] is missing 'codepoint'" % index)
        codepoint = parse_codepoint(entry["codepoint"])
        if codepoint in seen:
            raise ManifestError(
                "codepoint %s is listed more than once"
                % format_codepoint(codepoint)
            )
        seen.add(codepoint)

        source_list = entry.get("sources")
        if not isinstance(source_list, list) or not source_list:
            raise ManifestError(
                "codepoint %s needs a non-empty ordered 'sources' list"
                % format_codepoint(codepoint)
            )
        ordered = []
        for source_id in source_list:
            if not isinstance(source_id, str) or not source_id:
                raise ManifestError(
                    "source ids for %s must be non-empty strings"
                    % format_codepoint(codepoint)
                )
            if allowed_ids and source_id not in allowed_ids:
                raise ManifestError(
                    "codepoint %s references unknown source %r"
                    % (format_codepoint(codepoint), source_id)
                )
            if source_id not in ordered:
                ordered.append(source_id)
        requests.append((codepoint, ordered))

    return normalised_sources, requests
