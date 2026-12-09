"""Public Python proofing entry point.

The core call is::

    svg = render_proof(
        "/path/to/font.ttf",
        glyph_name=" emblem ",
        palette_index=0,
        viewport=(x_min, y_min, x_max, y_max),  # font design units, Y-up
    )

It returns a complete, standalone static SVG string.  All failures are
:class:`colr_proof.errors.ColrProofError` subclasses with a stable ``code``
and a ``table``/``reference`` locator; on failure no SVG is returned.
"""

from __future__ import annotations

import os
from typing import Sequence, Tuple, Union

from . import _bootstrap  # noqa: F401  (must run before fontTools imports)
from .colr_reader import ColrModel, read_raw_table
from .errors import (
    ColrProofError,
    GlyphNotFoundError,
    PaletteIndexError,
)
from .outline import OutlineStore
from .palette import Palette
from .svg_writer import render_svg

Viewport = Union[Sequence[float], str]

__all__ = [
    "render_proof",
    "render_colr_proof",
    "render_colr_svg",
    "proof_glyph",
    "colr_glyph_to_svg",
    "render_proof_to_file",
    "parse_viewport",
]


def parse_viewport(viewport: Viewport, *, xywh: bool = False
                   ) -> Tuple[float, float, float, float]:
    """Normalize a viewport to corner coordinates ``(x0, y0, x1, y1)``.

    A sequence of four numbers is interpreted as corners by default; pass
    ``xywh=True`` for ``(x, y, width, height)``.  A string is comma separated
    four numbers (same interpretation).
    """
    if isinstance(viewport, str):
        parts = [p.strip() for p in viewport.replace(";", ",").split(",") if p.strip()]
        if len(parts) != 4:
            raise ColrProofError(
                f"Viewport must contain four comma-separated numbers, got "
                f"{viewport!r}", table="SVG", reference="viewport",
            )
        try:
            values = [float(p) for p in parts]
        except ValueError as exc:
            raise ColrProofError(
                f"Viewport contains a non-numeric value: {viewport!r}",
                table="SVG", reference="viewport",
            ) from exc
    else:
        try:
            values = [float(v) for v in viewport]
        except (TypeError, ValueError) as exc:
            raise ColrProofError(
                f"Viewport must be four numbers, got {viewport!r}",
                table="SVG", reference="viewport",
            ) from exc
        if len(values) != 4:
            raise ColrProofError(
                f"Viewport must have exactly four values, got {len(values)}",
                table="SVG", reference="viewport",
            )
    x, y, a, b = values
    import math
    if not all(math.isfinite(v) for v in values):
        raise ColrProofError("Viewport coordinates must be finite numbers",
                             table="SVG", reference="viewport")
    if xywh:
        w, h = a, b
        if w <= 0 or h <= 0:
            raise ColrProofError(
                f"Viewport width/height must be positive, got width={w}, "
                f"height={h}", table="SVG", reference="viewport",
            )
        return (x, y, x + w, y + h)
    x0, y0, x1, y1 = x, y, a, b
    if x1 <= x0 or y1 <= y0:
        raise ColrProofError(
            f"Viewport corners must satisfy x1>x0 and y1>y0, got "
            f"({x0},{y0},{x1},{y1})", table="SVG", reference="viewport",
        )
    return (x0, y0, x1, y1)


def render_proof(
    font_path: Union[str, os.PathLike],
    glyph_name: str,
    palette_index: int = 0,
    viewport: Viewport = (0.0, 0.0, 1000.0, 1000.0),
    *,
    viewport_xywh: bool = False,
) -> str:
    """Render one COLRv1 glyph of ``font_path`` to a standalone SVG string.

    Parameters
    ----------
    font_path:
        Path to a static TrueType (.ttf) font containing a COLRv1 table in
        the supported dialect.
    glyph_name:
        Name of the COLRv1 base glyph to proof (the key used by the font's
        glyph order / cmap-independent glyph names).
    palette_index:
        Zero-based CPAL palette number.
    viewport:
        ``(x_min, y_min, x_max, y_max)`` rectangle in font design units
        (Y-up).  Content outside is cropped; undrawn areas are transparent.
        Use ``viewport_xywh=True`` to pass ``(x, y, width, height)``.

    Returns
    -------
    str
        A complete ``<svg>...</svg>`` document (UTF-8 text).

    Raises
    ------
    ColrProofError
        With a distinguishable ``code`` (see :mod:`colr_proof.errors`) for
        unreadable fonts, missing glyphs/palettes, truncated COLR records,
        out-of-range layer/table references and sub-glyph cycles.
    """
    if not isinstance(glyph_name, str) or not glyph_name:
        raise GlyphNotFoundError(
            f"glyph_name must be a non-empty string, got {glyph_name!r}",
            table="COLR",
        )
    vp = parse_viewport(viewport, xywh=viewport_xywh)

    path = os.fspath(font_path)
    raw, font = read_raw_table(path, "COLR")
    try:
        glyph_order = list(font.getGlyphOrder())
        if glyph_name not in glyph_order:
            raise GlyphNotFoundError(
                f"Glyph {glyph_name!r} is not in the font glyph order "
                f"({len(glyph_order)} glyphs)",
                table="glyf", reference=f"glyphName={glyph_name!r}",
            )
        glyph_id = glyph_order.index(glyph_name)

        model = ColrModel(raw, num_glyphs=len(glyph_order))
        model.parse_directories()
        root = model.root_for_glyph(glyph_id, glyph_name)

        palette = Palette(font, palette_index)
        outlines = OutlineStore(font)

        svg = render_svg(
            model=model,
            outlines=outlines,
            palette=palette,
            root=root,
            viewport=vp,
            entry_gid=glyph_id,
            glyph_name=glyph_name,
        )

        # Final well-formedness guard: never hand back a broken document.
        import xml.etree.ElementTree as ET
        try:
            ET.fromstring(svg)
        except ET.ParseError as exc:
            raise ColrProofError(
                f"Generated SVG failed XML well-formedness check: {exc}",
                table="SVG",
            ) from exc
        return svg
    finally:
        try:
            font.close()
        except Exception:
            pass


# Descriptive aliases for callers that prefer an explicit name.
render_colr_proof = render_proof
render_colr_svg = render_proof
proof_glyph = render_proof
colr_glyph_to_svg = render_proof
render = render_proof
export_colr_svg = render_proof
colr_proof_glyph = render_proof


def render_proof_result(
    font_path: Union[str, os.PathLike],
    glyph_name: str,
    palette_index: int = 0,
    viewport: Viewport = (0.0, 0.0, 1000.0, 1000.0),
    *,
    viewport_xywh: bool = False,
) -> dict:
    """Non-raising variant: returns ``{"ok": True, "svg": ..., "bytes": n}``
    or ``{"ok": False, "error": {code, type, table, message, reference,
    offset}}``.  This is the structured "distinguishable failure result"
    for callers that prefer result objects over exceptions."""
    try:
        svg = render_proof(
            font_path, glyph_name, palette_index, viewport,
            viewport_xywh=viewport_xywh,
        )
        return {"ok": True, "svg": svg, "bytes": len(svg.encode("utf-8"))}
    except ColrProofError as exc:
        return exc.to_dict()


def render_proof_to_file(
    font_path: Union[str, os.PathLike],
    glyph_name: str,
    palette_index: int,
    viewport: Viewport,
    output_path: Union[str, os.PathLike],
    *,
    viewport_xywh: bool = False,
) -> str:
    """Render and write the SVG to ``output_path`` (UTF-8, no BOM).

    The SVG is fully rendered and validated before any file is written, so a
    failure never leaves a partial output file at ``output_path``.  Returns
    the output path as a string.
    """
    svg = render_proof(
        font_path, glyph_name, palette_index, viewport,
        viewport_xywh=viewport_xywh,
    )
    out = os.fspath(output_path)
    with open(out, "w", encoding="utf-8", newline="") as fh:
        fh.write(svg)
    return out
