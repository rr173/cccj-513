"""Streaming TTC 1.0 writer.

The output is a plain TrueType Collection version 1.0:

    ttcf header ("ttcf", 0x00010000, numFonts, offset table)
    font 0 sfnt directory
    font 1 sfnt directory
    ...
    shared table data blocks (4-byte aligned)

Physical table data is written once and referenced by every face whose
directory points at it.  Two kinds of table content exist:

* reconstructed blobs (glyf/loca/hmtx outputs) held as small ``bytes``
  objects;
* pass-through blocks (including the potentially multi-megabyte vendor
  tables) streamed straight from the Brotli spool without ever being read
  into memory wholesale.

Table content is deduplicated so that identical data occupies a single
physical block regardless of which global directory entry produced it.
"""

import hashlib
import struct

from fontTools.ttLib import getSearchRange
from fontTools.ttLib.sfnt import calcChecksum

from .errors import WOFF2CollectionError

_TTCF_SIGNATURE = b"ttcf"
_TTC_VERSION_1_0 = 0x00010000
_SFNT_VERSION = b"\x00\x01\x00\x00"
_SFNT_DIRECTORY_SIZE = 12
_SFNT_ENTRY_SIZE = 16
_CHUNK_SIZE = 1 << 20
_PADDING = b"\x00\x00\x00\x00"


class _PhysicalRecord:
    """One on-disk table block, possibly referenced by several faces."""

    __slots__ = (
        "key",
        "tag",
        "length",
        "checksum",
        "offset",
        "blob",
        "spool_entry",
        "reconstructor",
    )

    def __init__(self, key, tag, length, blob=None, spool_entry=None,
                 reconstructor=None):
        self.key = key
        self.tag = tag
        self.length = length
        self.checksum = 0
        self.offset = 0
        # Exactly one data source is set.
        self.blob = blob
        self.spool_entry = spool_entry
        self.reconstructor = reconstructor


def _checksum_bytes(data, tag):
    if tag == "head":
        # The checkSumAdjustment field (bytes 8..12) is treated as zero
        # when computing the head table checksum.
        return calcChecksum(data[:8] + b"\x00\x00\x00\x00" + data[12:])
    return calcChecksum(data)


class TTCWriter:
    def __init__(self, header, reconstructor):
        self.header = header
        self.reconstructor = reconstructor

    # ------------------------------------------------------------- planning

    def plan(self, face_data):
        """Resolve every face's tables into deduplicated physical records.

        ``face_data`` is a list of (blobs, pass_through) tuples, one per
        face in collection order.
        """
        records = {}
        face_records = []
        for font_number, (blobs, pass_through) in enumerate(face_data):
            ordered = []
            # Preserve the face's own directory order for checksum math and
            # deterministic layout; the written sfnt directory is sorted by
            # tag afterwards.
            face_entries = self.reconstructor.face_entries(font_number)
            for entry in face_entries:
                tag = entry.tag
                if tag in pass_through:
                    record = self._spool_record(records, pass_through[tag])
                else:
                    data = blobs[tag]
                    record = self._memory_record(records, tag, data)
                ordered.append(record)
            face_records.append(ordered)
        return records, face_records

    def _spool_record(self, records, entry):
        key = ("spool", entry.global_index)
        record = records.get(key)
        if record is None:
            record = _PhysicalRecord(
                key=key,
                tag=entry.tag,
                length=entry.spool_length,
                spool_entry=entry,
                reconstructor=self.reconstructor,
            )
            records[key] = record
        return record

    def _memory_record(self, records, tag, data):
        # Content-addressed: identical reconstructed output shares one block.
        digest = hashlib.sha256(data).digest()
        key = ("mem", digest)
        record = records.get(key)
        if record is None:
            record = _PhysicalRecord(
                key=key, tag=tag, length=len(data), blob=data
            )
            records[key] = record
        return record

    # ------------------------------------------------------------- checksums

    def _compute_checksums(self, records, spool):
        """Calculate every record's checksum from its actual output bytes.

        The data may arrive in arbitrary chunk sizes, so a 0..3 byte tail is
        carried between chunks and every checksum block is kept 4-byte
        aligned.  The 'head' table special-cases bytes 8..12
        (checkSumAdjustment), which the OpenType spec says must be treated
        as zero when the head checksum is computed.
        """
        for record in records.values():
            if record.blob is not None:
                record.checksum = _checksum_bytes(record.blob, record.tag)
                continue

            entry = record.spool_entry
            spool.seek(entry.spool_offset)
            checksum = 0
            tail = b""
            position = 0
            remaining = entry.spool_length
            while remaining > 0:
                chunk = spool.read(min(_CHUNK_SIZE, remaining))
                if not chunk:
                    raise WOFF2CollectionError(
                        "table '%s' (entry %d) is truncated while "
                        "computing checksums" % (entry.tag, entry.global_index)
                    )
                remaining -= len(chunk)
                if record.tag == "head":
                    chunk = self._blank_head_adjustment(
                        chunk, position, entry.spool_length
                    )
                position += len(chunk)
                tail += chunk
                aligned_len = len(tail) - (len(tail) % 4)
                block, tail = tail[:aligned_len], tail[aligned_len:]
                if block:
                    checksum = _add_checksum(checksum, block)
            if tail:  # final partial block is zero-padded for the checksum
                checksum = _add_checksum(checksum, tail)
            record.checksum = checksum & 0xFFFFFFFF

    @staticmethod
    def _blank_head_adjustment(chunk, position, total_length):
        """Zero the checkSumAdjustment field (file-relative bytes 8..11)."""
        field_start = 8
        field_end = 12
        overlap_start = max(position, field_start)
        overlap_end = min(position + len(chunk), field_end)
        if overlap_end <= overlap_start:
            return chunk
        mutable = bytearray(chunk)
        for relative in range(
            overlap_start - position, overlap_end - position
        ):
            mutable[relative] = 0
        return bytes(mutable)

    # ------------------------------------------------------------- layout

    def _layout(self, face_records):
        num_fonts = len(face_records)
        cursor = 12 + 4 * num_fonts  # ttcf header + font offset table
        font_directory_offsets = []
        for records_in_face in face_records:
            font_directory_offsets.append(cursor)
            cursor += _SFNT_DIRECTORY_SIZE + _SFNT_ENTRY_SIZE * len(records_in_face)

        # Assign data-block offsets in first-reference order; identical
        # content already collapsed to one record during planning.
        seen = set()
        for records_in_face in face_records:
            for record in records_in_face:
                if record.key in seen:
                    continue
                seen.add(record.key)
                record.offset = cursor
                cursor += (record.length + 3) & ~3
        total_size = cursor
        return font_directory_offsets, total_size

    # ------------------------------------------------------------- writing

    def write(self, outfile, face_data, spool):
        records, face_records = self.plan(face_data)
        self._compute_checksums(records, spool)
        font_offsets, _total = self._layout(face_records)

        num_fonts = len(face_records)
        # 1) TTC 1.0 header + font offset table (offsets patched below).
        outfile.write(_TTCF_SIGNATURE)
        outfile.write(struct.pack(">LL", _TTC_VERSION_1_0, num_fonts))
        outfile.write(struct.pack(">%dL" % num_fonts, *font_offsets))

        # 2) Per-font sfnt directories.
        for records_in_face in face_records:
            sorted_records = sorted(records_in_face, key=lambda r: r.tag)
            num_tables = len(sorted_records)
            search_range, entry_selector, range_shift = getSearchRange(
                num_tables, 16
            )
            outfile.write(_SFNT_VERSION)
            outfile.write(
                struct.pack(
                    ">HHHH",
                    num_tables,
                    search_range,
                    entry_selector,
                    range_shift,
                )
            )
            for record in sorted_records:
                outfile.write(
                    struct.pack(
                        ">4sLLL",
                        record.tag.encode("latin-1"),
                        record.checksum,
                        record.offset,
                        record.length,
                    )
                )

        # 3) Table data blocks.
        head_locations = []  # (file offset of head block, face number)
        written = set()
        for font_number, records_in_face in enumerate(face_records):
            for record in records_in_face:
                if record.key in written:
                    continue
                written.add(record.key)
                if outfile.tell() != record.offset:
                    raise WOFF2CollectionError("internal TTC layout error")
                if record.blob is not None:
                    outfile.write(record.blob)
                else:
                    record.reconstructor.stream_spool_entry(
                        record.spool_entry, outfile
                    )
                if record.tag == "head":
                    head_locations.append((record.offset, font_number))
                padded_length = (record.length + 3) & ~3
                pad = padded_length - record.length
                if pad:
                    outfile.write(_PADDING[:pad])

        # 4) Patch each face's head checkSumAdjustment.
        for head_offset, font_number in head_locations:
            adjustment = self._checksum_adjustment(
                face_records[font_number], font_offsets[font_number]
            )
            outfile.seek(head_offset + 8)
            outfile.write(struct.pack(">L", adjustment))

    def _checksum_adjustment(self, records_in_face, directory_offset):
        """Compute head.checkSumAdjustment per the OpenType spec.

        The whole-file checksum (directory + every table, with the
        adjustment field itself treated as zero) plus the stored adjustment
        must equal 0xB1B0AFBA.  Each record's checksum already treats head
        specially, so summing them and adding the directory checksum gives
        the file checksum without the adjustment field.
        """
        num_tables = len(records_in_face)
        search_range, entry_selector, range_shift = getSearchRange(num_tables, 16)
        directory = _SFNT_VERSION + struct.pack(
            ">HHHH", num_tables, search_range, entry_selector, range_shift
        )
        checksum = 0
        for record in sorted(records_in_face, key=lambda r: r.tag):
            directory += struct.pack(
                ">4sLLL",
                record.tag.encode("latin-1"),
                record.checksum,
                record.offset,
                record.length,
            )
            checksum = (checksum + record.checksum) & 0xFFFFFFFF
        checksum = (checksum + calcChecksum(directory)) & 0xFFFFFFFF
        return (0xB1B0AFBA - checksum) & 0xFFFFFFFF


def _add_checksum(current, block):
    if len(block) % 4:
        block = block + _PADDING[: 4 - (len(block) % 4)]
    values = struct.unpack(">%dL" % (len(block) // 4), block)
    return (current + sum(values)) & 0xFFFFFFFF
