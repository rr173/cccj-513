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

"""Command line tests for ``python -m fontTools.platefont``."""

import json
import os
import sys

from fontTools.ttLib import TTFont

from fontTools.platefont.__main__ import main


def _entry(codepoint, sources):
    return {"codepoint": codepoint, "sources": sources}


def test_cli_writes_font_and_report_file(
    source_paths, make_manifest, output_path, report_path
):
    manifest = make_manifest([_entry("U+0041", ["srcA", "srcB"])])
    argv = ["--manifest", manifest, "--output", output_path, "--report", report_path]
    for source_id, path in source_paths.items():
        argv.extend(["--source", "%s=%s" % (source_id, path)])

    exit_code = main(argv)
    assert exit_code == 0
    assert os.path.isfile(output_path)
    with open(report_path, encoding="utf-8") as handle:
        report = json.load(handle)
    assert report["codepoints"][0]["selected_source"] == "srcA"
    font = TTFont(output_path)
    try:
        assert 0x41 in font.getBestCmap()
    finally:
        font.close()


def test_cli_prints_report_to_stdout_without_report_flag(
    source_paths, make_manifest, output_path, capsys
):
    manifest = make_manifest([_entry("U+0041", ["srcA"])])
    argv = [
        "--manifest",
        manifest,
        "--output",
        output_path,
        "--source",
        "srcA=%s" % source_paths["srcA"],
    ]
    assert main(argv) == 0
    captured = capsys.readouterr()
    report = json.loads(captured.out)
    assert report["summary"]["codepoints_fulfilled"] == 1


def test_cli_bad_source_option_is_rejected():
    parser_error = SystemExit
    try:
        main(["--source", "no-equals-sign", "--manifest", "x", "--output", "y"])
    except parser_error:
        return
    raise AssertionError("argparse should have exited")


def test_cli_manifest_error_returns_nonzero(
    source_paths, make_manifest, output_path
):
    manifest = make_manifest([{"codepoint": "U+0041", "sources": ["ghost"]}])
    argv = [
        "--manifest",
        manifest,
        "--output",
        output_path,
        "--source",
        "srcA=%s" % source_paths["srcA"],
    ]
    assert main(argv) == 2
