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

"""A strict, self contained binary reader for the ``glyf``/``loca`` tables.

fontTools' own :class:`~fontTools.ttLib.tables._g_l_y_f.table__g_l_y_f`
follows a "best effort" philosophy: malformed glyphs are often repaired or
only fail when they happen to be drawn.  Plate font assembly instead needs
per glyph corruption isolation, so every glyph is parsed here from the raw
table bytes with explicit bounds checks.

Only the subset described in the plate font specification is understood:

* simple outlines (quadratic TrueType contours);
* composite glyphs whose components use only integer translations or point
  alignment (nested composites are allowed, including multi level nesting);
* no hinting instruction semantics are needed; instruction bytes are
  skipped and never copied to the output.

Anything outside that subset makes the affected glyph *unsupported*, while
truncation, out of range component indices, invalid point references and
component cycles make it *damaged*.  In both cases only glyphs depending on
the bad record become unusable.
"""

import struct

# --- glyf simple glyph flags -----------------------------------------------
flagOnCurve = 0x01
flagXShort = 0x02
flagYShort = 0x04
flagRepeat = 0x08
flagXsame = 0x10
flagYsame = 0x20

# --- glyf composite flags --------------------------------------------------
ARG_1_AND_2_ARE_WORDS = 0x0001
ARGS_ARE_XY_VALUES = 0x0002
WE_HAVE_A_SCALE = 0x0008
MORE_COMPONENTS = 0x0020
WE_HAVE_AN_X_AND_Y_SCALE = 0x0040
WE_HAVE_A_TWO_BY_TWO = 0x0080
WE_HAVE_INSTRUCTIONS = 0x0100

# Specification limits for legal candidate glyphs.
MAX_EXPANDED_POINTS = 4096
COORD_MIN = -8192
COORD_MAX = 8191

# Defensive cap while still reading the binary representation, before the
# 4096 point "expanded" limit can be checked.
MAX_SIMPLE_POINTS = 4096
MAX_CONTOURS = 4096


class GlyphParseError(Exception):
    """Raised for glyph level damage or unsupported constructs.

    ``kind`` is a short machine readable code used in the build report.
    """

    def __init__(self, kind, message, *, component=None):
        super().__init__(message)
        self.kind = kind
        self.message = message
        # When the problem was found while following a component reference,
        # ``component`` holds the referenced glyph id; otherwise it is None.
        self.component = component


class _Truncated(GlyphParseError):
    def __init__(self, message, *, component=None):
        super().__init__("truncated_outline", message, component=component)


class _Reader:
    """Bounded big endian cursor over a bytes buffer."""

    __slots__ = ("data", "pos", "end", "component")

    def __init__(self, data, pos=0, end=None, component=None):
        self.data = data
        self.pos = pos
        self.end = len(data) if end is None else end
        self.component = component

    def remaining(self):
        return self.end - self.pos

    def read(self, size):
        if size < 0 or self.pos + size > self.end:
            raise _Truncated(
                "unexpected end of glyph data (needed %d bytes at %d)"
                % (size, self.pos),
                component=self.component,
            )
        value = self.data[self.pos : self.pos + size]
        self.pos += size
        return value

    def u8(self):
        return self.read(1)[0]

    def s8(self):
        return struct.unpack(">b", self.read(1))[0]

    def u16(self):
        return struct.unpack(">H", self.read(2))[0]

    def s16(self):
        return struct.unpack(">h", self.read(2))[0]


def parse_loca(raw_loca, num_glyphs, long_format):
    """Parse a raw ``loca`` table into glyph byte offsets.

    Returns a list of ``num_glyphs + 1`` offsets into the ``glyf`` table.
    Raises :class:`GlyphParseError` when the table is truncated or does not
    cover the advertised number of glyphs.
    """
    entry_size = 4 if long_format else 2
    needed = (num_glyphs + 1) * entry_size
    if len(raw_loca) < needed:
        raise GlyphParseError(
            "loca_truncated",
            "'loca' table is too small: %d bytes, need %d"
            % (len(raw_loca), needed),
        )
    offsets = []
    pos = 0
    for _ in range(num_glyphs + 1):
        if long_format:
            (value,) = struct.unpack_from(">I", raw_loca, pos)
        else:
            (value,) = struct.unpack_from(">H", raw_loca, pos)
            value *= 2
        offsets.append(value)
        pos += entry_size
    return offsets


class ParsedGlyph:
    """Validated, partially parsed glyph record.

    Three flavours exist:

    * ``empty``  -- a zero length glyph (legal space glyph);
    * ``simple`` -- :attr:`coordinates`, :attr:`flags` and
      :attr:`end_pts` describe the expanded, delta-decoded outline;
    * ``composite`` -- :attr:`components` is an ordered list of
      :class:`Component` records.

    Instances are only created after the binary representation itself has
    been validated, so they never carry raw truncated data.
    """

    __slots__ = (
        "gid",
        "is_empty",
        "coordinates",
        "flags",
        "end_pts",
        "components",
        "point_count",
    )

    def __init__(self, gid):
        self.gid = gid
        self.is_empty = False
        # Simple glyph data.
        self.coordinates = None
        self.flags = None
        self.end_pts = None
        # Composite glyph data.
        self.components = None
        self.point_count = 0

    @property
    def is_composite(self):
        return self.components is not None


class Component:
    """One component reference inside a composite glyph."""

    __slots__ = ("gid", "dx", "dy", "point_arg", "arg_point1", "arg_point2")

    def __init__(self, gid, dx, dy, point_arg, arg_point1, arg_point2):
        self.gid = gid
        # Integer translation in font design units.  Only non zero for
        # offset (non point) arguments.
        self.dx = dx
        self.dy = dy
        # True when the arguments are point indices rather than offsets.
        self.point_arg = point_arg
        # Point index on the parent / component (point args only).
        self.arg_point1 = arg_point1
        self.arg_point2 = arg_point2


def _parse_simple(reader, number_of_contours):
    """Parse a simple glyph body positioned after the 10 byte header."""
    if number_of_contours > MAX_CONTOURS:
        raise GlyphParseError(
            "unsupported",
            "glyph has %d contours, limit is %d"
            % (number_of_contours, MAX_CONTOURS),
        )
    end_pts = [reader.u16() for _ in range(number_of_contours)]
    instruction_length = reader.u16()
    # Hint instructions are irrelevant for plate output; skip the bytes.
    reader.read(instruction_length)

    total_points = end_pts[-1] + 1 if end_pts else 0
    if total_points > MAX_SIMPLE_POINTS:
        raise GlyphParseError(
            "too_many_points",
            "glyph declares %d points, limit is %d"
            % (total_points, MAX_SIMPLE_POINTS),
        )

    # --- flags, honouring repeat counts ------------------------------------
    # A set flagRepeat bit means the next byte holds the number of
    # *additional* repeats, so the flag applies 1 + count times in total
    # (matches the TrueType spec and fontTools' own decoder).
    flags = []
    while len(flags) < total_points:
        flag = reader.u8()
        repeat = 1
        if flag & flagRepeat:
            repeat = reader.u8() + 1
            if repeat - 1 == 0 or len(flags) + repeat > total_points:
                raise GlyphParseError(
                    "invalid_repeat",
                    "invalid flag repeat count %d at point %d"
                    % (repeat - 1, len(flags)),
                )
        flags.extend([flag] * repeat)
    if len(flags) != total_points:
        raise GlyphParseError(
            "invalid_flags", "flag count does not match points"
        )

    # --- x coordinates, delta encoded --------------------------------------
    xs = [0] * total_points
    last = 0
    for i in range(total_points):
        flag = flags[i]
        if flag & flagXShort:
            delta = reader.u8()
            if not (flag & flagXsame):
                delta = -delta
        elif flag & flagXsame:
            delta = 0
        else:
            delta = reader.s16()
        last += delta
        xs[i] = last

    # --- y coordinates, delta encoded --------------------------------------
    ys = [0] * total_points
    last = 0
    for i in range(total_points):
        flag = flags[i]
        if flag & flagYShort:
            delta = reader.u8()
            if not (flag & flagYsame):
                delta = -delta
        elif flag & flagYsame:
            delta = 0
        else:
            delta = reader.s16()
        last += delta
        ys[i] = last

    coordinates = list(zip(xs, ys))
    return coordinates, flags, end_pts


def _parse_composite(reader, num_glyphs):
    """Parse a composite glyph body positioned after the 10 byte header."""
    components = []
    have_instructions = False

    while True:
        flags = reader.u16()
        component_gid = reader.u16()
        if component_gid >= num_glyphs:
            raise GlyphParseError(
                "component_index_out_of_range",
                "component references glyph id %d but the font only has %d "
                "glyphs" % (component_gid, num_glyphs),
                component=component_gid,
            )

        point_arg = not bool(flags & ARGS_ARE_XY_VALUES)
        arg_point1 = None
        arg_point2 = None
        dx = dy = 0
        if point_arg:
            if flags & ARG_1_AND_2_ARE_WORDS:
                arg_point1 = reader.u16()
                arg_point2 = reader.u16()
            else:
                arg_point1 = reader.u8()
                arg_point2 = reader.u8()
        else:
            if flags & ARG_1_AND_2_ARE_WORDS:
                dx = reader.s16()
                dy = reader.s16()
            else:
                dx = reader.s8()
                dy = reader.s8()

        # Any affine transform other than identity is outside the supported
        # subset (no component scaling).  Consume its bytes first so that the
        # following component/instruction bytes stay correctly aligned.
        if flags & WE_HAVE_A_TWO_BY_TWO:
            reader.read(8)
            raise GlyphParseError(
                "component_scaling",
                "two-by-two component transforms are not supported",
                component=component_gid,
            )
        if flags & WE_HAVE_AN_X_AND_Y_SCALE:
            reader.read(4)
            raise GlyphParseError(
                "component_scaling",
                "independent x/y component scales are not supported",
                component=component_gid,
            )
        if flags & WE_HAVE_A_SCALE:
            reader.read(2)
            raise GlyphParseError(
                "component_scaling",
                "scaled components are not supported",
                component=component_gid,
            )

        components.append(
            Component(
                component_gid,
                dx,
                dy,
                point_arg,
                arg_point1,
                arg_point2,
            )
        )

        if flags & WE_HAVE_INSTRUCTIONS:
            have_instructions = True
        if not (flags & MORE_COMPONENTS):
            break
        if len(components) > MAX_CONTOURS:
            raise GlyphParseError(
                "too_many_components",
                "composite glyph references more than %d components"
                % MAX_CONTOURS,
            )

    if have_instructions:
        instruction_length = reader.u16()
        reader.read(instruction_length)

    return components


def parse_glyph(gid, raw_glyf, start, end, num_glyphs):
    """Parse one glyph record from the raw ``glyf`` table.

    ``start``/``end`` come from the parsed ``loca`` table.  Returns a
    :class:`ParsedGlyph` or raises :class:`GlyphParseError`.
    """
    if start > end or end > len(raw_glyf) or start < 0:
        raise _Truncated(
            "glyph %d loca range [%d, %d) is outside the glyf table "
            "(length %d)" % (gid, start, end, len(raw_glyf))
        )

    glyph = ParsedGlyph(gid)
    if start == end:
        # Zero length record: legal empty glyph (e.g. a space).
        glyph.is_empty = True
        return glyph

    reader = _Reader(raw_glyf, start, end)
    number_of_contours = reader.s16()
    # bbox: xMin, yMin, xMax, yMax.  Output bounds are recalculated after
    # flattening, so the stored values are only checked for readability.
    reader.read(8)

    if number_of_contours == 0:
        # Header only, no outline data: also an empty glyph.
        glyph.is_empty = True
        return glyph
    if number_of_contours < -1:
        raise GlyphParseError(
            "invalid_contour_count",
            "glyph %d has invalid numberOfContours %d"
            % (gid, number_of_contours),
        )

    if number_of_contours == -1:
        glyph.components = _parse_composite(reader, num_glyphs)
        if not glyph.components:
            raise GlyphParseError(
                "invalid_composite",
                "composite glyph %d has no components" % gid
            )
    else:
        coordinates, flags, end_pts = _parse_simple(
            reader, number_of_contours
        )
        glyph.coordinates = coordinates
        glyph.flags = flags
        glyph.end_pts = end_pts
        glyph.point_count = len(coordinates)
        _check_coordinate_range(coordinates, gid)
    return glyph


def _check_coordinate_range(coordinates, gid, *, component=None):
    for x, y in coordinates:
        if not (COORD_MIN <= x <= COORD_MAX and COORD_MIN <= y <= COORD_MAX):
            raise GlyphParseError(
                "coordinate_out_of_range",
                "glyph %d has coordinate (%d, %d) outside [%d, %d]"
                % (gid, x, y, COORD_MIN, COORD_MAX),
                component=component,
            )


class FlatOutline:
    """Fully expanded simple outline ready for output.

    ``coordinates`` and ``flags`` cover every contour back to back;
    ``end_pts`` stores the inclusive end point index of each contour.
    ``None`` represents a legal empty (zero outline) glyph.
    """

    __slots__ = ("coordinates", "flags", "end_pts", "point_count")

    def __init__(self, coordinates, flags, end_pts):
        self.coordinates = coordinates
        self.flags = flags
        self.end_pts = end_pts
        self.point_count = len(coordinates)


class _GlyphExpander:
    """Recursive, memoised flattener for one parsed ``glyf`` table.

    The memo maps a glyph id to its expansion at translation (0, 0):
    ``(coordinates, flags, end_pts, point_count)``.  Empty glyphs cache an
    empty tuple.  Memo entries are only written after a glyph has fully
    validated, so a damaged dependency can never poison later lookups.
    """

    def __init__(self, get_glyph, root_gid):
        self._get_glyph = get_glyph
        self._root_gid = root_gid
        self._memo = {}
        self._active = []

    def expand(self):
        result = self._resolve(self._root_gid, (0, 0))
        if result is None:
            return None
        coordinates, flags, end_pts, _ = result
        return FlatOutline(coordinates, flags, end_pts)

    def _resolve(self, gid, translation):
        if gid in self._active:
            chain = " -> ".join(str(g) for g in self._active + [gid])
            raise GlyphParseError(
                "component_cycle",
                "component cycle detected: %s" % chain,
                component=gid,
            )
        if gid in self._memo:
            base = self._memo[gid]
            return self._translate(base, translation)

        glyph = self._get_glyph(gid)
        if glyph.is_empty:
            self._memo[gid] = ([], [], [], 0)
            return None

        self._active.append(gid)
        try:
            if not glyph.is_composite:
                base = (
                    list(glyph.coordinates),
                    list(glyph.flags),
                    list(glyph.end_pts),
                    glyph.point_count,
                )
                self._memo[gid] = base
                result = self._translate(base, translation)
                if result[3] > MAX_EXPANDED_POINTS:
                    raise GlyphParseError(
                        "too_many_points",
                        "glyph %d has %d points, limit is %d"
                        % (gid, result[3], MAX_EXPANDED_POINTS),
                    )
                _check_coordinate_range(result[0], self._root_gid)
                return result

            coordinates = []
            flags = []
            end_pts = []
            for component in glyph.components:
                if component.point_arg:
                    # The child expansion at (0,0) gives its own point
                    # coordinates; parent points are those accumulated so
                    # far in the parent's own coordinate space.
                    child_result = self._resolve(component.gid, (0, 0))
                    child_points = (
                        child_result[0] if child_result is not None else []
                    )
                    if (
                        component.arg_point1 >= len(coordinates)
                        or component.arg_point2 >= len(child_points)
                    ):
                        raise GlyphParseError(
                            "invalid_point_reference",
                            "component of glyph %d references points %d/%d "
                            "but only %d parent and %d component points exist"
                            % (
                                gid,
                                component.arg_point1,
                                component.arg_point2,
                                len(coordinates),
                                len(child_points),
                            ),
                            component=component.gid,
                        )
                    px, py = coordinates[component.arg_point1]
                    cx, cy = child_points[component.arg_point2]
                    offset = (px - cx, py - cy)
                else:
                    offset = (component.dx, component.dy)

                child_result = self._resolve(component.gid, offset)
                if child_result is None:
                    continue
                child_coordinates, child_flags, child_end_pts, child_count = (
                    child_result
                )
                base_index = len(coordinates)
                coordinates.extend(child_coordinates)
                flags.extend(child_flags)
                end_pts.extend(base_index + e for e in child_end_pts)

            point_count = len(coordinates)
            if point_count > MAX_EXPANDED_POINTS:
                raise GlyphParseError(
                    "too_many_points",
                    "glyph %d expands to %d points, limit is %d"
                    % (gid, point_count, MAX_EXPANDED_POINTS),
                )
            _check_coordinate_range(coordinates, self._root_gid)
            base = (coordinates, flags, end_pts, point_count)
            self._memo[gid] = base
            return self._translate(base, translation)
        finally:
            self._active.pop()

    @staticmethod
    def _translate(base, translation):
        coordinates, flags, end_pts, point_count = base
        if translation == (0, 0) or not coordinates:
            return (list(coordinates), list(flags), list(end_pts), point_count)
        tx, ty = translation
        moved = [(x + tx, y + ty) for (x, y) in coordinates]
        return (moved, list(flags), list(end_pts), point_count)


def expand_glyph(gid, get_glyph):
    """Fully expand glyph ``gid`` into a single :class:`FlatOutline`.

    ``get_glyph(other_gid)`` must return a validated :class:`ParsedGlyph`
    (raising :class:`GlyphParseError` for damaged dependencies).  The
    expansion enforces cycle detection, point argument validity, the 4096
    expanded point limit and the coordinate range on every translated
    point.  Point alignment is resolved by integer subtraction of the
    referenced points, preserving the resulting position changes exactly.
    Returns ``None`` for a legal empty glyph.
    """
    return _GlyphExpander(get_glyph, gid).expand()
