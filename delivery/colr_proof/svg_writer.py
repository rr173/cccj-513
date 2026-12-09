"""Render a materialized COLRv1 paint tree to a compact, standalone SVG.

Mapping rules
--------------
* The whole proof is wrapped in ``matrix(1 0 0 -1 0 0)`` so font design
  coordinates (Y-up) map to SVG coordinates (Y-down); the SVG ``viewBox`` is
  exactly the requested design-unit viewport, so everything outside it is
  cropped and the background stays transparent.
* Every COLR transform becomes a nested SVG ``<g transform="matrix(...)">``
  (COLR Affine2x3 ``(xx,yx,xy,yy,dx,dy)`` is SVG matrix
  ``(a,b,c,d,e,f) = (xx,yx,xy,yy,dx,dy)``; translations use
  ``translate(dx dy)``).
* Every ``PaintGlyph`` becomes a ``<g clip-path="url(#cp<gid>)">`` whose
  clipPath holds the glyph outline (simple or decomposed composite).  The
  child paint subtree is rendered inside that clip, which reproduces nested
  outline clipping.
* Solid / gradient leaves paint a cover rectangle inside the active clip
  chain; the rectangle is sized from the clip bounds mapped into the leaf
  coordinate space, so no fixed oversized geometry is required.
* The three-point PAD linear gradient is converted to an equivalent ordinary
  SVG user-space linear gradient: with v = p1-p0 and rotation vector
  r = p2-p0, the gradient axis endpoint is p3 = p0 + (v - proj_r(v)), the
  orthogonal component of v relative to r.  The stop parameter is identical
  to the COLR definition (color projects along lines parallel to p0p2).
* ``PaintColrGlyph`` references and structurally identical repeated subtrees
  are emitted once into ``<defs>`` and instantiated with ``<use>``.  Each
  reference site keeps its own transforms and ancestor clips, so the same
  sub-glyph at two positions renders twice under its local clipping.
"""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from .colr_reader import PaintNode
from .outline import OutlineStore
from .palette import Palette

# Matrix tuple: (a, b, c, d, e, f), mapping (x, y) ->
# (a*x + c*y + e, b*x + d*y + f) -- exactly the SVG matrix() convention.
Mat = Tuple[float, float, float, float, float, float]
IDENTITY: Mat = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)

SHAREABLE_KINDS = {"layers", "glyph", "transform", "translate"}


def fmt(value, digits: int = 6) -> str:
    """Compact numeric formatting: integers stay integer-like."""
    if value is None:
        return ""
    if isinstance(value, int):
        return str(value)
    f = float(value)
    if f == 0.0:
        return "0"
    if abs(f - round(f)) < 1e-9:
        return str(int(round(f)))
    s = f"{f:.{digits}f}".rstrip("0").rstrip(".")
    return s or "0"


def mat_mul(a: Mat, b: Mat) -> Mat:
    """Return a * b (apply b first, then a)."""
    return (
        a[0] * b[0] + a[2] * b[1],
        a[1] * b[0] + a[3] * b[1],
        a[0] * b[2] + a[2] * b[3],
        a[1] * b[2] + a[3] * b[3],
        a[0] * b[4] + a[2] * b[5] + a[4],
        a[1] * b[4] + a[3] * b[5] + a[5],
    )


def mat_inv(m: Mat) -> Mat:
    a, b, c, d, e, f = m
    det = a * d - b * c
    if abs(det) < 1e-15:
        # Non-singular transforms are guaranteed by the input contract; this
        # is only a defensive fallback.
        return IDENTITY
    inv_det = 1.0 / det
    return (
        d * inv_det,
        -b * inv_det,
        -c * inv_det,
        a * inv_det,
        (c * f - d * e) * inv_det,
        (b * e - a * f) * inv_det,
    )


def map_point(m: Mat, p: Tuple[float, float]) -> Tuple[float, float]:
    x, y = p
    return (m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5])


def map_rect_aabb(m: Mat, rect: Tuple[float, float, float, float]
                  ) -> Tuple[float, float, float, float]:
    x0, y0, x1, y1 = rect
    corners = [map_point(m, (x0, y0)), map_point(m, (x1, y0)),
               map_point(m, (x1, y1)), map_point(m, (x0, y1))]
    xs = [p[0] for p in corners]
    ys = [p[1] for p in corners]
    return (min(xs), min(ys), max(xs), max(ys))


class SvgWriter:
    def __init__(self, outlines: OutlineStore, palette: Palette,
                 viewport: Tuple[float, float, float, float]):
        self.outlines = outlines
        self.palette = palette
        self.viewport = viewport

        self.defs: List[str] = []
        self.clip_ids: Dict[int, str] = {}
        self.grad_ids: Dict[Tuple, str] = {}
        self._grad_counter = 0
        self.bg_ids: Dict[int, str] = {}
        self.frag_key_ids: Dict[Tuple, str] = {}
        self._frag_counter = 0
        self.key_cache: Dict[int, Tuple] = {}
        self.shared_keys: set = set()

    # ------------------------------------------------------------- keys/sharing
    def key_of(self, node: PaintNode) -> Tuple:
        cached = self.key_cache.get(id(node))
        if cached is None:
            cached = node.canonical_key()
            self.key_cache[id(node)] = cached
        return cached

    def prepare_sharing(self, root: PaintNode) -> None:
        counts: Dict[Tuple, int] = {}
        seen: set = set()

        def walk(n: PaintNode) -> None:
            # Count distinct parse sites in the inline tree.  ColrGlyph
            # targets are emitted as dedicated ``bg<gid>`` fragments and are
            # not re-counted through their many call sites here; structurally
            # identical but distinct records still share one canonical key.
            if id(n) in seen:
                return
            seen.add(id(n))
            key = self.key_of(n)
            counts[key] = counts.get(key, 0) + 1
            for ch in n.children:
                walk(ch)
            if n.child is not None:
                walk(n.child)
            if n.kind == "colr_glyph" and n.target_root is not None:
                walk(n.target_root)

        walk(root)
        self.shared_keys = {
            key for key, count in counts.items()
            if count >= 2 and key[0] in SHAREABLE_KINDS
        }

    # ------------------------------------------------------------- defs registry
    def clip_id(self, gid: int) -> str:
        cid = self.clip_ids.get(gid)
        if cid is not None:
            return cid
        cid = f"cp{gid}"
        self.clip_ids[gid] = cid
        d = self.outlines.path_d(gid)
        self.defs.append(
            f'<clipPath id="{cid}"><path d="{d}"/></clipPath>'
        )
        return cid

    def gradient_id(self, node: PaintNode) -> str:
        key = self.key_of(node)
        gid = self.grad_ids.get(key)
        if gid is not None:
            return gid
        gid = f"gr{self._grad_counter}"
        self._grad_counter += 1
        self.grad_ids[key] = gid

        (p0, p1, p2) = node.points
        x0, y0 = p0
        x1, y1 = p1
        x2, y2 = p2
        vx, vy = x1 - x0, y1 - y0
        rx, ry = x2 - x0, y2 - y0
        rl2 = rx * rx + ry * ry
        # Orthogonal component of v relative to the rotation vector r.
        proj = (vx * rx + vy * ry) / rl2
        wx = vx - proj * rx
        wy = vy - proj * ry
        px3, py3 = x0 + wx, y0 + wy

        stops_xml = []
        for stop in node.stops:
            color, opacity = self.palette.resolve(stop.palette_index, stop.alpha)
            # F2DOT14 decoding carries ~6e-5 quantization noise; opacity is
            # authored at human precision, so render at 4 decimals.
            op = (f' stop-opacity="{fmt(opacity, 4)}"'
                  if opacity < 0.999999 else "")
            stops_xml.append(
                f'<stop offset="{fmt(stop.offset)}" stop-color="{color}"{op}/>'
            )
        self.defs.append(
            f'<linearGradient id="{gid}" gradientUnits="userSpaceOnUse" '
            f'x1="{fmt(x0)}" y1="{fmt(y0)}" x2="{fmt(px3)}" y2="{fmt(py3)}">'
            f'{"".join(stops_xml)}</linearGradient>'
        )
        return gid

    def bg_fragment(self, gid: int, root: PaintNode) -> str:
        fid = self.bg_ids.get(gid)
        if fid is not None:
            return fid
        fid = f"bg{gid}"
        self.bg_ids[gid] = fid
        markup = self.render(root, IDENTITY, [], root_id=fid)
        self.defs.append(markup)
        return fid

    def shared_fragment(self, node: PaintNode) -> str:
        key = self.key_of(node)
        fid = self.frag_key_ids.get(key)
        if fid is not None:
            return fid
        fid = f"fr{self._frag_counter}"
        self._frag_counter += 1
        self.frag_key_ids[key] = fid
        markup = self.render(node, IDENTITY, [], root_id=fid)
        self.defs.append(markup)
        return fid

    @staticmethod
    def _use(fid: str) -> str:
        return f'<use href="#{fid}" xlink:href="#{fid}"/>'

    # ------------------------------------------------------------- cover geometry
    def _cover_rect(self, ctm_leaf: Mat,
                    clips: List[Tuple[Optional[Tuple[float, float, float, float]],
                                      Mat]]) -> Tuple[float, float, float, float]:
        root_rects = []
        for bounds, ctm_clip in clips:
            if bounds is not None:
                root_rects.append(map_rect_aabb(ctm_clip, bounds))
        if not root_rects:
            b = 1_000_000.0
            return (-b, -b, b, b)
        rx0 = min(r[0] for r in root_rects)
        ry0 = min(r[1] for r in root_rects)
        rx1 = max(r[2] for r in root_rects)
        ry1 = max(r[3] for r in root_rects)
        leaf = map_rect_aabb(mat_inv(ctm_leaf), (rx0, ry0, rx1, ry1))
        pad = 0.01 * max(1.0, leaf[2] - leaf[0], leaf[3] - leaf[1])
        return (leaf[0] - pad, leaf[1] - pad, leaf[2] + pad, leaf[3] + pad)

    def _rect(self, node: PaintNode, ctm: Mat, clips, fill: str) -> str:
        x0, y0, x1, y1 = self._cover_rect(ctm, clips)
        return (f'<rect x="{fmt(x0)}" y="{fmt(y0)}" '
                f'width="{fmt(x1 - x0)}" height="{fmt(y1 - y0)}" fill="{fill}"/>')

    # ------------------------------------------------------------- recursion
    def render(self, node: PaintNode, ctm: Mat, clips,
               root_id: Optional[str] = None, inline: bool = False) -> str:
        # PaintColrGlyph always instantiates the shared base-glyph fragment;
        # call-site transforms/clips are supplied by the surrounding markup.
        if node.kind == "colr_glyph":
            return self._use(self.bg_fragment(node.target_glyph_id,
                                              node.target_root))

        # Factor structurally repeated composite subtrees into defs/use.
        if root_id is None and not inline and node.kind in SHAREABLE_KINDS \
                and self.key_of(node) in self.shared_keys:
            return self._use(self.shared_fragment(node))

        id_attr = f' id="{root_id}"' if root_id else ""

        if node.kind == "layers":
            inner = "".join(self.render(ch, ctm, clips) for ch in node.children)
            return f"<g{id_attr}>{inner}</g>"

        if node.kind == "solid":
            color, opacity = self.palette.resolve(node.palette_index, node.alpha)
            if opacity < 0.999999:
                fill_attr = f'fill="{color}" fill-opacity="{fmt(opacity, 4)}"'
            else:
                fill_attr = f'fill="{color}"'
            x0, y0, x1, y1 = self._cover_rect(ctm, clips)
            return (f'<rect x="{fmt(x0)}" y="{fmt(y0)}" '
                    f'width="{fmt(x1 - x0)}" height="{fmt(y1 - y0)}" '
                    f'{fill_attr}/>')

        if node.kind == "gradient":
            gid = self.gradient_id(node)
            x0, y0, x1, y1 = self._cover_rect(ctm, clips)
            return (f'<rect x="{fmt(x0)}" y="{fmt(y0)}" '
                    f'width="{fmt(x1 - x0)}" height="{fmt(y1 - y0)}" '
                    f'fill="url(#{gid})"/>')

        if node.kind == "glyph":
            cid = self.clip_id(node.glyph_id)
            bounds = self.outlines.bounds(node.glyph_id)
            child_clips = clips + [(bounds, ctm)]
            child = self.render(node.child, ctm, child_clips)
            return f'<g clip-path="url(#{cid})"{id_attr}>{child}</g>'

        if node.kind == "transform":
            m = node.matrix
            svg_m = f"matrix({fmt(m[0])} {fmt(m[1])} {fmt(m[2])} {fmt(m[3])} {fmt(m[4])} {fmt(m[5])})"
            child_ctm = mat_mul(ctm, m)
            child = self.render(node.child, child_ctm, clips)
            return f'<g transform="{svg_m}"{id_attr}>{child}</g>'

        if node.kind == "translate":
            m: Mat = (1.0, 0.0, 0.0, 1.0, float(node.dx), float(node.dy))
            child_ctm = mat_mul(ctm, m)
            child = self.render(node.child, child_ctm, clips)
            return (f'<g transform="translate({fmt(node.dx)} {fmt(node.dy)})"'
                    f'{id_attr}>{child}</g>')

        raise ValueError(f"Cannot render unsupported paint kind {node.kind!r}")

    # ------------------------------------------------------------- document
    def build(self, root: PaintNode, entry_gid: int,
              glyph_name: str) -> str:
        self.prepare_sharing(root)
        body = self.render(root, IDENTITY, [], inline=True)

        vx0, vy0, vx1, vy1 = self.viewport
        w = vx1 - vx0
        h = vy1 - vy0
        if w <= 0 or h <= 0:
            from .errors import ColrMalformedError
            raise ColrMalformedError(
                f"Viewport must have positive width/height, got "
                f"{self.viewport}", table="SVG", reference="viewport",
            )
        viewBox = f"{fmt(vx0)} {fmt(-vy1)} {fmt(w)} {fmt(h)}"
        # Stable, compact id namespace marker (also helps cache-free debugging).
        doc = (
            '<svg xmlns="http://www.w3.org/2000/svg" '
            'xmlns:xlink="http://www.w3.org/1999/xlink" '
            f'viewBox="{viewBox}" width="{fmt(w)}" height="{fmt(h)}">'
            f'<defs>{"".join(self.defs)}</defs>'
            '<g transform="matrix(1 0 0 -1 0 0)">'
            f'{body}'
            '</g></svg>'
        )
        return doc


def render_svg(model, outlines: OutlineStore, palette: Palette,
               root: PaintNode, viewport: Tuple[float, float, float, float],
               entry_gid: int, glyph_name: str) -> str:
    writer = SvgWriter(outlines, palette, viewport)
    return writer.build(root, entry_gid, glyph_name)


def svg_byte_size(svg: str) -> int:
    return len(svg.encode("utf-8"))
