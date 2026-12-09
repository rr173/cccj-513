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

"""Byte level mutation helpers used by the corruption isolation tests."""

import struct

from fontTools.ttLib import TTFont


def raw_tables(path):
    """Return (font, {tag: raw_bytes}) without decompiling tables."""
    font = TTFont(path, recalcBBoxes=False, recalcTimestamp=False)
    tables = {}
    for tag in font.reader.tables:
        tables[tag] = font.getTableData(tag)
    return font, tables


def glyph_record_range(font, glyph_name):
    """Return the [start, end) byte range of a glyph inside raw glyf data."""
    gid = font.getGlyphID(glyph_name)
    loca = font["loca"]
    start = int(loca[gid])
    end = int(loca[gid + 1])
    return gid, start, end


def set_u16(buffer, offset, value):
    struct.pack_into(">H", buffer, offset, value)


def set_s16(buffer, offset, value):
    struct.pack_into(">h", buffer, offset, value)


def corrupt_component_gid(path, glyph_name, component_index, new_gid):
    """Point a composite's component at an out of range glyph id."""
    font, tables = raw_tables(path)
    try:
        _gid, start, end = glyph_record_range(font, glyph_name)
        glyf = bytearray(tables["glyf"])
        # Header is 10 bytes; each component starts with flags(2)+gid(2).
        cursor = start + 10
        for index in range(component_index + 1):
            flags = struct.unpack_from(">H", glyf, cursor)[0]
            if index == component_index:
                set_u16(glyf, cursor + 2, new_gid)
                break
            cursor += _component_size(flags)
        tables["glyf"] = bytes(glyf)
        _write_tables(path, font, tables)
    finally:
        font.close()


def corrupt_component_point_args(path, glyph_name, component_index, point1, point2):
    """Overwrite a point-aligned component's point indices."""
    font, tables = raw_tables(path)
    try:
        _gid, start, end = glyph_record_range(font, glyph_name)
        glyf = bytearray(tables["glyf"])
        cursor = start + 10
        for index in range(component_index + 1):
            flags = struct.unpack_from(">H", glyf, cursor)[0]
            if index == component_index:
                if flags & 0x0001:  # ARG_1_AND_2_ARE_WORDS
                    set_u16(glyf, cursor + 4, point1)
                    set_u16(glyf, cursor + 6, point2)
                else:
                    glyf[cursor + 4] = point1 & 0xFF
                    glyf[cursor + 5] = point2 & 0xFF
                break
            cursor += _component_size(flags)
        tables["glyf"] = bytes(glyf)
        _write_tables(path, font, tables)
    finally:
        font.close()


def truncate_glyph_record(path, glyph_name, cut_bytes):
    """Shorten a glyph record by overwriting its loca end offset."""
    font, tables = raw_tables(path)
    try:
        gid, start, end = glyph_record_range(font, glyph_name)
        new_end = max(start, end - cut_bytes)
        loca = bytearray(tables["loca"])
        long_format = bool(font["head"].indexToLocFormat)
        if long_format:
            struct.pack_into(">I", loca, (gid + 1) * 4, new_end)
        else:
            struct.pack_into(">H", loca, (gid + 1) * 2, new_end // 2)
        tables["loca"] = bytes(loca)
        _write_tables(path, font, tables)
    finally:
        font.close()


def add_component_cycle(path, parent_name, child_name):
    """Rewrite parent's first component to point back at itself (cycle).

    ``child_name`` is accepted for readability at call sites but the cycle is
    created by overwriting the first component glyph id with the parent's own
    id.
    """
    font, tables = raw_tables(path)
    try:
        parent_gid, start, _end = glyph_record_range(font, parent_name)
        glyf = bytearray(tables["glyf"])
        # First component gid field sits right after the component flags.
        set_u16(glyf, start + 10 + 2, parent_gid)
        tables["glyf"] = bytes(glyf)
        _write_tables(path, font, tables)
    finally:
        font.close()


def _component_size(flags):
    size = 4  # flags + glyph id
    size += 4 if flags & 0x0001 else 2  # arguments
    if flags & 0x0080:
        size += 8
    elif flags & 0x0040:
        size += 4
    elif flags & 0x0008:
        size += 2
    return size


def _write_tables(path, font, tables):
    # Rewrite the whole sfnt via fontTools, preserving table bytes.
    from fontTools.ttLib import newTable

    for tag, data in tables.items():
        table = newTable(tag)
        table.data = data
        font.tables[tag] = table
        # Mark as loaded with raw data so the compiler emits it verbatim.
        table.compile = lambda ttFont, _data=data: _data
    font.save(path)
