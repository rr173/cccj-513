# woff2_ttc — WOFF2 TrueType collection unpacker

A small, dependency-light Python entry point that converts a **WOFF2 font
collection** (a `wOF2` file whose `sfntVersion` is `ttcf`) into a standard
**TTC 1.0** file that ordinary desktop layout software can open.

Released fontTools versions decode single-face WOFF2 files but reject WOFF2
collections (the Brotli block wraps the shared table payloads of several
faces), so this package implements the collection layer itself while reusing
fontTools' battle-tested per-table WOFF2 transforms.

## Public API

```python
from woff2_ttc import unpack_woff2_collection, WOFF2CollectionError

try:
    unpack_woff2_collection("delivery.woff2", "delivery.ttc")
except WOFF2CollectionError as exc:
    report(exc)  # every failure is reported through this one exception type
```

`unpack_woff2_collection(input_path, output_path)`:

* is **re-entrant and stateless** — it can be called repeatedly in the same
  Python process; every call gets private scratch objects and releases them
  before returning;
* converts static TrueType (glyf/loca) faces in the TTC 1.0 scope, including
  the standard `glyf`/`loca` and optional `hmtx` WOFF2 transforms and every
  untransformed table (vendor/private tables are copied byte for byte);
* supports a collection that contains several tables with the same tag
  (one per face) and tables physically shared between faces;
* reconstructs each face's `hmtx` in that face's own glyf/hhea/maxp context,
  so even when two faces carry byte-identical transformed `hmtx` data, their
  left side bearings still match their respective original faces;
* writes to a temporary sibling file and atomically `os.replace`s it over the
  destination, so a pre-existing target keeps its original bytes on failure
  (its permission mode is preserved when it already exists);
* raises `WOFF2CollectionError` for truncated collection directories,
  references to non-existent tables, unpaired outline/location tables,
  unknown transform versions, incomplete Brotli decoding and truncated
  internal transform data.

There is also a command line wrapper:

```
python3 -m woff2_ttc input.woff2 output.ttc
```

## How it works

1. **Container parse** (`container.py`): the 48-byte WOFF2 header, the TTC
   version/255UInt16 font count, the per-font 256UIntBase128 index and the
   global table directory are parsed and validated.  No table bytes are read.
2. **Streaming Brotli decode** (`brotli_backend.py`): the compressed block is
   decoded straight into a disk-backed spool file in 1 MiB chunks.  The
   decoder verifies the end-of-stream marker and the exact decoded size.  It
   uses the `brotli`/`brotlicffi` extension when present and falls back to a
   `ctypes` binding of the system `libbrotlidec` otherwise.
3. **Per-face reconstruction** (`reconstruct.py`): transformed `glyf`/`loca`
   (self-contained, cached by global directory index and shared) and `hmtx`
   (rebuilt per face) are reconstructed with fontTools' WOFF2 table classes.
   Pass-through tables stay as offsets into the spool and are never loaded
   whole.
4. **Streaming TTC writer** (`ttc_writer.py`): deduplicated physical table
   blocks are laid out once, shared by every referencing face directory,
   checksummed (with the `head.checkSumAdjustment` special case) and streamed
   to the output; large vendor blocks are copied from spool to output without
   being materialised in memory.

## Memory behaviour

The representative proofing workload — 16 static faces, each with a handful of
ordinary glyphs and a distinct 11 MiB untransformed vendor table (~176 MiB
total) — is measured in a fresh process from the post-import, pre-call peak
RSS to the post-conversion peak.  See `tests/memory_benchmark.py`; the measured
growth is about 15 MiB, well inside the 96 MiB budget, because the large
tables only ever move between the spool file and the output file.

Note the budget is about the *conversion*.  Brotli's own decoder grows a
window buffer for pathologically compressible input (e.g. a 176 MiB block of
repeating bytes); real vendor proofing data is low-compressibility and does
not trigger this.

## Tests

```
python3 tests/run_tests.py
```

The suite (26 tests) covers face count/order/names/cmap, outline and metric
fidelity, byte-for-byte vendor table preservation, table sharing and repeated
tags, identical encoded `hmtx` with distinct bearings, null-transform
glyf/loca, strict checksums, all the malformed-input/atomicity paths,
re-entrant reuse after failure and scratch-file cleanup.

The 16-face memory benchmark runs as two independent child processes so the
measurement process never inherits the fixture generator's memory:

```
python3 -I tests/memory_benchmark.py
```

Test-only WOFF2 collection encoding lives under `tests/`; no released
fontTools version can write a WOFF2 collection, so the fixtures use a
spec-compliant encoder built on fontTools' single-face transforms.

## Runtime dependencies

* Python 3.8+
* `fontTools` (table transforms and SFNT primitives)
* a Brotli decoder: the `brotli`/`brotlicffi` package, or a system
  `libbrotlidec` shared library for the ctypes fallback.
