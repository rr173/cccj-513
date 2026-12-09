"""Memory-budget test for the representative 16-face proofing collection.

Contract measurement
--------------------
The budget is measured in a *fresh* Linux Python process, from the peak RSS
after the modules have been imported but immediately before the entry point
is called, to the peak RSS after the conversion has finished.  Fixture
generation therefore happens in a separate process; this module's default
mode assumes the input WOFF2 already exists on disk and only performs the
conversion plus content validation.

Usage::

    # one command: generate the fixture, then measure in a fresh process
    python3 -I tests/memory_benchmark.py --face-count 16 --table-mib 11

    # or split the two stages explicitly across processes
    python3 -I tests/memory_benchmark.py --generate-only  --input big.woff2
    python3 -I tests/memory_benchmark.py --measure-only   --input big.woff2 \\
            --output big.ttc
"""

import argparse
import os
import resource
import subprocess
import sys
import tempfile

# Under "python3 -I" neither the current directory nor user site-packages are
# importable, so the trusted dependency tree is added explicitly.  This never
# points at the (untrusted) input data directory.
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_DELIVERY_ROOT = os.path.dirname(_THIS_DIR)
for _candidate in (
    os.path.join(_DELIVERY_ROOT, "deps"),
    os.path.join(os.path.dirname(_DELIVERY_ROOT), "deps"),
):
    if os.path.isdir(_candidate) and _candidate not in sys.path:
        sys.path.insert(0, _candidate)
if _DELIVERY_ROOT not in sys.path:
    sys.path.insert(0, _DELIVERY_ROOT)

from fontTools.ttLib import TTCollection  # noqa: E402

from tests import font_factory, woff2_fixtures  # noqa: E402
from woff2_ttc import unpack_woff2_collection  # noqa: E402

RSS_LIMIT_MIB = 96
DEFAULT_FACE_COUNT = 16
DEFAULT_TABLE_MIB = 11


def peak_rss_mib():
    usage = resource.getrusage(resource.RUSAGE_SELF)
    return usage.ru_maxrss / 1024.0  # ru_maxrss is KiB on Linux


def _incompressible_payload(table_size, seed):
    """Low-compressibility proofing blob for one face.

    Real vendor proofing data (embedded bitmaps, hashed identifiers, binary
    resources) does not compress at extreme ratios.  Cryptographic-quality
    random bytes have a Brotli ratio close to 1:1, which is both
    representative and avoids pathological decoder window-buffer growth.  A
    fixed per-face header makes the blobs self-identifying and mutually
    distinct; the body is sampled (rather than fully rebuilt) during
    validation to keep the checker's own footprint small.
    """
    header = b"PROOF%04d----" % seed
    assert len(header) == 13
    body = os.urandom(table_size - len(header))
    return header + body


def generate_fixture(path, face_count, table_mib):
    """Build the large collection in this (generator) process."""
    table_size = table_mib * 1024 * 1024
    fonts = []
    for index in range(face_count):
        payload = _incompressible_payload(table_size, seed=1000 + index)
        fonts.append(
            font_factory.build_face(
                "Proof%02d" % index,
                vendor_tag="PRIV",
                vendor_data=payload,
            )
        )
    blob = woff2_fixtures.build_woff2_collection(fonts, brotli_quality=0)
    with open(path, "wb") as handle:
        handle.write(blob)
    return len(blob)


def measure_conversion(input_path, output_path, face_count, table_mib, budget_mib):
    """Run only the conversion in this process and enforce the RSS budget."""
    # All imports and fixture-free setup are done; capture the peak right
    # before invoking the entry point, exactly as the contract specifies.
    baseline_peak = peak_rss_mib()

    unpack_woff2_collection(input_path, output_path)

    final_peak = peak_rss_mib()
    growth = final_peak - baseline_peak

    table_size = table_mib * 1024 * 1024
    print(
        "faces=%d table_size=%d MiB input=%.1f MiB output=%.1f MiB"
        % (
            face_count,
            table_mib,
            os.path.getsize(input_path) / (1024 * 1024),
            os.path.getsize(output_path) / (1024 * 1024),
        )
    )
    print(
        "RSS baseline=%.2f MiB peak=%.2f MiB growth=%.2f MiB (budget %d MiB)"
        % (baseline_peak, final_peak, growth, budget_mib)
    )

    validate_output(output_path, face_count, table_size)

    if growth > budget_mib:
        print(
            "FAIL: RSS growth %.2f MiB exceeds budget %d MiB"
            % (growth, budget_mib)
        )
        return 1
    print("PASS: within RSS budget")
    return 0


def validate_output(output_path, face_count, table_size):
    collection = TTCollection(output_path)
    assert len(collection) == face_count, (
        "expected %d faces, found %d" % (face_count, len(collection))
    )
    seen_bodies = set()
    for index, face in enumerate(collection.fonts):
        assert face["name"].getDebugName(1) == "Proof%02d" % index
        private_bytes = face.reader["PRIV"]
        assert len(private_bytes) == table_size
        # Per-face identifying header survives byte for byte.
        header = b"PROOF%04d----" % (1000 + index)
        assert private_bytes[:13] == header
        # Bodies are full-length and distinct across faces (sharing would
        # silently corrupt the "one distinct 11 MiB table per face" claim).
        body = private_bytes[13:]
        digest = hash(body)
        assert digest not in seen_bodies, "face %d shares a private body" % index
        seen_bodies.add(digest)
    print(
        "content validation OK: %d faces, all %d-byte distinct private "
        "tables intact" % (face_count, table_size)
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--face-count", type=int, default=DEFAULT_FACE_COUNT)
    parser.add_argument("--table-mib", type=int, default=DEFAULT_TABLE_MIB)
    parser.add_argument("--budget-mib", type=int, default=RSS_LIMIT_MIB)
    parser.add_argument("--input", help="path to the WOFF2 collection")
    parser.add_argument("--output", help="destination TTC path")
    parser.add_argument(
        "--generate-worker",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--measure-worker",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--generate-only",
        action="store_true",
        help="only generate the input fixture and exit",
    )
    parser.add_argument(
        "--measure-only",
        action="store_true",
        help="assume the input fixture exists and only measure",
    )
    args = parser.parse_args()

    workdir = tempfile.mkdtemp(prefix="woff2ttc-mem-")
    input_path = args.input or os.path.join(workdir, "big.woff2")
    output_path = args.output or os.path.join(workdir, "big.ttc")

    common_args = [
        "--face-count", str(args.face_count),
        "--table-mib", str(args.table_mib),
        "--budget-mib", str(args.budget_mib),
        "--input", os.path.abspath(input_path),
        "--output", os.path.abspath(output_path),
    ]
    self_path = os.path.abspath(__file__)

    # Worker mode: do one job in this process and exit.
    if args.generate_worker:
        size = generate_fixture(
            input_path, args.face_count, args.table_mib
        )
        print("generated fixture (%.1f MiB)" % (size / (1024 * 1024)))
        return 0
    if args.measure_worker:
        return measure_conversion(
            input_path,
            output_path,
            args.face_count,
            args.table_mib,
            args.budget_mib,
        )

    # Manual single-stage modes.
    if args.generate_only:
        generate_fixture(input_path, args.face_count, args.table_mib)
        return 0
    if args.measure_only:
        return measure_conversion(
            input_path,
            output_path,
            args.face_count,
            args.table_mib,
            args.budget_mib,
        )

    # Orchestrator mode: this process stays small and spawns two independent
    # children.  The generator child may grow large, but the measurement child
    # is forked from this small orchestrator (not from the generator), so its
    # inherited ru_maxrss baseline reflects only the imported modules.
    generator = subprocess.run(
        [sys.executable, "-I", self_path, "--generate-worker", *common_args]
    )
    if generator.returncode != 0:
        return generator.returncode
    measurer = subprocess.run(
        [sys.executable, "-I", self_path, "--measure-worker", *common_args]
    )
    return measurer.returncode


if __name__ == "__main__":
    sys.exit(main())
