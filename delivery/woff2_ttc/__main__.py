"""Command line wrapper around :func:`unpack_woff2_collection`."""

import argparse
import sys

from .api import unpack_woff2_collection
from .errors import WOFF2CollectionError


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="python -m woff2_ttc",
        description="Unpack a WOFF2 TrueType collection into a TTC 1.0 file.",
    )
    parser.add_argument("input", help="path to the WOFF2 collection")
    parser.add_argument("output", help="destination path for the TTC")
    args = parser.parse_args(argv)

    try:
        unpack_woff2_collection(args.input, args.output)
    except WOFF2CollectionError as exc:
        print("woff2_ttc: error: %s" % exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
