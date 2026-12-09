"""End-to-end tests for the ``colr_proof`` COLRv1 SVG proofing entry point.

Run from the delivery root::

    python3 -m unittest tests.test_colr_proof -v

or via the bundled runner::

    python3 delivery/tests/run_tests.py
"""

from __future__ import annotations

import json
import os
import struct
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
DELIVERY = os.path.dirname(HERE)
for _p in (DELIVERY, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import colr_proof  # noqa: E402
from colr_proof import (  # noqa: E402
    ColrGlyphCycleError,
    ColrLayerRangeError,
    ColrProofError,
    ColrTruncatedError,
    GlyphNotFoundError,
    PaletteIndexError,
    render_proof,
)
import colr_fixtures as fx  # noqa: E402
import _svg_pixels as svgpx  # noqa: E402


class RenderingContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="colrproof-")
        cls.logo = fx.build_logo_font(os.path.join(cls.tmp, "logo.ttf"))
        cls.clip = fx.build_clip_refs_font(os.path.join(cls.tmp, "clip.ttf"))
        cls.comp = fx.build_composite_font(os.path.join(cls.tmp, "comp.ttf"))

    def _render(self, path, glyph, pal=0, vp=(0, 0, 100, 100), **kw):
        return render_proof(path, glyph, pal, vp, **kw)

    def test_returns_standalone_svg_and_is_xml(self):
        svg = self._render(self.logo, "LOGO")
        self.assertTrue(svg.lstrip().startswith("<svg"))
        self.assertTrue(svg.rstrip().endswith("</svg>"))
        import xml.etree.ElementTree as ET
        root = ET.fromstring(svg)
        self.assertEqual(root.tag, "{http://www.w3.org/2000/svg}svg")
        self.assertIn('xmlns:xlink="http://www.w3.org/1999/xlink"', svg)

    def test_viewbox_matches_design_viewport_and_no_background(self):
        svg = self._render(self.logo, "LOGO", vp=(10, 20, 110, 120))
        # corners (x0=10,y0=20,x1=110,y1=120) -> viewBox "10 -120 100 100"
        self.assertIn('viewBox="10 -120 100 100"', svg)
        self.assertIn('width="100" height="100"', svg)
        # every rect is a cover rect inside a clip and must carry a fill
        for chunk in svg.split("<rect")[1:]:
            self.assertIn("fill=", chunk.split("/>", 1)[0])

    def test_palette0_colors_alpha_and_gradient_geometry(self):
        svg = self._render(self.logo, "LOGO", pal=0, vp=(0, 0, 100, 100))
        # palette 0: red (#FF0000), blue (#0000FF)
        self.assertIn('stop-color="#FF0000"', svg)
        self.assertIn('stop-color="#0000FF"', svg)
        # solid outer layer alpha 0.9 over opaque CPAL red -> fill-opacity .9
        self.assertIn('fill="#FF0000" fill-opacity="0.9"', svg)
        # gradient has userSpaceOnUse and stops at 0 and 1
        self.assertIn('gradientUnits="userSpaceOnUse"', svg)
        self.assertIn('<stop offset="0" stop-color="#FF0000"/>', svg)
        self.assertIn('<stop offset="1" stop-color="#0000FF" '
                      'stop-opacity="0.7"/>', svg)
        # three-point triangle p0=(0,0),p1=(100,100),p2=(0,100):
        # r=(0,100), v=(100,100) -> w=(100,0) -> p3=(100,0)
        self.assertIn('x1="0" y1="0" x2="100" y2="0"', svg)
        # y-flip wrapper present
        self.assertIn('<g transform="matrix(1 0 0 -1 0 0)">', svg)

    def test_palette1_selects_second_cpal(self):
        svg0 = self._render(self.logo, "LOGO", pal=0)
        svg1 = self._render(self.logo, "LOGO", pal=1)
        # palette 1 entries: (0,0.6,0.1)->#00991A ; (1,0.85,0)->#FFD900
        self.assertIn("#00991A", svg1)
        self.assertIn("#FFD900", svg1)
        self.assertNotIn("#00991A", svg0)
        self.assertNotIn("#FFD900", svg0)

    def test_bad_palette_and_glyph_are_distinguishable(self):
        with self.assertRaises(PaletteIndexError) as cm:
            self._render(self.logo, "LOGO", pal=2)
        self.assertEqual(cm.exception.code, "PALETTE_INDEX_OUT_OF_RANGE")
        self.assertEqual(cm.exception.table, "CPAL")
        with self.assertRaises(GlyphNotFoundError) as cm:
            self._render(self.logo, "NOPE")
        self.assertEqual(cm.exception.code, "GLYPH_NOT_FOUND")

    def test_composite_outline_and_alpha(self):
        svg = self._render(self.comp, "COMPDEMO", vp=(0, 0, 80, 80))
        # composite COMP merges PART_A (0..40) and PART_B (30..70) contours
        self.assertIn("M0 0H40V40H0Z", svg)
        self.assertIn("M30 30H70V70H30Z", svg)
        # palette entry 2 = (0,0.8,0) -> #00CC00, COLR alpha 0.5
        self.assertIn('fill="#00CC00" fill-opacity="0.5"', svg)
        self.assertIn('clipPath id="cp3"', svg)  # COMP is gid 3

    def test_viewport_xywh_helper_and_string(self):
        vp = colr_proof.parse_viewport("10,20,30,40")
        self.assertEqual(vp, (10.0, 20.0, 30.0, 40.0))
        vp2 = colr_proof.parse_viewport((10, 20, 30, 40), xywh=True)
        self.assertEqual(vp2, (10.0, 20.0, 40.0, 60.0))
        with self.assertRaises(ColrProofError):
            colr_proof.parse_viewport((0, 0, -1, 10))


class TextureSizeAndInstancesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="colrtex-")
        cls.font128 = fx.build_texture_font(
            os.path.join(cls.tmp, "texture128.ttf"), n=128)
        cls.font16 = fx.build_texture_font(
            os.path.join(cls.tmp, "texture16.ttf"), n=16)

    def test_full_texture_svg_under_128kib_and_complete_vector(self):
        svg = render_proof(self.font128, "GRID", 0, (0, 0, 1280, 1280))
        size = len(svg.encode("utf-8"))
        self.assertLessEqual(
            size, 128 * 1024,
            f"uncompressed SVG is {size} bytes, limit 131072")
        # Nested reuse: 128 row <use> sites + 128 emblem <use> in ROW def.
        self.assertEqual(svg.count("<use "), 2 * 128)
        self.assertIn('id="bg3"', svg)  # EMBLEM gid 3
        self.assertIn('id="bg4"', svg)  # ROW gid 4
        self.assertIn('viewBox="0 -1280 1280 1280"', svg)
        import xml.etree.ElementTree as ET
        ET.fromstring(svg)  # well-formed complete document

    @unittest.skipUnless(svgpx.librsvg_available(), "librsvg not available")
    def test_texture_pixels_all_emblems_and_gaps(self):
        n = 16
        svg = render_proof(self.font16, "GRID", 0, (0, 0, 160, 160))
        rendered = svgpx.render_rgba(svg, 160, 160)
        for r in range(n):
            for c in range(n):
                ox, oy = c * 10, r * 10
                # outer red ring interior
                rr, gg, bb, aa = svgpx.pixel(rendered, ox + 1, 156 - r * 10)
                self.assertGreater(aa, 250, (c, r, (rr, gg, bb, aa)))
                self.assertGreater(rr, 240)
                self.assertLess(gg, 40)
                self.assertLess(bb, 40)
                # transparent vertical gap strip
                self.assertEqual(svgpx.pixel(rendered, ox + 9, 156 - r * 10)[3], 0)
                # transparent horizontal gap row
                self.assertEqual(svgpx.pixel(rendered, ox + 4, 151 - r * 10)[3], 0)


class ClipRefsScenarioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="colrclip-")
        cls.font = fx.build_clip_refs_font(os.path.join(cls.tmp, "clip.ttf"))
        cls.svg = render_proof(cls.font, "MAIN", 0, (0, 0, 240, 100))

    def test_two_sites_share_fragment_with_distinct_clips_and_transforms(self):
        svg = self.svg
        # one shared SUB fragment (bg4) defined once and instantiated twice
        self.assertIn('id="bg4"', svg)
        self.assertEqual(svg.count('<use href="#bg4"'), 2)
        self.assertEqual(svg.count('xlink:href="#bg4"'), 2)
        # two call sites with different translations and different clip paths
        self.assertIn('<g transform="translate(0 0)"><g clip-path="url(#cp1)">'
                      '<use href="#bg4', svg)
        self.assertIn('<g transform="translate(160 0)"><g clip-path="url(#cp2)">'
                      '<use href="#bg4', svg)
        # cp1 is the square, cp2 the triangle
        self.assertIn('<clipPath id="cp1"><path d="M0 0H80V80H0Z"/></clipPath>', svg)
        self.assertIn('<clipPath id="cp2"><path d="M0 0H80L40 80Z"/></clipPath>', svg)

    @unittest.skipUnless(svgpx.librsvg_available(), "librsvg not available")
    def test_pixels_show_both_clipped_sites(self):
        rendered = svgpx.render_rgba(self.svg, 240, 100)
        # Site A square interior is painted (gradient, non-transparent)
        self.assertGreater(svgpx.pixel(rendered, 40, 60)[3], 200)
        # Site B triangle: interior near base-center painted at MAIN (200,10)
        self.assertGreater(svgpx.pixel(rendered, 200, 90)[3], 200)
        # Same gradient phase at equal local x=40 -> identical color at
        # A (40,10)->device (40,90) and B local (40,10)->MAIN(200,10)->(200,90)
        self.assertEqual(svgpx.pixel(rendered, 40, 90)[:3],
                         svgpx.pixel(rendered, 200, 90)[:3])
        # Outside the triangle but inside its 80x80 site box -> transparent
        self.assertEqual(svgpx.pixel(rendered, 170, 30)[3], 0)  # local (10,70)
        self.assertEqual(svgpx.pixel(rendered, 230, 30)[3], 0)  # local (70,70)
        # Square site A has no such corner cut: (5,25) painted
        self.assertGreater(svgpx.pixel(rendered, 5, 25)[3], 200)


class ErrorClassificationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="colrerr-")
        cls.logo = fx.build_logo_font(os.path.join(cls.tmp, "logo.ttf"))
        cls.good_colr = fx.raw_colr_of(cls.logo)
        # cycle font injected into the logo SFNT (gids 1/2 exist in order)
        cls.cycle_font = fx.inject_raw_colr(
            cls.logo, os.path.join(cls.tmp, "cycle.ttf"), fx.cycle_colr_bytes())
        # truncated ColorLine inside the LOGO gradient
        cls.trunc_font = fx.inject_raw_colr(
            cls.logo, os.path.join(cls.tmp, "trunc.ttf"),
            fx.truncated_colr_bytes(cls.good_colr, 100))
        # PaintColrLayers slice out of range (root at rec gid 3 root_off 0x2c)
        patched = bytearray(cls.good_colr)
        struct.pack_into(">I", patched, 0x2c + 2, 999)
        cls.layer_font = fx.inject_raw_colr(
            cls.logo, os.path.join(cls.tmp, "layer.ttf"), bytes(patched))
        # LayerList paint offset out of table range (LayerList @0x32)
        patched2 = bytearray(cls.good_colr)
        struct.pack_into(">I", patched2, 0x32 + 4, 0x0000F000)
        cls.offset_font = fx.inject_raw_colr(
            cls.logo, os.path.join(cls.tmp, "offset.ttf"), bytes(patched2))
        # font without a COLR table
        from fontTools.fontBuilder import FontBuilder
        fb = FontBuilder(1000, isTTF=True)
        fb.setupGlyphOrder([".notdef"])
        fb.setupCharacterMap({})
        from fontTools.pens.ttGlyphPen import TTGlyphPen
        p = TTGlyphPen(None)
        p.moveTo((0, 0)); p.lineTo((10, 0)); p.lineTo((10, 10))
        p.lineTo((0, 10)); p.closePath()
        fb.setupGlyf({".notdef": p.glyph()})
        fb.setupHorizontalMetrics({".notdef": (1000, 0)})
        fb.setupHorizontalHeader()
        fb.setupNameTable({"familyName": "NoColr", "styleName": "R"})
        fb.setupPost()
        cls.nocolr = os.path.join(cls.tmp, "nocolr.ttf")
        fb.save(cls.nocolr)

    def test_truncated_record_is_distinct(self):
        with self.assertRaises(ColrTruncatedError) as cm:
            render_proof(self.trunc_font, "LOGO", 0, (0, 0, 100, 100))
        exc = cm.exception
        self.assertEqual(exc.code, "COLR_TRUNCATED")
        self.assertEqual(exc.table, "COLR")
        self.assertTrue(exc.reference)
        self.assertIn("ColorLine", exc.reference)

    def test_layer_slice_range_is_distinct(self):
        with self.assertRaises(ColrLayerRangeError) as cm:
            render_proof(self.layer_font, "LOGO", 0, (0, 0, 100, 100))
        self.assertEqual(cm.exception.code, "COLR_LAYER_RANGE")
        self.assertIn("LayerList", cm.exception.reference)

    def test_layer_offset_out_of_range_is_distinct(self):
        with self.assertRaises(ColrProofError) as cm:
            render_proof(self.offset_font, "LOGO", 0, (0, 0, 100, 100))
        self.assertEqual(cm.exception.code, "COLR_REFERENCE_OUT_OF_RANGE")
        self.assertNotIsInstance(cm.exception, ColrLayerRangeError)

    def test_glyph_cycle_is_distinct_and_names_chain(self):
        # In the logo glyph order gid 1 == "OUT"; the injected cycle uses
        # base gids 1 <-> 2.
        with self.assertRaises(ColrGlyphCycleError) as cm:
            render_proof(self.cycle_font, "OUT", 0, (0, 0, 100, 100))
        self.assertEqual(cm.exception.code, "COLR_GLYPH_CYCLE")
        self.assertIn("1", cm.exception.reference)
        self.assertIn("2", cm.exception.reference)

    def test_missing_colr_table(self):
        from colr_proof.errors import FontOpenError
        with self.assertRaises(FontOpenError) as cm:
            render_proof(self.nocolr, ".notdef", 0, (0, 0, 100, 100))
        self.assertEqual(cm.exception.code, "FONT_OPEN_FAILED")

    def test_failure_returns_no_svg_and_process_recovers(self):
        # Repeated failures followed by valid renders in the same process.
        for bad, glyph in ((self.cycle_font, "OUT"),
                           (self.trunc_font, "LOGO"),
                           (self.layer_font, "LOGO")):
            with self.assertRaises(ColrProofError):
                render_proof(bad, glyph, 0, (0, 0, 100, 100))
            good = render_proof(self.logo, "LOGO", 0, (0, 0, 100, 100))
            self.assertTrue(good.lstrip().startswith("<svg"))
        # and again after the full failure loop
        svg = render_proof(self.logo, "LOGO", 1, (0, 0, 100, 100))
        self.assertIn("#00991A", svg)

    def test_cli_success_json_errors_and_exit_codes(self):
        env = os.environ.copy()
        # success to stdout
        proc = subprocess.run(
            [sys.executable, "-m", "colr_proof", self.logo, "LOGO", "0",
             "0,0,100,100"],
            cwd=DELIVERY, capture_output=True, text=True, env=env, timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(proc.stdout.lstrip().startswith("<svg"))
        # cycle -> exit 23 + JSON error on stderr
        proc = subprocess.run(
            [sys.executable, "-m", "colr_proof", self.cycle_font, "OUT", "0",
             "0,0,100,100"],
            cwd=DELIVERY, capture_output=True, text=True, env=env, timeout=120)
        self.assertEqual(proc.returncode, 23, proc.stderr)
        payload = json.loads(proc.stderr.strip().splitlines()[-1])
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error"]["code"], "COLR_GLYPH_CYCLE")
        self.assertEqual(payload["error"]["table"], "COLR")
        # truncation -> exit 20
        proc = subprocess.run(
            [sys.executable, "-m", "colr_proof", self.trunc_font, "LOGO", "0",
             "0,0,100,100"],
            cwd=DELIVERY, capture_output=True, text=True, env=env, timeout=120)
        self.assertEqual(proc.returncode, 20, proc.stderr)
        payload = json.loads(proc.stderr.strip().splitlines()[-1])
        self.assertEqual(payload["error"]["code"], "COLR_TRUNCATED")
        # bad palette -> exit 12; -o writes a complete file
        out_svg = os.path.join(self.tmp, "cli_out.svg")
        proc = subprocess.run(
            [sys.executable, "-m", "colr_proof", self.logo, "LOGO", "5",
             "0,0,100,100", "-o", out_svg],
            cwd=DELIVERY, capture_output=True, text=True, env=env, timeout=120)
        self.assertEqual(proc.returncode, 12, proc.stderr)
        self.assertFalse(os.path.exists(out_svg))
        proc = subprocess.run(
            [sys.executable, "-m", "colr_proof", self.logo, "LOGO", "0",
             "0,0,100,100", "-o", out_svg],
            cwd=DELIVERY, capture_output=True, text=True, env=env, timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        with open(out_svg, encoding="utf-8") as fh:
            self.assertTrue(fh.read().lstrip().startswith("<svg"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
