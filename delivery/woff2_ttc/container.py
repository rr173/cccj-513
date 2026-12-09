"""Parser for the WOFF2 collection container.

This implements the collection layer defined by the WOFF2 specification
("WOFF Font File Structure" / W3C WOFF2, section on font collections) on top
of the ordinary single-font WOFF2 table directory encoding already supported
by fontTools' ``fontTools.ttLib.woff2`` module.

The parser only understands the on-disk container layout:

* the 48-byte WOFF2 header (extended in collection mode by the TTC version,
  the 255UInt16-encoded font count and the 256UIntBase128 font index);
* the global table directory made of flag byte, optional arbitrary tag and
  one or two UIntBase128 lengths;
* the per-font offset table reconstructed from the 256UIntBase128 index.

Table data itself is never materialised here.  Every directory entry keeps
its offset and length inside the (spooled) Brotli output so that the
reconstruction stage can stream tables one at a time.
"""

import struct

from fontTools.ttLib import TTLibError
from fontTools.ttLib.woff2 import (
    WOFF2DirectoryEntry,
    woff2DirectorySize,
)

from .errors import WOFF2CollectionError


# WOFF2 header fields (identical layout to the single-font header).
_WOFF2_HEADER_SIZE = woff2DirectorySize  # 48 bytes
_HEADER_FORMAT = ">4s4sLHHLLHHLLLLL"
_HEADER_FIELDS = (
    "signature",
    "sfntVersion",
    "length",
    "numTables",
    "reserved",
    "totalSfntSize",
    "totalCompressedSize",
    "majorVersion",
    "minorVersion",
    "metaOffset",
    "metaLength",
    "metaOrigLength",
    "privOffset",
    "privLength",
)

# Extended collection header fields that follow the standard header.
_TTC_VERSION_FORMAT = ">L"
_TTC_VERSION_SIZE = 4

_TTC_FLAVOR_TTCF = 0x74746366  # "ttcf"
_TTC_VERSION_1_0 = 0x00010000
_TTC_VERSION_2_0 = 0x00020000

# Transformed-table semantics, per WOFF2 section 5.
_GLYF_TAG = "glyf"
_LOCA_TAG = "loca"
_HMTX_TAG = "hmtx"

# Maximum number of fonts and tables bounded by the on-disk encodings.
_MAX_255_UINT16 = 0xFFFF
_MAX_256_U_BASE_128 = 0x3FFFFFFF  # 30-bit value


class TableDirectoryEntry:
    """One entry of the global WOFF2 table directory."""

    __slots__ = (
        "global_index",
        "tag",
        "flags",
        "transform_version",
        "orig_length",
        "transform_length",
        "spool_offset",
        "spool_length",
        "transformed",
    )

    def __init__(
        self,
        global_index,
        tag,
        flags,
        orig_length,
        transform_length,
        spool_offset,
        spool_length,
    ):
        self.global_index = global_index
        self.tag = tag
        self.flags = flags
        self.transform_version = flags >> 6
        self.orig_length = orig_length
        self.transform_length = transform_length
        self.spool_offset = spool_offset
        self.spool_length = spool_length
        self.transformed = self._is_transformed()

    def _is_transformed(self):
        # glyf/loca use transform version 3 as the null transform; every
        # other table uses version 0 as the null transform.
        if self.tag in (_GLYF_TAG, _LOCA_TAG):
            return self.transform_version != 3
        return self.transform_version != 0

    def __repr__(self):
        return (
            "TableDirectoryEntry(global_index=%d, tag=%r, transformed=%r, "
            "spool_offset=%d, spool_length=%d, orig_length=%d)"
            % (
                self.global_index,
                self.tag,
                self.transformed,
                self.spool_offset,
                self.spool_length,
                self.orig_length,
            )
        )


class WOFF2CollectionHeader:
    """Parsed, validated view over a WOFF2 collection file."""

    def __init__(self, file):
        self.file = file
        self._parse_header()
        self._parse_collection_extension()
        # Per the WOFF2 collection layout, the font index (per-font table
        # counts and 256UIntBase128 global indices) precedes the global
        # table directory.  The indices are stored first but can only be
        # validated once the directory exists, so they are checked below.
        self._raw_font_table_indices = self._read_font_index()
        self.entries = self._parse_table_directory()
        self.font_table_indices = self._resolve_font_index(
            self._raw_font_table_indices
        )
        self._validate_font_references()
        self._validate_transform_versions()
        self._validate_transform_pairs()
        self._validate_file_layout()

    # ------------------------------------------------------------------ header

    def _parse_header(self):
        data = self.file.read(_WOFF2_HEADER_SIZE)
        if len(data) != _WOFF2_HEADER_SIZE:
            raise WOFF2CollectionError(
                "not a WOFF2 file: header is truncated (%d bytes available, "
                "%d required)" % (len(data), _WOFF2_HEADER_SIZE)
            )
        values = struct.unpack(_HEADER_FORMAT, data)
        for name, value in zip(_HEADER_FIELDS, values):
            setattr(self, name, value)

        if self.signature != b"wOF2":
            raise WOFF2CollectionError(
                "not a WOFF2 file: bad signature %r" % self.signature
            )
        if self.reserved != 0:
            raise WOFF2CollectionError(
                "invalid WOFF2 header: reserved field must be 0"
            )
        if self.sfntVersion != struct.pack(">L", _TTC_FLAVOR_TTCF):
            raise WOFF2CollectionError(
                "not a WOFF2 collection: sfntVersion is %r, expected 'ttcf'; "
                "this unpacker only handles TrueType collections"
                % self.sfntVersion
            )
        if self.numTables == 0:
            raise WOFF2CollectionError(
                "invalid WOFF2 collection: the global table directory is empty"
            )
        if self.totalCompressedSize == 0:
            raise WOFF2CollectionError(
                "invalid WOFF2 collection: totalCompressedSize is 0"
            )

    # ------------------------------------------------- collection (TTC) extension

    def _parse_collection_extension(self):
        data = self.file.read(_TTC_VERSION_SIZE)
        if len(data) != _TTC_VERSION_SIZE:
            raise WOFF2CollectionError(
                "collection header is truncated: TTC version missing"
            )
        (self.ttc_version,) = struct.unpack(_TTC_VERSION_FORMAT, data)
        if self.ttc_version not in (_TTC_VERSION_1_0, _TTC_VERSION_2_0):
            raise WOFF2CollectionError(
                "unrecognized TTC header version 0x%08x (only 1.0/2.0 are "
                "defined)" % self.ttc_version
            )

        self.num_fonts = self._read_255_u16()
        if self.num_fonts == 0:
            raise WOFF2CollectionError(
                "invalid WOFF2 collection: numFonts must be greater than 0"
            )

    # --------------------------------------------------------- global directory

    def _parse_table_directory(self):
        entries = []
        spool_offset = 0
        # Reuse fontTools' entry parser so UIntBase128 / known-tag decoding
        # stays byte-identical with the single-font implementation.
        for index in range(self.numTables):
            ft_entry = WOFF2DirectoryEntry()
            try:
                ft_entry.fromFile(self.file)
            except TTLibError as exc:
                raise WOFF2CollectionError(
                    "malformed table directory entry %d: %s" % (index, exc)
                ) from exc

            tag = ft_entry.tag
            if ft_entry.transformed:
                transform_length = ft_entry.length
                if tag == _LOCA_TAG and transform_length != 0:
                    raise WOFF2CollectionError(
                        "the transformLength of the 'loca' table must be 0 "
                        "(entry %d)" % index
                    )
                spool_length = transform_length
            else:
                transform_length = None
                # Null-transform entries carry their original table bytes.
                spool_length = ft_entry.origLength

            entries.append(
                TableDirectoryEntry(
                    global_index=index,
                    tag=tag,
                    flags=ft_entry.flags,
                    orig_length=ft_entry.origLength,
                    transform_length=transform_length,
                    spool_offset=spool_offset,
                    spool_length=spool_length,
                )
            )
            spool_offset += spool_length

        self.total_uncompressed_size = spool_offset
        if spool_offset == 0:
            raise WOFF2CollectionError(
                "invalid WOFF2 collection: the Brotli payload contains no "
                "table data"
            )
        return entries

    # ------------------------------------------------------------- font index

    def _read_font_index(self):
        """Read the per-font index that precedes the global directory.

        Returns a tuple of raw 256UIntBase128 index lists; the indices are
        only resolved against the (not yet parsed) global directory by
        :meth:`_resolve_font_index`.
        """
        per_font = []
        for font_number in range(self.num_fonts):
            num_font_tables = self._read_255_u16()
            if num_font_tables == 0:
                raise WOFF2CollectionError(
                    "font %d has an empty table directory" % font_number
                )
            indices = []
            for _ in range(num_font_tables):
                indices.append(self._read_256_u_base128())
            per_font.append(tuple(indices))
        return tuple(per_font)

    def _resolve_font_index(self, raw_indices):
        per_font = []
        for font_number, indices in enumerate(raw_indices):
            resolved = []
            seen_tags = set()
            for global_index in indices:
                if global_index >= self.numTables:
                    raise WOFF2CollectionError(
                        "font %d references non-existent global table entry "
                        "%d (directory only contains %d entries)"
                        % (font_number, global_index, self.numTables)
                    )
                tag = self.entries[global_index].tag
                if tag in seen_tags:
                    raise WOFF2CollectionError(
                        "font %d lists the same tag %r more than once"
                        % (font_number, tag)
                    )
                seen_tags.add(tag)
                resolved.append(global_index)
            per_font.append(tuple(resolved))
        return tuple(per_font)

    # --------------------------------------------------------- semantic checks

    def _validate_font_references(self):
        # The 256UIntBase128 bounds check above already rejects references to
        # missing entries; here we verify each face has the mandatory tables.
        required = ("head", "maxp", "hhea")
        for font_number, indices in enumerate(self.font_table_indices):
            tags = {self.entries[i].tag for i in indices}
            for tag in required:
                if tag not in tags:
                    raise WOFF2CollectionError(
                        "font %d is missing the required '%s' table"
                        % (font_number, tag)
                    )
            has_glyf = _GLYF_TAG in tags
            has_loca = _LOCA_TAG in tags
            if has_glyf != has_loca:
                raise WOFF2CollectionError(
                    "font %d pairs an unpaired outline/location table: "
                    "'glyf' and 'loca' must appear together" % font_number
                )
            if not has_glyf:
                raise WOFF2CollectionError(
                    "font %d contains no 'glyf'/'loca' tables; this unpacker "
                    "only supports static TrueType outlines" % font_number
                )
            if "CFF " in tags or "CFF2" in tags:
                raise WOFF2CollectionError(
                    "font %d uses CFF outlines; only TrueType (glyf/loca) "
                    "faces are supported" % font_number
                )

    def _validate_transform_versions(self):
        for entry in self.entries:
            version = entry.transform_version
            if entry.tag in (_GLYF_TAG, _LOCA_TAG):
                # glyf/loca: version 0 = glyf/loca transform, 3 = null.
                if version not in (0, 3):
                    raise WOFF2CollectionError(
                        "table '%s' (entry %d) uses unsupported transform "
                        "version %d" % (entry.tag, entry.global_index, version)
                    )
            elif entry.tag == _HMTX_TAG:
                # hmtx: version 0 = null, version 1 = hmtx transform.
                if version not in (0, 1):
                    raise WOFF2CollectionError(
                        "table 'hmtx' (entry %d) uses unsupported transform "
                        "version %d" % (entry.global_index, version)
                    )
            else:
                if version != 0:
                    raise WOFF2CollectionError(
                        "table '%s' (entry %d) uses an unknown transform "
                        "version %d"
                        % (entry.tag, entry.global_index, version)
                    )

    def _validate_transform_pairs(self):
        """glyf and loca must always be transformed (or not) together."""
        for font_number, indices in enumerate(self.font_table_indices):
            pair = {}
            for global_index in indices:
                entry = self.entries[global_index]
                if entry.tag in (_GLYF_TAG, _LOCA_TAG):
                    pair[entry.tag] = entry.transformed
            if pair.get(_GLYF_TAG) != pair.get(_LOCA_TAG):
                raise WOFF2CollectionError(
                    "font %d mixes transformed and untransformed 'glyf'/"
                    "'loca' tables" % font_number
                )
            # A transformed hmtx needs the transformed glyf machinery plus
            # hhea/maxp, which are guaranteed present by the earlier checks.
            for global_index in indices:
                entry = self.entries[global_index]
                if entry.tag == _HMTX_TAG and entry.transformed:
                    if not pair.get(_GLYF_TAG):
                        raise WOFF2CollectionError(
                            "font %d applies the hmtx transform without the "
                            "matching glyf/loca transform" % font_number
                        )

    def _validate_file_layout(self):
        # The Brotli block starts immediately after the variable-length
        # directory/font-index area.
        self.compressed_offset = self.file.tell()
        self.file.seek(0, 2)
        actual_size = self.file.tell()
        if self.length != actual_size:
            raise WOFF2CollectionError(
                "WOFF2 header length field (%d) does not match the actual "
                "file size (%d)" % (self.length, actual_size)
            )
        if self.compressed_offset + self.totalCompressedSize > actual_size:
            raise WOFF2CollectionError(
                "Brotli compressed block extends past the end of the file"
            )

    # ------------------------------------------------------------- codecs

    def _read_exact(self, count, what):
        data = self.file.read(count)
        if len(data) != count:
            raise WOFF2CollectionError(
                "collection header is truncated while reading %s" % what
            )
        return data

    def _read_255_u16(self):
        """Decode one 255UInt16 value (the numFonts/numTables encoding)."""
        first = self.file.read(1)
        if not first:
            raise WOFF2CollectionError(
                "collection header is truncated while reading 255UInt16"
            )
        code = first[0]
        if code == 253:
            tail = self._read_exact(2, "255UInt16 value")
            (value,) = struct.unpack(">H", tail)
        elif code == 254:
            tail = self._read_exact(1, "255UInt16 value")
            value = 506 + tail[0]
        elif code == 255:
            tail = self._read_exact(1, "255UInt16 value")
            value = 253 + tail[0]
        else:
            value = code
        if value > _MAX_255_UINT16:  # defensive; encodings are 16-bit max
            raise WOFF2CollectionError("255UInt16 value out of range")
        return value

    def _read_256_u_base128(self):
        """Decode one 256UIntBase128 value (global table index).

        Up to five bytes, most significant group first; leading zero groups
        are permitted (unlike plain UIntBase128), and the value is bounded to
        30 bits.
        """
        result = 0
        for position in range(5):
            byte = self.file.read(1)
            if not byte:
                raise WOFF2CollectionError(
                    "collection font index is truncated while reading "
                    "256UIntBase128"
                )
            code = byte[0]
            result = (result << 7) | (code & 0x7F)
            if (code & 0x80) == 0:
                if result > _MAX_256_U_BASE_128:
                    raise WOFF2CollectionError(
                        "256UIntBase128 index exceeds 2**30-1"
                    )
                return result
        raise WOFF2CollectionError(
            "256UIntBase128 sequence is longer than 5 bytes"
        )

    # ------------------------------------------------------------- accessors

    def entry(self, global_index):
        return self.entries[global_index]

    def spool_slice_bounds(self, entry):
        """Return (offset, length) of an entry inside the Brotli spool."""
        start = entry.spool_offset
        end = start + entry.spool_length
        if end > self.total_uncompressed_size:
            raise WOFF2CollectionError(
                "table '%s' (entry %d) extends past the Brotli payload: "
                "offset %d length %d, payload %d bytes"
                % (
                    entry.tag,
                    entry.global_index,
                    entry.spool_offset,
                    entry.spool_length,
                    self.total_uncompressed_size,
                )
            )
        return start, entry.spool_length
