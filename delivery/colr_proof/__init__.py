"""colr_proof — static SVG proofing for COLRv1 TrueType glyphs.

Public entry point::

    from colr_proof import render_proof
    svg = render_proof("font.ttf", "Emblem", 0, (0, 0, 1280, 1280))

See ``README.md`` in the delivery directory for the full contract and the
command line interface.
"""

from . import _bootstrap  # noqa: F401  (ensures a usable FontTools is on sys.path)
from .api import (
    colr_glyph_to_svg,
    colr_proof_glyph,
    export_colr_svg,
    parse_viewport,
    proof_glyph,
    render,
    render_colr_proof,
    render_colr_svg,
    render_proof,
    render_proof_result,
    render_proof_to_file,
)
from .errors import (
    ColrGlyphCycleError,
    ColrLayerRangeError,
    ColrMalformedError,
    ColrPaintCycleError,
    ColrProofError,
    ColrReferenceOutOfRangeError,
    ColrTruncatedError,
    EXIT_CODES,
    FontOpenError,
    GlyphNotFoundError,
    PaletteIndexError,
    UnsupportedColrError,
    exit_code_for,
)

__version__ = "1.0.0"

__all__ = [
    "render_proof",
    "render_proof_result",
    "render_proof_to_file",
    "render_colr_proof",
    "render_colr_svg",
    "proof_glyph",
    "colr_glyph_to_svg",
    "render",
    "export_colr_svg",
    "colr_proof_glyph",
    "parse_viewport",
    "ColrProofError",
    "FontOpenError",
    "GlyphNotFoundError",
    "PaletteIndexError",
    "UnsupportedColrError",
    "ColrTruncatedError",
    "ColrReferenceOutOfRangeError",
    "ColrLayerRangeError",
    "ColrGlyphCycleError",
    "ColrPaintCycleError",
    "ColrMalformedError",
    "EXIT_CODES",
    "exit_code_for",
    "__version__",
]
