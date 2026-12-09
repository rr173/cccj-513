"""WOFF2 TrueType collection unpacker.

Convert a WOFF2 font collection (a ``wOF2`` file whose ``sfntVersion`` is
``"ttcf"``) into a standard TTC 1.0 file that ordinary desktop layout
software can open.

Public API::

    from woff2_ttc import unpack_woff2_collection, WOFF2CollectionError

    try:
        unpack_woff2_collection("input.woff2", "output.ttc")
    except WOFF2CollectionError as exc:
        report(exc)

The implementation:

* streams the Brotli payload to a disk spool so large vendor tables do not
  have to fit in memory;
* reconstructs the standard ``glyf``/``loca`` and optional ``hmtx``
  transforms per face while passing every other table through byte for
  byte;
* deduplicates identical table data so shared tables occupy one block in
  the output TTC;
* writes to a temporary sibling file and atomically replaces the target,
  leaving an existing target intact on failure.
"""

from .api import unpack_woff2_collection
from .errors import WOFF2CollectionError

__all__ = ["unpack_woff2_collection", "WOFF2CollectionError"]
__version__ = "1.0.0"
