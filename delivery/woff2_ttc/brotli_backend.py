"""Brotli streaming front-end.

The unpacker must never hold the whole Brotli payload (or its fully
decompressed output) in memory: a representative collection carries ~176 MiB
of private table data.  This module hides the two available decoders behind a
single streaming interface:

* the ``brotli`` / ``brotlicffi`` Python extension, when importable;
* a :mod:`ctypes` binding to the system ``libbrotlidec`` shared library,
  which is the fallback used on machines where the extension is missing.

Only decoding is required, and the interface deliberately mirrors the small
subset of the Python binding that we rely on.
"""

import ctypes
import ctypes.util

from .errors import WOFF2CollectionError


class _StreamDecoder:
    """Incremental Brotli decoder with explicit end-of-stream validation."""

    def process(self, data):  # pragma: no cover - interface only
        """Feed up to a chunk of compressed input; return decoded bytes."""
        raise NotImplementedError

    @property
    def finished(self):  # pragma: no cover - interface only
        raise NotImplementedError


class _ExtensionDecoder(_StreamDecoder):
    def __init__(self, brotli_module):
        self._module = brotli_module
        self._decoder = brotli_module.Decompressor()
        self._finished = False

    def process(self, data):
        if self._finished:
            # The binding itself rejects extra data, but make the behaviour
            # explicit and backend-independent.
            raise WOFF2CollectionError(
                "Brotli stream contains trailing data after the end marker"
            )
        try:
            out = self._decoder.process(data)
        except Exception as exc:  # brotli.error / brotlicffi.Error
            raise WOFF2CollectionError(
                "Brotli decoding failed: %s" % exc
            ) from exc
        if self._decoder.is_finished():
            self._finished = True
        return out

    @property
    def finished(self):
        return self._finished


class _CtypesDecoder(_StreamDecoder):
    """ctypes wrapper around BrotliDecoderDecompressStream."""

    _RESULT_ERROR = 0
    _RESULT_SUCCESS = 1
    _RESULT_NEEDS_MORE_INPUT = 2
    _RESULT_NEEDS_MORE_OUTPUT = 3

    def __init__(self):
        lib = self._load_library()
        self._lib = lib

        create = lib.BrotliDecoderCreateInstance
        create.restype = ctypes.c_void_p
        create.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        state = create(None, None, None)
        if not state:
            raise WOFF2CollectionError(
                "failed to allocate a Brotli decoder state via libbrotlidec"
            )
        self._state = ctypes.c_void_p(state)
        self._finished = False
        self._trailing = False

        stream = lib.BrotliDecoderDecompressStream
        stream.restype = ctypes.c_int
        stream.argtypes = [
            ctypes.c_void_p,  # state
            ctypes.POINTER(ctypes.c_size_t),  # available_in
            ctypes.POINTER(ctypes.POINTER(ctypes.c_uint8)),  # next_in
            ctypes.POINTER(ctypes.c_size_t),  # available_out
            ctypes.POINTER(ctypes.POINTER(ctypes.c_uint8)),  # next_out
            ctypes.POINTER(ctypes.c_size_t),  # total_out
        ]
        self._stream = stream
        self._out_buf_size = 1 << 20
        self._out_buf = ctypes.create_string_buffer(self._out_buf_size)

    @staticmethod
    def _load_library():
        last_error = None
        for name in (
            "libbrotlidec.so.1",
            "libbrotlidec.so",
            "brotlidec",
        ):
            try:
                return ctypes.CDLL(name)
            except OSError as exc:
                last_error = exc
        found = ctypes.util.find_library("brotlidec")
        if found:
            try:
                return ctypes.CDLL(found)
            except OSError as exc:
                last_error = exc
        raise WOFF2CollectionError(
            "no Brotli decoder available: neither a Python 'brotli' module "
            "nor a loadable libbrotlidec shared library was found "
            "(last error: %s)" % last_error
        )

    def process(self, data):
        if self._finished:
            raise WOFF2CollectionError(
                "Brotli stream contains trailing data after the end marker"
            )
        if not data:
            return b""

        in_buf = ctypes.c_char_p(data)
        avail_in = ctypes.c_size_t(len(data))
        next_in = ctypes.cast(in_buf, ctypes.POINTER(ctypes.c_uint8))
        chunks = []

        while avail_in.value > 0 or not self._finished:
            avail_out = ctypes.c_size_t(self._out_buf_size)
            next_out = ctypes.cast(
                self._out_buf, ctypes.POINTER(ctypes.c_uint8)
            )
            result = self._stream(
                self._state,
                ctypes.byref(avail_in),
                ctypes.byref(next_in),
                ctypes.byref(avail_out),
                ctypes.byref(next_out),
                None,
            )
            produced = self._out_buf_size - avail_out.value
            if produced:
                chunks.append(self._out_buf.raw[:produced])

            if result == self._RESULT_SUCCESS:
                self._finished = True
                if avail_in.value != 0:
                    self._trailing = True
                    raise WOFF2CollectionError(
                        "Brotli stream contains trailing data after the end "
                        "marker"
                    )
                break
            if result == self._RESULT_NEEDS_MORE_OUTPUT:
                continue
            if result == self._RESULT_NEEDS_MORE_INPUT:
                if avail_in.value == 0:
                    break
                continue
            # BROTLI_DECODER_RESULT_ERROR (or any unknown code)
            raise WOFF2CollectionError("Brotli decoding failed")

        return b"".join(chunks)

    @property
    def finished(self):
        return self._finished

    def __del__(self):
        state = getattr(self, "_state", None)
        lib = getattr(self, "_lib", None)
        if state and lib and getattr(lib, "BrotliDecoderDestroyInstance", None):
            try:
                lib.BrotliDecoderDestroyInstance(state)
            except Exception:
                pass


def new_decoder():
    """Return a working incremental Brotli decoder.

    Prefer the Python extension; fall back to the shared library binding.
    """
    try:
        try:
            import brotlicffi as brotli_module
        except ImportError:
            import brotli as brotli_module
    except ImportError:
        return _CtypesDecoder()

    if not hasattr(brotli_module, "Decompressor"):
        # Some very minimal builds only expose one-shot decompress().
        return _CtypesDecoder()
    return _ExtensionDecoder(brotli_module)


def decompress_file(infile, compressed_size, outfile, expected_size):
    """Stream-decompress exactly ``compressed_size`` bytes.

    Args:
        infile: readable binary file positioned at the Brotli block.
        compressed_size: exact number of compressed bytes to consume.
        outfile: writable binary file receiving the decoded output.
        expected_size: exact number of decoded bytes mandated by the
            container's table directory.

    Raises:
        WOFF2CollectionError on any decoding error, truncated input,
        trailing data, or output-size mismatch.
    """
    decoder = new_decoder()
    remaining = compressed_size
    produced_total = 0
    chunk_size = 1 << 20

    try:
        while remaining > 0:
            chunk = infile.read(min(chunk_size, remaining))
            if not chunk:
                raise WOFF2CollectionError(
                    "Brotli compressed block is truncated: expected %d "
                    "compressed bytes, file ended %d bytes early"
                    % (compressed_size, remaining)
                )
            remaining -= len(chunk)
            decoded = decoder.process(chunk)
            if decoded:
                produced_total += len(decoded)
                if produced_total > expected_size:
                    raise WOFF2CollectionError(
                        "Brotli output exceeds the size declared by the "
                        "table directory"
                    )
                outfile.write(decoded)
    except WOFF2CollectionError:
        raise
    except Exception as exc:
        raise WOFF2CollectionError(
            "Brotli decoding failed: %s" % exc
        ) from exc

    if not decoder.finished:
        raise WOFF2CollectionError(
            "Brotli stream is not complete: the compressed block ended "
            "before the end-of-stream marker"
        )
    if produced_total != expected_size:
        raise WOFF2CollectionError(
            "unexpected size for decompressed font data: expected %d "
            "bytes, found %d bytes" % (expected_size, produced_total)
        )
