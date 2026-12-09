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

"""Plate font assembly: per codepoint source selection and font emission.

The public entry point is :func:`build_plate_font`.  For every requested
code point it walks the manifest's ordered source list and picks the first
source whose glyph (including every component dependency) validates
completely.  Selected glyphs are flattened to simple TrueType outlines so
that component interpretations stay local to their originating source, then
packaged into a standalone static TTF together with the selected glyphs'
own horizontal metrics.
"""

from array import array

from fontTools.fontBuilder import FontBuilder
from fontTools.ttLib.tables._g_l_y_f import (
    Glyph,
    GlyphCoordinates,
    flagOnCurve,
)
from fontTools.ttLib.tables import ttProgram

from .glyfparse import flagOnCurve as raw_flag_on_curve
from .manifest import (
    format_codepoint,
    load_manifest,
    parse_manifest,
)
from .source import FontUnusable, GlyphUnavailable, SourceFont

NOTDEF_NAME = ".notdef"


def _build_output_glyph(flat_outline, lsb):
    """Turn a flattened outline into a fontTools simple ``Glyph``.

    Hint instructions are intentionally empty: the supported input subset is
    unhinted and plate output carries no bytecode.

    Coordinates are copied verbatim from the source coordinate space, where
    point alignment and component translations were already resolved.  The
    selected glyph's own ``(advance, lsb)`` horizontal metrics are kept
    alongside them (see :func:`build_plate_font`).  Because the stored
    bounds (``xMin``) and the lsb both originate in the same source glyph,
    the relationship the source established between geometry and metrics is
    preserved exactly, including fonts whose lsb differs from xMin.  The
    ``lsb`` argument is accepted for call site symmetry but does not move
    the outline.
    """
    glyph = Glyph()
    if flat_outline is None:
        # Legal empty glyph (e.g. a space).  numberOfContours 0 with no
        # coordinate arrays compiles to a zero length glyf record.
        glyph.numberOfContours = 0
        glyph.coordinates = GlyphCoordinates([])
        glyph.flags = array("B")
        glyph.endPtsOfContours = []
        glyph.program = ttProgram.Program()
        glyph.program.fromBytecode(b"")
        return glyph

    glyph.numberOfContours = len(flat_outline.end_pts)
    glyph.coordinates = GlyphCoordinates(flat_outline.coordinates)
    # Normalise flags to the bits meaningful for simple output glyphs; the
    # parser kept the original on/off curve information.
    glyph.flags = array(
        "B",
        (
            flagOnCurve if (flag & raw_flag_on_curve) else 0
            for flag in flat_outline.flags
        ),
    )
    glyph.endPtsOfContours = list(flat_outline.end_pts)
    glyph.program = ttProgram.Program()
    glyph.program.fromBytecode(b"")
    return glyph


def _select_for_codepoint(codepoint, source_ids, sources, source_reports):
    """Walk the preference list for one code point.

    Returns ``(selection, attempts)`` where ``selection`` is either a
    :class:`SelectedGlyph` or ``None`` when no source can deliver.
    """
    attempts = []
    for source_id in source_ids:
        source = sources.get(source_id)
        attempt = {"source": source_id}
        if source is None:
            # Surface the concrete reason the source was excluded.
            report = source_reports.get(source_id, {})
            attempt.update(
                status="source_unusable",
                reason=report.get("reason", "unusable"),
                message=report.get(
                    "message", "source could not be loaded"
                ),
            )
            attempts.append(attempt)
            continue

        gid = source.glyph_id_for_codepoint(codepoint)
        if gid is None:
            attempt.update(
                status="not_mapped",
                reason="not_mapped",
                message="source cmap has no glyph for this code point",
            )
            attempts.append(attempt)
            continue
        attempt["glyph_id"] = gid

        try:
            flat_outline = source.evaluate_glyph(gid)
        except GlyphUnavailable as exc:
            attempt.update(
                status="glyph_unavailable",
                reason=exc.reason,
                message=exc.message,
                component_id=exc.component,
            )
            attempts.append(attempt)
            continue

        width, lsb = source.metrics_for_gid(gid)
        attempt.update(
            status="selected",
            advance_width=width,
            left_side_bearing=lsb,
        )
        attempts.append(attempt)
        return (
            SelectedGlyph(source_id, gid, flat_outline, width, lsb),
            attempts,
        )

    return None, attempts


class SelectedGlyph:
    __slots__ = ("source_id", "gid", "flat_outline", "width", "lsb")

    def __init__(self, source_id, gid, flat_outline, width, lsb):
        self.source_id = source_id
        self.gid = gid
        self.flat_outline = flat_outline
        self.width = width
        self.lsb = lsb


def _emit_font(selected, units_per_em, output_path, family_name="PlateFont"):
    """Build the standalone TTF from selected glyphs and save it."""
    # Glyph 0 is always .notdef, followed by selected glyphs in request order.
    glyph_order = [NOTDEF_NAME]
    cmap = {}
    metrics = {}
    glyphs = {}

    notdef = Glyph()
    notdef.numberOfContours = 0
    notdef.coordinates = GlyphCoordinates([])
    notdef.flags = array("B")
    notdef.endPtsOfContours = []
    notdef.program = ttProgram.Program()
    notdef.program.fromBytecode(b"")
    glyphs[NOTDEF_NAME] = notdef
    metrics[NOTDEF_NAME] = (0, 0)

    for codepoint, selection in selected:
        glyph_name = "uni%04X" % codepoint if codepoint <= 0xFFFF else (
            "u%06X" % codepoint
        )
        # Guaranteed unique because manifest codepoints are de-duplicated.
        glyph_order.append(glyph_name)
        cmap[codepoint] = glyph_name
        glyphs[glyph_name] = _build_output_glyph(
            selection.flat_outline, selection.lsb
        )
        metrics[glyph_name] = (selection.width, selection.lsb)

    builder = FontBuilder(units_per_em, isTTF=True)
    builder.setupGlyphOrder(glyph_order)
    builder.setupCharacterMap(cmap)
    builder.setupGlyf(glyphs)
    builder.setupHorizontalMetrics(metrics)
    builder.setupHorizontalHeader()
    builder.setupNameTable(
        {
            "familyName": family_name,
            "styleName": "Regular",
            "fullName": family_name,
            "psName": family_name,
        }
    )
    builder.setupOS2()
    # post format 3.0: no glyph names stored, keeping the file self
    # contained and compact.
    builder.setupPost(keepGlyphNames=False)
    builder.save(output_path)


def build_plate_font(
    manifest_data_or_path,
    output_path,
    *,
    source_paths=None,
    family_name="PlateFont",
    max_codepoints=2000,
):
    """Assemble a plate font and return the per codepoint selection report.

    Args:
        manifest_data_or_path: a decoded manifest dict, a path to a JSON
            manifest file, or an open file object.
        output_path: where to write the resulting TTF.
        source_paths: optional mapping of source id -> font path, taking
            precedence over (and supplementing) paths embedded in the
            manifest.
        family_name: name records written into the output font.
        max_codepoints: override for the manifest size limit (defaults to
            the specification's 2000).

    Returns:
        A JSON-serialisable report dict; see the module documentation for
        its schema.  Glyph level and source level failures never raise:
        they are reported instead.  Only hard usage errors raise
        :class:`~.errors.PlateFontError`.
    """
    source_paths = dict(source_paths or {})
    if isinstance(manifest_data_or_path, dict):
        data = manifest_data_or_path
    else:
        data = load_manifest(manifest_data_or_path)

    manifest_sources, requests = parse_manifest(
        data,
        known_source_ids=set(source_paths),
        max_codepoints=max_codepoints,
    )
    # Explicit caller paths win over manifest embedded paths.
    for source_id, path in manifest_sources.items():
        source_paths.setdefault(source_id, path)

    all_source_ids = []
    for _, ordered in requests:
        for source_id in ordered:
            if source_id not in all_source_ids:
                all_source_ids.append(source_id)

    # ------------------------------------------------------------ load phase
    # Phase 1: open every referenced source in the order it is first
    # requested, so the units per em reference comes from the first
    # successfully loaded source rather than from an arbitrary id sort.
    loaded = {}
    source_reports = {}
    for source_id in all_source_ids:
        path = source_paths.get(source_id)
        report = {"id": source_id, "path": path, "status": "usable"}
        if path is None:
            report.update(
                status="unusable",
                reason="missing_path",
                message="no font path was supplied for source",
            )
            source_reports[source_id] = report
            continue
        source = SourceFont(source_id, path)
        try:
            source.load()
        except FontUnusable as exc:
            report.update(
                status="unusable", reason=exc.reason, message=exc.message
            )
            source_reports[source_id] = report
            source.close()
            continue
        report["units_per_em"] = source.units_per_em
        report["num_glyphs"] = source.num_glyphs
        source_reports[source_id] = report
        loaded[source_id] = source

    # Phase 2: all participating fonts must share the first loaded font's
    # units per em.  Incompatible fonts stay openable on their own but are
    # excluded from this build.
    sources = {}
    if loaded:
        reference_id = next(iter(loaded))
        reference_units = loaded[reference_id].units_per_em
        for source_id, source in loaded.items():
            if source.units_per_em != reference_units:
                source.close()
                source_reports[source_id].update(
                    status="unusable",
                    reason="units_per_em_mismatch",
                    message="unitsPerEm %d differs from the reference "
                    "value %d (from source %r)"
                    % (
                        source.units_per_em,
                        reference_units,
                        reference_id,
                    ),
                )
                continue
            sources[source_id] = source
    else:
        # No usable source at all: still emit an empty but valid TTF so the
        # delivery contract holds, using a conventional 1000 upem.
        reference_units = 1000

    # --------------------------------------------------------- select phase
    selected = []
    codepoint_reports = []
    try:
        for codepoint, ordered_sources in requests:
            selection, attempts = _select_for_codepoint(
                codepoint, ordered_sources, sources, source_reports
            )
            entry = {
                "codepoint": format_codepoint(codepoint),
                "attempts": attempts,
            }
            if selection is None:
                entry["status"] = "unfulfilled"
                entry["selected_source"] = None
            else:
                entry["status"] = "selected"
                entry["selected_source"] = selection.source_id
                entry["selected_glyph_id"] = selection.gid
                entry["advance_width"] = selection.width
                entry["left_side_bearing"] = selection.lsb
                selected.append((codepoint, selection))
            codepoint_reports.append(entry)

        # ------------------------------------------------------ emit phase
        _emit_font(selected, reference_units, output_path, family_name)
    finally:
        for source in sources.values():
            source.close()

    damage_reports = {}
    for source_id, source in sources.items():
        records = [record.as_dict() for record in source.damage]
        if records:
            damage_reports[source_id] = records

    fulfilled = sum(
        1 for entry in codepoint_reports if entry["status"] == "selected"
    )
    return {
        "output_font": output_path,
        "units_per_em": reference_units,
        "family_name": family_name,
        "summary": {
            "codepoints_requested": len(requests),
            "codepoints_fulfilled": fulfilled,
            "codepoints_unfulfilled": len(requests) - fulfilled,
            "sources_total": len(all_source_ids),
            "sources_usable": len(sources),
        },
        "sources": [source_reports[source_id] for source_id in all_source_ids],
        "damage": damage_reports,
        "codepoints": codepoint_reports,
    }
