"""Correctness, robustness and atomicity tests for the WOFF2 collection unpacker.

Run with::

    python3 -I tests/run_tests.py
"""

import io
import os
import shutil
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fontTools.ttLib import TTCollection, TTFont, TTLibError  # noqa: E402

from woff2_ttc import WOFF2CollectionError, unpack_woff2_collection  # noqa: E402
from tests import font_factory, woff2_fixtures  # noqa: E402


def _write(path, data):
    with open(path, "wb") as handle:
        handle.write(data)


def _unpack(tmpdir, blob, name="in.woff2", out="out.ttc"):
    in_path = os.path.join(tmpdir, name)
    out_path = os.path.join(tmpdir, out)
    _write(in_path, blob)
    unpack_woff2_collection(in_path, out_path)
    return out_path


def _open_collection(path):
    # Fully decompile so table objects always reflect the on-disk bytes.
    return TTCollection(path, lazy=False)


def _table_bytes(font, tag):
    return font.reader[tag] if hasattr(font.reader, "__getitem__") else None


class UnpackCorrectnessTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="woff2ttc-test-")

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_basic_two_face_collection_roundtrip(self):
        fonts = font_factory.build_face_pair()
        blob = woff2_fixtures.build_woff2_collection(fonts)
        out_path = _unpack(self.tmpdir, blob)

        collection = _open_collection(out_path)
        self.assertEqual(len(collection), 2)
        # Face order preserved.
        self.assertEqual(
            collection[0]["name"].getDebugName(1), "FixtureAlpha"
        )
        self.assertEqual(
            collection[1]["name"].getDebugName(1), "FixtureBeta"
        )

        for index, original in enumerate(fonts):
            face = collection[index]
            self._assert_face_matches(face, original, face_index=index)

    def test_face_count_order_names_cmap(self):
        fonts = [
            font_factory.build_face("Family%02d" % i) for i in range(5)
        ]
        blob = woff2_fixtures.build_woff2_collection(fonts)
        out_path = _unpack(self.tmpdir, blob)

        collection = _open_collection(out_path)
        self.assertEqual(len(collection), 5)
        for i, original in enumerate(fonts):
            face = collection[i]
            self.assertEqual(
                face["name"].getDebugName(1), "Family%02d" % i
            )
            self.assertEqual(
                face.getBestCmap(), original.getBestCmap()
            )
            self.assertEqual(
                face.getGlyphOrder(), original.getGlyphOrder()
            )

    def test_outlines_and_metrics_match(self):
        fonts = font_factory.build_face_pair()
        blob = woff2_fixtures.build_woff2_collection(fonts)
        out_path = _unpack(self.tmpdir, blob)
        collection = _open_collection(out_path)

        for face, original in zip(collection.fonts, fonts):
            for glyph_name in original.getGlyphOrder():
                expected_glyph = original["glyf"][glyph_name]
                actual_glyph = face["glyf"][glyph_name]
                self.assertEqual(
                    actual_glyph.numberOfContours,
                    expected_glyph.numberOfContours,
                )
                if expected_glyph.numberOfContours > 0:
                    self.assertEqual(
                        list(actual_glyph.coordinates),
                        list(expected_glyph.coordinates),
                    )
                    self.assertEqual(
                        list(actual_glyph.flags), list(expected_glyph.flags)
                    )
                self.assertEqual(
                    face["hmtx"][glyph_name], original["hmtx"][glyph_name]
                )

    def test_hmtx_transform_per_face_bearings(self):
        # Both faces request the hmtx transform; bearings must still match
        # each original face even though the transformed streams may share
        # structure.
        fonts = font_factory.build_face_pair()
        blob = woff2_fixtures.build_woff2_collection(
            fonts, transform_hmtx_flags=[True, True]
        )
        out_path = _unpack(self.tmpdir, blob)
        collection = _open_collection(out_path)
        for face, original in zip(collection.fonts, fonts):
            for glyph_name in original.getGlyphOrder():
                self.assertEqual(
                    face["hmtx"][glyph_name], original["hmtx"][glyph_name]
                )

    def test_identical_hmtx_transform_bytes_distinct_bearings(self):
        # Two faces with identical advances but different bearings.  Because
        # every lsb equals the glyph xMin, the WOFF2 hmtx transform drops the
        # bearing arrays, yielding byte-identical transformed hmtx streams;
        # reconstruction must still recover each face's own bearings from
        # its own glyf bounding boxes.
        lsb_a, lsb_b = 15, 45
        font_a = font_factory.build_derived_bearing_face("DupMetricA", lsb_a)
        font_b = font_factory.build_derived_bearing_face("DupMetricB", lsb_b)

        # Prove the fixture really produces identical transformed streams.
        payloads_a = woff2_fixtures.single_font_table_payloads(
            font_a, transform_hmtx=True
        )
        payloads_b = woff2_fixtures.single_font_table_payloads(
            font_b, transform_hmtx=True
        )
        stream_a = [p for p in payloads_a if p[0] == "hmtx"][0][2]
        stream_b = [p for p in payloads_b if p[0] == "hmtx"][0][2]
        self.assertEqual(stream_a, stream_b)

        blob = woff2_fixtures.build_woff2_collection(
            [font_a, font_b], transform_hmtx_flags=[True, True]
        )
        out_path = _unpack(self.tmpdir, blob)
        collection = _open_collection(out_path)

        for face, expected_lsb in (
            (collection[0], lsb_a),
            (collection[1], lsb_b),
        ):
            for glyph_name in font_a.getGlyphOrder():
                if glyph_name == ".notdef":
                    continue
                advance, bearing = face["hmtx"][glyph_name]
                self.assertEqual(bearing, expected_lsb)
                # Advance widths are shared and must remain intact.
                self.assertGreater(advance, 0)

    def test_vendor_table_preserved_byte_for_byte(self):
        size = 4096
        fonts = font_factory.build_face_pair(vendor_size=size)
        blob = woff2_fixtures.build_woff2_collection(fonts)
        out_path = _unpack(self.tmpdir, blob)

        collection = _open_collection(out_path)
        for face, original in zip(collection.fonts, fonts):
            actual = face.reader["ZZZZ"]
            expected = original["ZZZZ"].compile(original)
            self.assertEqual(actual, expected)
            self.assertEqual(len(actual), size)

    def test_shared_table_single_physical_block(self):
        # Identical vendor content on both faces must occupy one block in
        # the output TTC (same directory offset).
        payload = b"SHARED-PRIVATE-DATA" * 20
        fonts = [
            font_factory.build_face("SharedA", vendor_tag="PRIV", vendor_data=payload),
            font_factory.build_face("SharedB", vendor_tag="PRIV", vendor_data=payload),
        ]
        blob = woff2_fixtures.build_woff2_collection(fonts)
        out_path = _unpack(self.tmpdir, blob)

        with open(out_path, "rb") as handle:
            data = handle.read()
        offsets = []
        collection = _open_collection(out_path)
        for face in collection.fonts:
            entry = face.reader.tables["PRIV"]
            offsets.append(entry.offset)
        self.assertEqual(len(set(offsets)), 1)
        self.assertIn(payload, data)

    def test_shared_and_distinct_tables_coexist(self):
        # A three-face collection where one standard table is identical
        # across all faces (one shared physical block) while the
        # glyf/hmtx/name tables differ per face.  Every face must still
        # read its own outlines and metrics.
        common_extra = {"FEAT": b"COMMON-FEATURE-BLOB" * 8}
        fonts = [
            font_factory.build_face(
                "Mix%02d" % i, extra_shared_tables=dict(common_extra)
            )
            for i in range(3)
        ]
        blob = woff2_fixtures.build_woff2_collection(fonts)
        out_path = _unpack(self.tmpdir, blob)
        collection = _open_collection(out_path)

        self.assertEqual(len(collection), 3)
        feat_offsets = [
            face.reader.tables["FEAT"].offset for face in collection.fonts
        ]
        self.assertEqual(len(set(feat_offsets)), 1)
        for index, face in enumerate(collection.fonts):
            self.assertEqual(
                face["name"].getDebugName(1), "Mix%02d" % index
            )
            self.assertEqual(face.reader["FEAT"], common_extra["FEAT"])
            for glyph_name in fonts[index].getGlyphOrder():
                self.assertEqual(
                    face["hmtx"][glyph_name],
                    fonts[index]["hmtx"][glyph_name],
                )

    def test_collection_allows_same_tag_in_multiple_faces(self):
        fonts = font_factory.build_face_pair(vendor_size=128)
        blob = woff2_fixtures.build_woff2_collection(fonts)
        out_path = _unpack(self.tmpdir, blob)
        collection = _open_collection(out_path)
        self.assertEqual(
            collection[0].reader["ZZZZ"], fonts[0]["ZZZZ"].compile(fonts[0])
        )
        self.assertEqual(
            collection[1].reader["ZZZZ"], fonts[1]["ZZZZ"].compile(fonts[1])
        )

    def test_null_transform_glyf_loca_supported(self):
        fonts = font_factory.build_face_pair()
        blob = woff2_fixtures.build_woff2_collection(
            fonts, force_untransformed_glyf=True
        )
        out_path = _unpack(self.tmpdir, blob)
        collection = _open_collection(out_path)
        for index, (face, original) in enumerate(
            zip(collection.fonts, fonts)
        ):
            self._assert_face_matches(face, original, face_index=index)

    def test_ttc_header_is_version_1(self):
        fonts = font_factory.build_face_pair()
        blob = woff2_fixtures.build_woff2_collection(fonts)
        out_path = _unpack(self.tmpdir, blob)
        with open(out_path, "rb") as handle:
            header = handle.read(12)
        tag, version, num_fonts = struct.unpack(">4sLL", header)
        self.assertEqual(tag, b"ttcf")
        self.assertEqual(version, 0x00010000)
        self.assertEqual(num_fonts, 2)

    def test_output_directory_checksums_valid(self):
        fonts = font_factory.build_face_pair(vendor_size=1000)
        blob = woff2_fixtures.build_woff2_collection(fonts)
        out_path = _unpack(self.tmpdir, blob)
        # Strict mode (level 2) asserts on any mismatch instead of warning.
        collection = TTCollection(
            out_path, lazy=True, checkChecksums=2
        )
        for face in collection.fonts:
            face.ensureDecompiled()

    # Tables whose exact byte layout may legitimately be normalised by the
    # WOFF2 transform/recompile path; they are compared semantically instead.
    _SEMANTIC_TABLES = frozenset(
        ("glyf", "loca", "hmtx", "head", "hhea", "maxp")
    )

    def _reference_font(self, original, face_index):
        """Round-trip one reference face through fontTools' own TTC writer."""
        ref_path = os.path.join(
            self.tmpdir, "ref-%d-%d.ttc" % (id(original) & 0xFFFF, face_index)
        )
        ref_blob = woff2_fixtures.build_reference_ttc_bytes([original])
        with open(ref_path, "wb") as handle:
            handle.write(ref_blob)
        ref_font = TTFont(ref_path, fontNumber=0)
        # Snapshot everything the comparisons need, then release the file
        # handle so no lazy reader can observe a different file later.
        snapshot = {
            "tables": {
                tag: bytes(ref_font.reader[tag])
                for tag in ref_font.reader.tables
            },
            "numGlyphs": ref_font["maxp"].numGlyphs,
            "numberOfHMetrics": ref_font["hhea"].numberOfHMetrics,
            "hmtx": dict(ref_font["hmtx"].metrics),
            "glyf": {
                name: ref_font["glyf"][name]
                for name in ref_font.getGlyphOrder()
            },
            "glyphOrder": ref_font.getGlyphOrder(),
        }
        ref_font.close()
        return snapshot

    def _assert_face_matches(self, face, original, face_index=0):
        self.assertEqual(
            face.getGlyphOrder(), original.getGlyphOrder()
        )
        self.assertEqual(face.getBestCmap(), original.getBestCmap())

        ref = self._reference_font(original, face_index)

        # Untransformed tables (including every vendor/private tag) must
        # survive byte for byte, against fontTools' own reference output.
        for tag, expected in ref["tables"].items():
            if tag in self._SEMANTIC_TABLES:
                continue
            self.assertEqual(face.reader[tag], expected, tag)

        # Semantic checks for the transform-affected tables.  Compare
        # against the reference TTC, since fontTools normalises some fields
        # (e.g. hhea.numberOfHMetrics) during its own compile.
        self.assertEqual(face["maxp"].numGlyphs, ref["numGlyphs"])
        self.assertEqual(
            face["hhea"].numberOfHMetrics, ref["numberOfHMetrics"]
        )
        for glyph_name in ref["glyphOrder"]:
            self.assertEqual(
                face["hmtx"][glyph_name], ref["hmtx"][glyph_name]
            )
            expected_glyph = ref["glyf"][glyph_name]
            actual_glyph = face["glyf"][glyph_name]
            self.assertEqual(
                actual_glyph.numberOfContours,
                expected_glyph.numberOfContours,
            )
            if expected_glyph.numberOfContours > 0:
                self.assertEqual(
                    list(actual_glyph.coordinates),
                    list(expected_glyph.coordinates),
                )
                self.assertEqual(
                    list(actual_glyph.flags),
                    list(expected_glyph.flags),
                )


class ErrorHandlingTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="woff2ttc-err-")
        self.good_blob = woff2_fixtures.build_woff2_collection(
            font_factory.build_face_pair()
        )

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _expect_failure(self, blob, existing_target=b"ORIGINAL"):
        in_path = os.path.join(self.tmpdir, "bad.woff2")
        out_path = os.path.join(self.tmpdir, "target.ttc")
        _write(in_path, blob)
        _write(out_path, existing_target)
        with self.assertRaises(WOFF2CollectionError):
            unpack_woff2_collection(in_path, out_path)
        with open(out_path, "rb") as handle:
            self.assertEqual(handle.read(), existing_target)
        # No scratch files left behind.
        leftovers = [
            name for name in os.listdir(self.tmpdir)
            if name.endswith(".tmp-woff2ttc") or name.startswith("woff2ttc-spool-")
        ]
        self.assertEqual(leftovers, [])

    def test_bad_signature(self):
        self._expect_failure(b"XXXX" + self.good_blob[4:])

    def test_truncated_header(self):
        self._expect_failure(self.good_blob[:20])

    def test_truncated_collection_directory(self):
        # Cut the variable-length collection directory short.
        self._expect_failure(self.good_blob[:60])

    def test_reference_to_missing_table(self):
        # Flip a font index byte so it points past the global directory.
        blob = bytearray(self.good_blob)
        # Locate first 256UIntBase128 index after the fixed header+font count;
        # brute-force patch a plausible byte in the index region.
        patched = False
        for pos in range(52, min(90, len(blob))):
            saved = blob[pos]
            blob[pos] = 0x7F  # index 127, far beyond numTables
            try:
                self._expect_failure(bytes(blob))
                patched = True
                break
            except AssertionError:
                blob[pos] = saved
        self.assertTrue(patched, "could not inject an out-of-range index")

    def test_brotli_truncated(self):
        # Directory stays intact, the compressed block is cut and the header
        # sizes are made consistent so decoding reaches an unfinished stream.
        broken = woff2_fixtures.corrupt_truncated_brotli(self.good_blob)
        self._expect_failure(broken)

    def test_brotli_garbage(self):
        broken = woff2_fixtures.corrupt_garbage_brotli(self.good_blob)
        self._expect_failure(broken)

    def test_length_mismatch_rejected(self):
        blob = bytearray(self.good_blob)
        struct.pack_into(">L", blob, 8, len(blob) - 5)
        self._expect_failure(bytes(blob))

    def test_truncated_glyf_transform(self):
        # Rebuild a collection, then truncate the transformed glyf payload
        # inside the Brotli stream by shortening its directory length.
        fonts = font_factory.build_face_pair()
        good = woff2_fixtures.build_woff2_collection(fonts)
        # Locate the glyf directory entry's transform length and corrupt it
        # to demand more bytes than the stream provides.
        corrupted = self._corrupt_transform_length(good)
        if corrupted is not None:
            self._expect_failure(corrupted)

    def test_truncated_transform_stream_rejected(self):
        # Damage the actual transformed glyf bytes while the directory still
        # claims the original length: internal transform data is truncated.
        broken = woff2_fixtures.corrupt_truncated_transform_stream(
            self.good_blob, tag="glyf"
        )
        if broken is None:
            self.skipTest("fixture has no transformed glyf entry")
        self._expect_failure(broken)

    def test_invalid_transform_version_rejected(self):
        broken = woff2_fixtures.corrupt_invalid_transform_version(
            self.good_blob
        )
        if broken is None:
            self.skipTest("could not locate glyf directory entry")
        self._expect_failure(broken)

    def test_truncated_at_many_points(self):
        # Every prefix that cuts through the header/index/directory must be
        # rejected without touching the existing target.
        for cut in (10, 30, 48, 50, 53, 56, 60, 70):
            if cut >= len(self.good_blob):
                continue
            self._expect_failure(self.good_blob[:cut])

    def test_unpaired_glyf_loca_rejected(self):
        # Rewrite the face index so face 0 references glyf twice and has no
        # loca: the outline/location pairing check must reject the file.
        broken = woff2_fixtures.corrupt_unpaired_glyf_loca(self.good_blob)
        if broken is None:
            self.skipTest("fixture indices do not fit single-byte encoding")
        self._expect_failure(broken)

    def test_process_still_works_after_failure(self):
        good_in = os.path.join(self.tmpdir, "good.woff2")
        good_out = os.path.join(self.tmpdir, "good.ttc")
        _write(good_in, self.good_blob)

        bad_in = os.path.join(self.tmpdir, "bad.woff2")
        bad_out = os.path.join(self.tmpdir, "bad.ttc")
        _write(bad_in, b"not-a-font")
        for _ in range(3):
            with self.assertRaises(WOFF2CollectionError):
                unpack_woff2_collection(bad_in, bad_out)
            unpack_woff2_collection(good_in, good_out)
        collection = TTCollection(good_out)
        self.assertEqual(len(collection), 2)

    def test_repeated_calls_in_same_process_are_independent(self):
        # The entry point must keep no module-level state: many sequential
        # conversions in one process must all succeed and produce distinct,
        # complete outputs.
        paths = []
        for iteration in range(5):
            fonts = font_factory.build_face_pair(vendor_size=64)
            blob = woff2_fixtures.build_woff2_collection(fonts)
            in_path = os.path.join(self.tmpdir, "rep-%d.woff2" % iteration)
            out_path = os.path.join(self.tmpdir, "rep-%d.ttc" % iteration)
            _write(in_path, blob)
            unpack_woff2_collection(in_path, out_path)
            paths.append(out_path)
        self.assertEqual(len(set(paths)), 5)
        for out_path in paths:
            collection = TTCollection(out_path)
            self.assertEqual(len(collection), 2)
            for face in collection.fonts:
                self.assertEqual(len(face.reader["ZZZZ"]), 64)

    def test_no_scratch_files_left_in_output_directory(self):
        blob = self.good_blob
        in_path = os.path.join(self.tmpdir, "clean.woff2")
        out_path = os.path.join(self.tmpdir, "clean.ttc")
        _write(in_path, blob)
        before = set(os.listdir(self.tmpdir))
        unpack_woff2_collection(in_path, out_path)
        after = set(os.listdir(self.tmpdir))
        leftovers = (after - before) - {"clean.ttc"}
        self.assertEqual(
            leftovers, set(), "scratch files remain: %r" % leftovers
        )
        # No temp-output sibling with the internal suffix may remain.
        suffix_leftovers = [
            name for name in after if name.endswith(".tmp-woff2ttc")
        ]
        self.assertEqual(suffix_leftovers, [])
        # The spool lives in the system temp area; check it is gone too.
        tmp_root = tempfile.gettempdir()
        spool_leftovers = [
            name
            for name in os.listdir(tmp_root)
            if name.startswith("woff2ttc-spool-")
        ]
        self.assertEqual(spool_leftovers, [])

    def _corrupt_transform_length(self, blob):
        # Find a Base128 transform length inside the global directory and
        # inflate it; the spool bounds check then fails.
        data = bytearray(blob)
        # Search for the glyf known-tag flag (index 10) and alter the
        # following Base128 length fields.
        pos = 48
        while pos < len(data) - 4:
            if data[pos] & 0x3F == 10 and (data[pos] >> 6) in (0, 3):
                # Skip origLength Base128, then bump transform length if any.
                scan = pos + 1
                scan = self._skip_base128(data, scan)
                if (data[pos] >> 6) == 0 and scan < len(data):
                    data[scan] = max(data[scan], 0x7F)
                    return bytes(data)
            pos += 1
        return None

    @staticmethod
    def _skip_base128(data, pos):
        while pos < len(data):
            byte = data[pos]
            pos += 1
            if not (byte & 0x80):
                return pos
        return pos

    def _drop_loca_reference(self, blob):
        # Easiest reliable corruption: change the loca global index into a
        # reference to a different existing entry, producing an unpaired
        # face.  Locate the loca flag (known tag index 11).
        data = bytearray(blob)
        for pos in range(48, len(data) - 2):
            if data[pos] & 0x3F == 11:
                # The face index references global entry positions; patching
                # the directory is encoding-sensitive, so instead flip the
                # loca transform version to an invalid one (bits 6-7 = 1).
                data[pos] = data[pos] | 0x40
                data[pos] = data[pos] & 0xBF
                return bytes(data)
        return None


if __name__ == "__main__":
    unittest.main(verbosity=2)
