"""Reconstruction of transformed WOFF2 tables (glyf, loca, hmtx).

The collection container may reference the same global table directory entry
from several faces.  Two distinct sharing patterns must be supported:

* a *pass-through* entry (null transform) is verbatim table data and can be
  shared by every face that references it without any interpretation;
* a *transformed* entry only becomes a real table once the WOFF2
  preprocessing transform is undone.  ``glyf`` and ``loca`` transforms are
  self-contained, so the reconstructed bytes are identical for every
  referencing face; ``hmtx`` reconstruction additionally depends on the
  face's own ``glyf`` bounding boxes, ``hhea`` and ``maxp`` tables, so it is
  always rebuilt in the context of the referencing face.

The latter point matters: two faces may carry byte-identical transformed
``hmtx`` data but different ``glyf`` tables, in which case the reconstructed
left side bearings differ.  Reconstructing per face guarantees each face
keeps its own bearings.
"""

import struct

from fontTools.ttLib import TTFont, TTLibError, getTableClass
from fontTools.ttLib.woff2 import (
    WOFF2GlyfTable,
    WOFF2HmtxTable,
    WOFF2LocaTable,
)

from .errors import WOFF2CollectionError

_GLYF = "glyf"
_LOCA = "loca"
_HMTX = "hmtx"

# Exceptions raised by fontTools/struct/array when transform data is cut
# short or internally inconsistent.  They all indicate malformed input.
_TRUNCATION_ERRORS = (AssertionError, IndexError, KeyError, struct.error, EOFError, ValueError)


class TableReconstructor:
    """Builds standard SFNT table bytes for one face at a time."""

    def __init__(self, header, spool):
        self.header = header
        self.spool = spool
        # glyf/loca transforms are self-contained: the reconstructed bytes
        # depend only on the global entry, so they are cached by global
        # index and shared across referencing faces.
        self._glyf_cache = {}
        self._loca_cache = {}

    def close(self):
        self._glyf_cache.clear()
        self._loca_cache.clear()

    # ------------------------------------------------------------ raw access

    def read_spool_bytes(self, entry):
        """Read one entry's transform/pass-through bytes from the spool."""
        length = entry.spool_length
        if length == 0:
            return b""
        self.spool.seek(entry.spool_offset)
        data = self.spool.read(length)
        if len(data) != length:
            raise WOFF2CollectionError(
                "table '%s' (entry %d) is truncated inside the Brotli "
                "payload: expected %d bytes, found %d"
                % (entry.tag, entry.global_index, length, len(data))
            )
        return data

    def stream_spool_entry(self, entry, outfile, chunk_size=1 << 20):
        """Copy a (potentially large) pass-through entry straight to output."""
        self.spool.seek(entry.spool_offset)
        remaining = entry.spool_length
        while remaining > 0:
            chunk = self.spool.read(min(chunk_size, remaining))
            if not chunk:
                raise WOFF2CollectionError(
                    "table '%s' (entry %d) is truncated inside the Brotli "
                    "payload: %d bytes missing"
                    % (entry.tag, entry.global_index, remaining)
                )
            outfile.write(chunk)
            remaining -= len(chunk)

    # --------------------------------------------------------- per-face build

    def face_entries(self, font_number):
        return [
            self.header.entry(i)
            for i in self.header.font_table_indices[font_number]
        ]

    def build_face(self, font_number):
        """Reconstruct every transformed table of one face.

        Returns a tuple ``(blobs, pass_through)`` where ``blobs`` maps a tag
        to fully reconstructed table bytes (glyf/loca/hmtx), and
        ``pass_through`` maps a tag to its spool directory entry for later
        streaming.  All intermediate font objects are released before this
        returns, so only small reconstructed blobs remain resident.
        """
        entries = self.face_entries(font_number)
        by_tag = {entry.tag: entry for entry in entries}

        blobs = {}
        pass_through = {}
        for entry in entries:
            if not entry.transformed:
                self.header.spool_slice_bounds(entry)
                pass_through[entry.tag] = entry
                continue
            if entry.tag == _GLYF:
                blobs[_GLYF] = self._glyf(font_number, entry)
            elif entry.tag == _LOCA:
                blobs[_LOCA] = self._loca(font_number, entry, by_tag)
            elif entry.tag == _HMTX:
                blobs[_HMTX] = self._hmtx(font_number, entry, entries, by_tag)
            else:  # container validation rejects unknown transforms
                raise WOFF2CollectionError(
                    "unknown transform for table '%s' (entry %d)"
                    % (entry.tag, entry.global_index)
                )
        return blobs, pass_through

    # ------------------------------------------------------------- helpers

    @staticmethod
    def _shell():
        # Same empty-font scaffold fontTools' own WOFF2Reader uses.
        return TTFont(recalcBBoxes=False, recalcTimestamp=False)

    def _decompile_pass_through(self, shell, tag, entries):
        for entry in entries:
            if entry.tag != tag:
                continue
            if entry.transformed:
                raise WOFF2CollectionError(
                    "expected an untransformed '%s' table" % tag
                )
            table = getTableClass(tag)(tag)
            try:
                table.decompile(self.read_spool_bytes(entry), shell)
            except TTLibError as exc:
                raise WOFF2CollectionError(
                    "failed to parse '%s' table: %s" % (tag, exc)
                ) from exc
            except _TRUNCATION_ERRORS as exc:
                raise WOFF2CollectionError(
                    "truncated or malformed '%s' table (%s)"
                    % (tag, type(exc).__name__)
                ) from exc
            shell.tables[tag] = table
            return table
        raise WOFF2CollectionError(
            "face is missing the required '%s' table" % tag
        )

    # ------------------------------------------------------------- glyf/loca

    def _glyf(self, font_number, entry):
        cached = self._glyf_cache.get(entry.global_index)
        if cached is not None:
            return cached

        raw = self.read_spool_bytes(entry)
        shell = self._shell()
        glyf_table = WOFF2GlyfTable()
        shell.tables[_LOCA] = WOFF2LocaTable()
        shell.tables[_GLYF] = glyf_table
        try:
            glyf_table.reconstruct(raw, shell)
            glyf_bytes = glyf_table.compile(shell)
            loca_bytes = shell[_LOCA].compile(shell)
        except TTLibError as exc:
            raise WOFF2CollectionError(
                "font %d: malformed transformed 'glyf' data: %s"
                % (font_number, exc)
            ) from exc
        except _TRUNCATION_ERRORS as exc:
            raise WOFF2CollectionError(
                "font %d: truncated or malformed transformed 'glyf' data "
                "(%s)" % (font_number, type(exc).__name__)
            ) from exc

        self._glyf_cache[entry.global_index] = glyf_bytes
        # The loca produced by this glyf build belongs to the face's loca
        # entry; cache it under that index as well when we can identify it.
        self._remember_loca_for_glyf(font_number, entry, loca_bytes)
        return glyf_bytes

    def _remember_loca_for_glyf(self, font_number, glyf_entry, loca_bytes):
        for global_index in self.header.font_table_indices[font_number]:
            entry = self.header.entry(global_index)
            if entry.tag == _LOCA:
                self._store_loca(font_number, entry, loca_bytes)
                return

    def _store_loca(self, font_number, entry, loca_bytes):
        if len(loca_bytes) != entry.orig_length:
            raise WOFF2CollectionError(
                "font %d: reconstructed 'loca' table does not match the "
                "original size: expected %d, found %d"
                % (font_number, entry.orig_length, len(loca_bytes))
            )
        self._loca_cache[entry.global_index] = loca_bytes

    def _loca(self, font_number, entry, by_tag):
        cached = self._loca_cache.get(entry.global_index)
        if cached is not None:
            return cached
        # Force the glyf build, which derives and caches the matching loca.
        glyf_entry = by_tag.get(_GLYF)
        if glyf_entry is None:
            raise WOFF2CollectionError(
                "font %d: 'loca' has no matching 'glyf' table" % font_number
            )
        self._glyf(font_number, glyf_entry)
        cached = self._loca_cache.get(entry.global_index)
        if cached is None:
            raise WOFF2CollectionError(
                "font %d: failed to reconstruct 'loca'" % font_number
            )
        return cached

    # --------------------------------------------------------------- hmtx

    def _hmtx(self, font_number, entry, entries, by_tag):
        raw = self.read_spool_bytes(entry)
        shell = self._shell()
        glyf_entry = by_tag[_GLYF]
        loca_entry = by_tag[_LOCA]

        # hmtx reconstruction needs glyf (xMin of every glyph), hhea
        # (numberOfHMetrics) and maxp (numGlyphs).
        self._decompile_pass_through(shell, "maxp", entries)
        self._decompile_pass_through(shell, "hhea", entries)

        if glyf_entry.transformed:
            # Rebuild the standard glyf/loca bytes, then decompile them into
            # the shell exactly like an ordinary SFNT reader would.
            glyf_bytes = self._glyf(font_number, glyf_entry)
            loca_bytes = self._loca(font_number, loca_entry, by_tag)
            self._decompile_pass_through(shell, "head", entries)
            loca_table = getTableClass(_LOCA)(_LOCA)
            loca_table.decompile(loca_bytes, shell)
            shell.tables[_LOCA] = loca_table
            glyf_table = getTableClass(_GLYF)(_GLYF)
            glyf_table.decompile(glyf_bytes, shell)
            shell.tables[_GLYF] = glyf_table
        else:
            # Null-transform pair: feed the original glyf/loca bytes through
            # the normal table decompilers.
            self._decompile_pass_through(shell, "head", entries)
            self._decompile_pass_through(shell, _LOCA, entries)
            self._decompile_pass_through(shell, _GLYF, entries)

        hmtx_table = WOFF2HmtxTable()
        try:
            hmtx_table.reconstruct(raw, shell)
            hmtx_bytes = hmtx_table.compile(shell)
        except TTLibError as exc:
            raise WOFF2CollectionError(
                "font %d: malformed transformed 'hmtx' data: %s"
                % (font_number, exc)
            ) from exc
        except _TRUNCATION_ERRORS as exc:
            raise WOFF2CollectionError(
                "font %d: truncated or malformed transformed 'hmtx' data "
                "(%s)" % (font_number, type(exc).__name__)
            ) from exc
        return hmtx_bytes
