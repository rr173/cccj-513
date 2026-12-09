"""Distinguishable failure types for the COLRv1 SVG proofing entry point.

Every failure raised by :func:`colr_proof.render_proof` is a
:class:`ColrProofError` subclass.  The ``code`` attribute is a stable,
machine-readable identifier; ``table`` names the SFNT table that could not
be used (always ``"COLR"`` for draw-record problems, but also ``"CPAL"`` /
``"glyf"`` when outline or palette data is involved) and ``reference`` is a
human/ machine-readable locator such as
``"BaseGlyphList[3].paintOffset@0x.. -> Paint@0x.."``.

No partial SVG is ever returned when one of these is raised.  The entry point
is stateless across calls, so a failure in one process call never poisons a
later call for a valid font.
"""

from __future__ import annotations

from typing import Any, Optional


class ColrProofError(Exception):
    """Base class for all proofing failures.

    ``code`` is a stable string that callers can branch on without importing
    the concrete exception classes (though importing them is also fine).
    """

    code = "COLR_PROOF_ERROR"

    def __init__(
        self,
        message: str,
        *,
        table: str = "COLR",
        reference: Optional[str] = None,
        offset: Optional[int] = None,
        detail: Any = None,
    ) -> None:
        super().__init__(message)
        self.table = table
        self.reference = reference
        self.offset = offset
        self.detail = detail

    def to_dict(self) -> dict:
        return {
            "ok": False,
            "error": {
                "code": self.code,
                "type": type(self).__name__,
                "table": self.table,
                "message": str(self),
                "reference": self.reference,
                "offset": None if self.offset is None else int(self.offset),
            },
        }

    def __str__(self) -> str:  # pragma: no cover - trivial
        loc = []
        if self.table:
            loc.append(f"table {self.table}")
        if self.reference:
            loc.append(f"reference {self.reference}")
        if self.offset is not None:
            loc.append(f"offset 0x{int(self.offset):x}")
        suffix = f" [{'; '.join(loc)}]" if loc else ""
        return f"{super().__str__()}{suffix}"


class FontOpenError(ColrProofError):
    """The input path is missing, not a readable SFNT/TrueType font, or the
    required tables cannot be opened."""

    code = "FONT_OPEN_FAILED"


class GlyphNotFoundError(ColrProofError):
    """The requested COLR glyph name does not exist in the font's glyph order
    or has no COLRv1 BaseGlyphList record."""

    code = "GLYPH_NOT_FOUND"


class PaletteIndexError(ColrProofError):
    """The zero-based palette number is outside the CPAL palette array."""

    code = "PALETTE_INDEX_OUT_OF_RANGE"


class UnsupportedColrError(ColrProofError):
    """The font uses a COLR feature outside the supported proofing scope
    (COLRv0-only data, ClipList, variable Paint* formats, unknown paint
    format, ...)."""

    code = "UNSUPPORTED_COLR"


class ColrTruncatedError(ColrProofError):
    """A COLR draw record (header, BaseGlyphList record, LayerList entry,
    Paint table or nested ColorLine/ColorStop array) is cut off by the end
    of the COLR table bytes."""

    code = "COLR_TRUNCATED"


class ColrReferenceOutOfRangeError(ColrProofError):
    """An offset or layer index in the COLR bytes points outside the table or
    outside the referenced array (a layer reference cannot be used)."""

    code = "COLR_REFERENCE_OUT_OF_RANGE"


class ColrLayerRangeError(ColrReferenceOutOfRangeError):
    """A ``PaintColrLayers`` slice (``firstLayerIndex + numLayers``) exceeds
    the LayerList ``LayerCount``."""

    code = "COLR_LAYER_RANGE"


class ColrGlyphCycleError(ColrProofError):
    """``PaintColrGlyph`` sub-glyph references form a cycle."""

    code = "COLR_GLYPH_CYCLE"


class ColrPaintCycleError(ColrProofError):
    """Paint-table offsets form a cycle (malformed draw graph)."""

    code = "COLR_PAINT_CYCLE"


class ColrMalformedError(ColrProofError):
    """A structurally present record violates the supported input contract
    (for example a degenerate gradient reference triangle)."""

    code = "COLR_MALFORMED"


# Exit codes used by the command line wrapper; distinct failure classes get
# distinct non-zero codes so shell/CI callers can tell failures apart.
EXIT_CODES = {
    FontOpenError: 10,
    GlyphNotFoundError: 11,
    PaletteIndexError: 12,
    UnsupportedColrError: 13,
    ColrTruncatedError: 20,
    ColrLayerRangeError: 21,
    ColrReferenceOutOfRangeError: 22,
    ColrGlyphCycleError: 23,
    ColrPaintCycleError: 24,
    ColrMalformedError: 25,
    ColrProofError: 30,
}


def exit_code_for(exc: BaseException) -> int:
    for cls in type(exc).__mro__:
        if cls in EXIT_CODES:
            return EXIT_CODES[cls]
    return 1
