"""Public, re-entrant entry point for WOFF2 collection -> TTC conversion.

The whole pipeline is deliberately free of module-level mutable state, so the
entry point can be invoked repeatedly from the same Python process.  Each call
gets its own spool file, parser, reconstructor and temporary output file, and
all scratch resources are released before the call returns.

Failure semantics
-----------------
Every error is reported as :class:`WOFF2CollectionError`.  The destination
path is only touched once the complete TTC has been written to a temporary
file in the same directory: the temp file is then atomically renamed over the
target.  On any failure the temporary file is removed and a pre-existing
target keeps its original bytes.
"""

import os
import tempfile

from .brotli_backend import decompress_file
from .container import WOFF2CollectionHeader
from .errors import WOFF2CollectionError
from .reconstruct import TableReconstructor
from .ttc_writer import TTCWriter

# Suffix kept short so long destination paths do not exceed filesystem limits.
_TEMP_SUFFIX = ".tmp-woff2ttc"

# Lazily cached mode that a plain open(..., "wb") would yield under umask.
_default_file_mode_cache = None


def _default_file_mode():
    """Mode a plain open(..., "wb") would produce under the current umask.

    The umask is read once and cached: ``os.umask`` both sets and returns
    the process mask, so reading it has a brief global effect and doing it
    on every call would needlessly repeat that (and matter only in a
    multi-threaded process).
    """
    global _default_file_mode_cache
    if _default_file_mode_cache is None:
        mask = os.umask(0)
        os.umask(mask)
        _default_file_mode_cache = 0o666 & ~mask
    return _default_file_mode_cache


def unpack_woff2_collection(input_path, output_path):
    """Convert a WOFF2 font collection into a standard TTC 1.0 file.

    Args:
        input_path: path to a legal WOFF2 collection (``sfntVersion`` is
            ``"ttcf"``) containing static TrueType faces.
        output_path: destination path for the generated TTC.  Any existing
            file at this path is replaced atomically and left untouched if
            the conversion fails.

    Raises:
        WOFF2CollectionError: the container, its indices, the Brotli stream
            or any transformed table is invalid, or an I/O error occurred.
    """
    input_path = os.fspath(input_path)
    output_path = os.fspath(output_path)

    spool = None
    temp_output = None
    input_file = None
    try:
        try:
            input_file = open(input_path, "rb")
        except OSError as exc:
            raise WOFF2CollectionError(
                "cannot open input file %r: %s" % (input_path, exc)
            ) from exc

        # Stage 1: parse and fully validate the container layout.  Nothing
        # has been written near the destination yet.
        try:
            header = WOFF2CollectionHeader(input_file)
        except WOFF2CollectionError:
            raise
        except Exception as exc:
            raise WOFF2CollectionError(
                "failed to parse WOFF2 collection header: %s" % exc
            ) from exc

        # Stage 2: stream the Brotli payload into a disk-backed spool so the
        # potentially huge vendor tables never accumulate in memory.  The
        # decoder verifies the end-of-stream marker and the exact output
        # size advertised by the table directory.
        spool = tempfile.TemporaryFile(prefix="woff2ttc-spool-")
        try:
            input_file.seek(header.compressed_offset)
            decompress_file(
                input_file,
                header.totalCompressedSize,
                spool,
                header.total_uncompressed_size,
            )
            spool.flush()
        except WOFF2CollectionError:
            raise
        except Exception as exc:
            raise WOFF2CollectionError(
                "Brotli decoding failed: %s" % exc
            ) from exc

        # Stage 3: reconstruct transformed tables one face at a time.  Only
        # small reconstructed blobs stay resident; pass-through tables keep
        # pointing at the spool.
        reconstructor = TableReconstructor(header, spool)
        face_data = []
        try:
            for font_number in range(header.num_fonts):
                blobs, pass_through = reconstructor.build_face(font_number)
                face_data.append((blobs, pass_through))
        except WOFF2CollectionError:
            raise
        except Exception as exc:
            raise WOFF2CollectionError(
                "table reconstruction failed: %s" % exc
            ) from exc
        finally:
            reconstructor.close()

        # Stage 4: write the TTC to a sibling temp file and atomically swap
        # it into place only after the full output is on disk.
        output_dir = os.path.dirname(os.path.abspath(output_path)) or "."
        try:
            fd, temp_output = tempfile.mkstemp(
                dir=output_dir, suffix=_TEMP_SUFFIX
            )
            # mkstemp creates the file with mode 0600; normalise it to the
            # mode a plain open(..., "wb") would yield, preserving an
            # existing target's mode when one is present.
            try:
                target_mode = os.stat(output_path).st_mode & 0o7777
            except OSError:
                target_mode = _default_file_mode()
            os.fchmod(fd, target_mode)
            with os.fdopen(fd, "wb") as out:
                TTCWriter(header, reconstructor).write(
                    out, face_data, spool
                )
                out.flush()
                os.fsync(out.fileno())
            os.replace(temp_output, output_path)
            temp_output = None
        except WOFF2CollectionError:
            raise
        except OSError as exc:
            raise WOFF2CollectionError(
                "failed to write output TTC: %s" % exc
            ) from exc
        except Exception as exc:
            raise WOFF2CollectionError(
                "TTC assembly failed: %s" % exc
            ) from exc

    finally:
        if spool is not None:
            try:
                spool.close()
            except Exception:
                pass
        if temp_output is not None:
            try:
                os.unlink(temp_output)
            except OSError:
                pass
        if input_file is not None:
            try:
                input_file.close()
            except Exception:
                pass
