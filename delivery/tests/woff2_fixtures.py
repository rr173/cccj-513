"""Spec-compliant WOFF2 *collection* encoder, used only by the test-suite.

No released fontTools version can write a WOFF2 collection, so the tests
build their own fixtures with this module.  The per-table WOFF2
preprocessing transforms (glyf/loca and the optional hmtx transform) are
produced by fontTools' own, well-tested single-font WOFF2 writer; this
module then repackages the resulting table payloads into the W3C collection
container layout:

* the standard 48-byte WOFF2 header with sfntVersion "ttcf";
* the TTC version (1.0), a 255UInt16 font count and the per-font 255UInt16
  table counts / 256UIntBase128 global indices;
* the global WOFF2 table directory;
* one Brotli stream containing every table's (possibly transformed) data in
  global-directory order.
"""

import io
import struct

import brotli

from fontTools.ttLib import TTFont
from fontTools.ttLib import sfnt as _ft_sfnt
from fontTools.ttLib.woff2 import (
    WOFF2DirectoryEntry,
    WOFF2FlavorData,
    WOFF2Reader,
    packBase128,
    woff2KnownTags,
    woff2UnknownTagIndex,
)

# Test fixtures deliberately embed large, highly compressible proofing blobs;
# fontTools' decompression-bomb guards exist to protect against untrusted
# files, but the fixture encoder round-trips data we just generated.  These
# guards do not affect the production unpacker, which never instantiates a
# single-font WOFF2Reader for the collection payload.
_ft_sfnt.WOFF_MAX_COMPRESSION_RATIO = None
_ft_sfnt.WOFF_MAX_DECOMPRESSED_SIZE = None

TTCF = b"ttcf"
TTC_VERSION_1 = 0x00010000
TTC_VERSION_2 = 0x00020000


# --------------------------------------------------------------------- codecs

def encode_255_u16(value):
    if value < 253:
        return struct.pack(">B", value)
    if value < 506:
        return struct.pack(">BB", 255, value - 253)
    if value < 762:
        return struct.pack(">BB", 254, value - 506)
    return struct.pack(">BH", 253, value)


def encode_256_u_base128(value):
    if not 0 <= value <= 0x3FFFFFFF:
        raise ValueError("256UIntBase128 out of range: %d" % value)
    groups = []
    while True:
        groups.append(value & 0x7F)
        value >>= 7
        if value == 0:
            break
    groups.reverse()
    out = bytearray()
    for i, group in enumerate(groups):
        if i != len(groups) - 1:
            group |= 0x80
        out.append(group)
    return bytes(out)


# --------------------------------------------- single-font transform extraction

def single_font_table_payloads(
    font, transform_hmtx=False, transform_glyf=True
):
    """Compile one TTFont to WOFF2 and return its table payloads.

    Returns a list of (tag, orig_length, stream_bytes, transform_version)
    tuples in WOFF2 directory order.  ``stream_bytes`` is exactly what the
    table contributes to the Brotli payload (empty bytes for a transformed
    loca), and ``orig_length`` is the size of the reconstructed SFNT table.

    The supplied font is never mutated: a deep copy is compressed instead.
    When ``transform_glyf`` is False, glyf/loca use the null transform
    (version 3); every other table always goes through fontTools' normal
    save path, so fields such as hhea.numberOfHMetrics are normalised just
    like in a real WOFF2 encoder.
    """
    import copy

    buffer = io.BytesIO()
    transformed_tables = set()
    if transform_glyf:
        transformed_tables.update({"glyf", "loca"})
    if transform_hmtx:
        transformed_tables.add("hmtx")
    flavor_data = WOFF2FlavorData(transformedTables=transformed_tables)
    working = copy.deepcopy(font)
    working.flavor = "woff2"
    working.flavorData = flavor_data
    working.save(buffer, reorderTables=True)

    buffer.seek(0)
    reader = WOFF2Reader(buffer)
    payloads = []
    for tag, entry in reader.tables.items():
        stream_bytes = entry.loadData(reader.transformBuffer)
        payloads.append(
            (
                tag,
                entry.origLength,
                bytes(stream_bytes),
                entry.transformVersion,
            )
        )
    return payloads


def null_transform_payloads(font):
    """Return table payloads with every transform disabled.

    Routed through the real WOFF2 writer so all tables are fully compiled.
    """
    return single_font_table_payloads(
        font, transform_hmtx=False, transform_glyf=False
    )


# ------------------------------------------------------------ global directory

class _GlobalEntry:
    def __init__(self, tag, orig_length, data, transform_version):
        self.tag = tag
        self.orig_length = orig_length
        self.data = data  # bytes placed in the Brotli stream
        self.transform_version = transform_version

    @property
    def transformed(self):
        if self.tag in ("glyf", "loca"):
            return self.transform_version != 3
        return self.transform_version != 0

    def directory_bytes(self):
        known = (
            woff2KnownTags.index(self.tag)
            if self.tag in woff2KnownTags
            else woff2UnknownTagIndex
        )
        flags = (self.transform_version << 6) | known
        out = bytearray([flags])
        if known == woff2UnknownTagIndex:
            out += self.tag.encode("latin-1")
        out += packBase128(self.orig_length)
        if self.transformed:
            # The second Base128 value is the *transformed* length: the
            # amount of data the entry occupies in the Brotli stream.  A
            # transformed loca always contributes zero bytes.
            out += packBase128(len(self.data))
        return bytes(out)


# --------------------------------------------------------------- main encoder

def build_woff2_collection(
    fonts,
    transform_hmtx_flags=None,
    ttc_version=TTC_VERSION_1,
    force_untransformed_glyf=False,
    extra_bytes=b"",
    override_length=None,
    override_total_compressed=None,
    override_num_tables=None,
    brotli_quality=11,
):
    """Build an in-memory WOFF2 collection from TTFont objects.

    ``brotli_quality`` only changes the test fixture's compression effort;
    the production unpacker reads any legal Brotli stream regardless of the
    quality it was produced with.
    """
    if transform_hmtx_flags is None:
        transform_hmtx_flags = [False] * len(fonts)

    # Vendor/private tables are always pass-through (null transform) and can
    # be very large.  Strip them before the (deep-copying) single-font WOFF2
    # round-trip so we never copy/compress megabytes of opaque bytes per face;
    # their payloads are spliced back in directly afterwards.
    large_tag_threshold = 256 * 1024
    face_payloads = []
    for font_index, (font, want_hmtx) in enumerate(
        zip(fonts, transform_hmtx_flags)
    ):
        large_blobs = []
        large_tags = set()
        for tag in list(font.tables.keys()):
            table = font[tag]
            if hasattr(table, "data") and len(table.data) > large_tag_threshold:
                large_blobs.append((tag, bytes(table.data)))
                large_tags.add(tag)
        slim_font = font
        if large_tags:
            import copy

            slim_font = copy.deepcopy(font)
            for tag in large_tags:
                del slim_font[tag]

        if force_untransformed_glyf:
            payloads = null_transform_payloads(slim_font)
        else:
            payloads = single_font_table_payloads(
                slim_font, transform_hmtx=want_hmtx
            )
        # Re-insert the large pass-through tables in sorted tag order.
        for tag, blob in large_blobs:
            payloads.append((tag, len(blob), blob, 0))
        payloads.sort(key=lambda item: item[0])
        face_payloads.append(payloads)

    # Merge identical (tag, version, stream bytes) payloads into global entries.
    global_entries = []
    payload_key_to_index = {}
    per_face_indices = []
    for payloads in face_payloads:
        indices = []
        for tag, orig_length, stream_data, version in payloads:
            key = (tag, version, stream_data, orig_length)
            if key not in payload_key_to_index:
                payload_key_to_index[key] = len(global_entries)
                global_entries.append(
                    _GlobalEntry(tag, orig_length, stream_data, version)
                )
            indices.append(payload_key_to_index[key])
        per_face_indices.append(indices)

    prefix = bytearray()
    prefix += struct.pack(">L", ttc_version)
    prefix += encode_255_u16(len(fonts))
    for indices in per_face_indices:
        prefix += encode_255_u16(len(indices))
        for index in indices:
            prefix += encode_256_u_base128(index)
    for entry in global_entries:
        prefix += entry.directory_bytes()

    payload = b"".join(entry.data for entry in global_entries)
    compressed = brotli.compress(
        payload, mode=brotli.MODE_FONT, quality=brotli_quality
    )

    num_tables = (
        override_num_tables if override_num_tables is not None else len(global_entries)
    )
    total_sfnt_size = sum(
        (entry.orig_length + 3) & ~3 for entry in global_entries
    )
    total_length = 48 + len(prefix) + len(compressed) + len(extra_bytes)

    header = struct.pack(
        ">4s4sLHHLLHHLLLLL",
        b"wOF2",
        TTCF,
        override_length if override_length is not None else total_length,
        num_tables,
        0,
        total_sfnt_size,
        override_total_compressed
        if override_total_compressed is not None
        else len(compressed),
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    )
    return bytes(header) + bytes(prefix) + compressed + extra_bytes


def build_reference_ttc_bytes(fonts):
    """Build a conventional in-memory TTC 1.0 from the same TTFont objects."""
    from fontTools.ttLib import TTCollection

    collection = TTCollection()
    collection.fonts = list(fonts)
    buffer = io.BytesIO()
    collection.save(buffer)
    return buffer.getvalue()


# ---------------------------------------------------------- corruption helpers

def split_collection(blob):
    """Split a built collection into (header_bytes, prefix_bytes, compressed).

    The split point is derived from the header's totalCompressedSize.
    WOFF2 header layout: totalCompressedSize is the uint32 at offset 20.
    """
    (total_compressed,) = struct.unpack(">L", blob[20:24])
    compressed_start = len(blob) - total_compressed
    return blob[:48], blob[48:compressed_start], blob[compressed_start:]


def with_recompressed_payload(prefix, payload):
    compressed = brotli.compress(payload, mode=brotli.MODE_FONT)
    return compressed


def corrupt_truncated_brotli(blob):
    """Keep the directory intact but cut the Brotli block in half."""
    header, prefix, compressed = split_collection(blob)
    cut = compressed[: len(compressed) // 2]
    header = bytearray(header)
    struct.pack_into(">L", header, 20, len(cut))  # totalCompressedSize
    total_length = 48 + len(prefix) + len(cut)
    struct.pack_into(">L", header, 8, total_length)  # length
    return bytes(header) + prefix + cut


def corrupt_garbage_brotli(blob):
    """Replace the start of the Brotli block with invalid bytes."""
    _, _, compressed = split_collection(blob)
    cut_point = len(blob) - len(compressed)
    data = bytearray(blob)
    for i in range(cut_point, min(cut_point + 32, len(data))):
        data[i] = 0xFF
    return bytes(data)


def corrupt_unpaired_glyf_loca(blob):
    """Rewrite face 0's font index so its loca index duplicates its glyf.

    The face then lists 'glyf' twice and no longer contains 'loca', which
    the unpacker must reject as an unpaired outline/location combination.
    Only works for the small fixtures whose indices are single-byte
    256UIntBase128 values (< 64).
    """
    data = bytearray(blob)
    num_fonts = data[52]
    pos = 53
    face_counts = []
    for _ in range(num_fonts):
        count = data[pos]
        face_counts.append(count)
        pos += 1 + count
    # pos now points at the global directory; the font index precedes it.
    # Face 0 index starts at 54.
    face0_start = 54
    face0_count = face_counts[0]
    # Locate the loca position inside face 0: find global index whose entry
    # tag is loca by scanning the global directory is overkill; the standard
    # fixture orders tables alphabetically with glyf before loca.
    glyf_idx = None
    loca_idx = None
    for offset in range(face0_count):
        candidate = data[face0_start + offset]
        # Resolve the tag via the global directory lazily in the caller is
        # complex; instead identify indices by relative order (glyf<loca).
    # Simpler robust approach: parse the global directory to map index->tag.
    index_to_tag = _map_global_indices(blob, pos)
    for offset in range(face0_count):
        global_index = data[face0_start + offset]
        if index_to_tag.get(global_index) == "glyf":
            glyf_idx = global_index
        if index_to_tag.get(global_index) == "loca":
            loca_idx = global_index
    if glyf_idx is None or loca_idx is None or glyf_idx >= 64 or loca_idx >= 64:
        return None
    loca_pos = face0_start + _position_of_index(data, face0_start, face0_count, loca_idx)
    data[loca_pos] = glyf_idx
    return bytes(data)


def _position_of_index(data, start, count, target):
    for offset in range(count):
        if data[start + offset] == target:
            return offset
    raise ValueError("index not found")


def _map_global_indices(blob, directory_start):
    from fontTools.ttLib.woff2 import WOFF2DirectoryEntry

    stream = io.BytesIO(blob)
    stream.seek(directory_start)
    (num_tables,) = struct.unpack(">H", blob[12:14])
    mapping = {}
    for index in range(num_tables):
        entry = WOFF2DirectoryEntry()
        entry.fromFile(stream)
        mapping[index] = entry.tag
    return mapping


def corrupt_truncated_transform_stream(blob, tag="glyf"):
    """Shrink one transformed table's payload inside the Brotli stream.

    The table directory still advertises the original transformed length, so
    after decoding the entry reads past its data (or runs into the following
    table), which the unpacker must reject rather than silently misparse.
    """
    header, prefix, compressed = split_collection(blob)
    payload = brotli.decompress(compressed)

    from fontTools.ttLib.woff2 import WOFF2DirectoryEntry

    (num_tables,) = struct.unpack(">H", blob[12:14])
    # Locate the global directory start by re-walking the font index.
    num_fonts = blob[52]
    pos = 53
    for _ in range(num_fonts):
        count = blob[pos]
        pos += 1 + count
    directory_start = pos

    stream = io.BytesIO(blob)
    stream.seek(directory_start)
    offset = 0
    target = None
    for _ in range(num_tables):
        entry = WOFF2DirectoryEntry()
        entry.fromFile(stream)
        if entry.tag == tag and entry.transformed:
            target = (offset, entry.length, entry.origLength)
            break
        offset += entry.length
    if target is None:
        return None
    start, length, _orig = target
    if length <= 4:
        return None
    # Drop half of that table's bytes and recompress the damaged payload.
    damaged = payload[: start + length // 2] + payload[start + length :]
    new_compressed = brotli.compress(damaged, mode=brotli.MODE_FONT, quality=0)
    new_header = bytearray(header)
    struct.pack_into(">L", new_header, 20, len(new_compressed))
    total_length = 48 + len(prefix) + len(new_compressed)
    struct.pack_into(">L", new_header, 8, total_length)
    return bytes(new_header) + prefix + new_compressed


def corrupt_invalid_transform_version(blob):
    """Set an undefined transform version (2) on the glyf directory entry."""
    num_fonts = blob[52]
    pos = 53
    for _ in range(num_fonts):
        count = blob[pos]
        pos += 1 + count
    data = bytearray(blob)
    # Find the first glyf known-tag flag (index 10) in the global directory.
    scan = pos
    while scan < len(data):
        if data[scan] & 0x3F == 10:
            data[scan] = (2 << 6) | 10  # transform version 2 is undefined
            return bytes(data)
        scan += 1
    return None
