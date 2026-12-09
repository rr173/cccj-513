# Copyright 2026 The FontTools Authors. All Rights Reserved.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Command line entry point for plate font assembly.

Usage::

    python -m fontTools.platefont \\
        --source foundry-a=path/to/a.ttf \\
        --source foundry-b=path/to/b.ttf \\
        --manifest manifest.json \\
        --output plate.ttf \\
        --report report.json

Source paths may also be embedded in the manifest's ``sources`` object;
``--source`` options take precedence.
"""

import argparse
import json
import sys

from .builder import build_plate_font
from .errors import PlateFontError


def _parse_source_option(text):
    if "=" not in text:
        raise argparse.ArgumentTypeError(
            "source must be given as ID=PATH, got %r" % text
        )
    source_id, path = text.split("=", 1)
    source_id = source_id.strip()
    path = path.strip()
    if not source_id or not path:
        raise argparse.ArgumentTypeError(
            "source id and path must both be non-empty: %r" % text
        )
    return source_id, path


def make_parser():
    parser = argparse.ArgumentParser(
        prog="fonttools platefont",
        description=(
            "Assemble a standalone plate TrueType font from identified "
            "source fonts and a per code point usage manifest."
        ),
    )
    parser.add_argument(
        "--source",
        dest="sources",
        action="append",
        default=[],
        type=_parse_source_option,
        metavar="ID=PATH",
        help="register a source font id and its binary path; repeatable",
    )
    parser.add_argument(
        "--manifest",
        required=True,
        help="JSON usage manifest (see fontTools.platefont documentation)",
    )
    parser.add_argument(
        "--output",
        required=True,
        help="path of the output TrueType font",
    )
    parser.add_argument(
        "--report",
        help=(
            "path for the JSON selection report; defaults to stdout when "
            "omitted"
        ),
    )
    parser.add_argument(
        "--family-name",
        default="PlateFont",
        help="family/full/PostScript name written to the output font",
    )
    return parser


def main(args=None):
    parser = make_parser()
    options = parser.parse_args(args)

    source_paths = {}
    for source_id, path in options.sources:
        if source_id in source_paths:
            parser.error("duplicate source id: %s" % source_id)
        source_paths[source_id] = path

    try:
        report = build_plate_font(
            options.manifest,
            options.output,
            source_paths=source_paths,
            family_name=options.family_name,
        )
    except PlateFontError as exc:
        print("platefont: error: %s" % exc, file=sys.stderr)
        return 2

    rendered = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=False)
    if options.report:
        with open(options.report, "w", encoding="utf-8") as handle:
            handle.write(rendered)
            handle.write("\n")
    else:
        print(rendered)

    unfulfilled = report["summary"]["codepoints_unfulfilled"]
    # A completed run with unfulfilled code points is still a successful
    # delivery: they are reported and omitted from the output cmap.
    return 0


if __name__ == "__main__":
    sys.exit(main())
