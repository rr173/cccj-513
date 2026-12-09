"""Command line entry point: ``python3 -m colr_proof ...``."""

from __future__ import annotations

import argparse
import json
import sys

from .api import render_proof, render_proof_to_file
from .errors import ColrProofError, exit_code_for


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="colr_proof",
        description="Export one COLRv1 TrueType glyph to a standalone static SVG.",
    )
    p.add_argument("font", help="path to the local .ttf font")
    p.add_argument("glyph", help="COLRv1 glyph name to proof")
    p.add_argument("palette", type=int, help="zero-based CPAL palette index")
    p.add_argument(
        "viewport",
        help="viewport rectangle in font design units: x0,y0,x1,y1 "
             "(corners, Y-up); use --xywh for x,y,width,height",
    )
    p.add_argument("--xywh", action="store_true",
                   help="interpret VIEWPORT as x,y,width,height")
    p.add_argument("-o", "--output", help="write SVG to this file instead of stdout")
    p.add_argument("--json-errors", action="store_true", default=True,
                   help="emit machine-readable JSON errors on stderr (default)")
    return p


def main(argv=None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        if args.output:
            render_proof_to_file(
                args.font, args.glyph, args.palette, args.viewport,
                args.output, viewport_xywh=args.xywh,
            )
            return 0
        svg = render_proof(
            args.font, args.glyph, args.palette, args.viewport,
            viewport_xywh=args.xywh,
        )
        sys.stdout.write(svg)
        if not svg.endswith("\n"):
            sys.stdout.write("\n")
        return 0
    except ColrProofError as exc:
        payload = exc.to_dict()
        sys.stderr.write(json.dumps(payload, ensure_ascii=False) + "\n")
        return exit_code_for(exc)
    except BrokenPipeError:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
