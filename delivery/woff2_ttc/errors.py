"""Exception type raised by the WOFF2 collection unpacker.

All failures (malformed container, bad references, truncated transform data,
incomplete Brotli stream, I/O problems while staging output, ...) are reported
to the caller as :class:`WOFF2CollectionError` so callers have a single
exception type to catch.  The original exception, when any, is attached as
``__cause__`` (the ``raise ... from ...`` chain).
"""


class WOFF2CollectionError(Exception):
    """A WOFF2 collection could not be converted into a TTC."""
