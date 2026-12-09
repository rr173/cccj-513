"""CPAL palette resolution.

A zero-based palette number selects one CPAL palette.  COLR palette indices
into that palette are resolved to ``#RRGGBB`` plus an opacity that multiplies
the CPAL entry alpha with the COLR record alpha.  The special index 0xFFFF
(the text foreground color) is rendered as opaque black per the proofing
contract.
"""

from __future__ import annotations

from typing import Tuple

from .colr_reader import FOREGROUND_PALETTE_INDEX
from .errors import ColrReferenceOutOfRangeError, PaletteIndexError


class Palette:
    def __init__(self, font, palette_index: int):
        if not isinstance(palette_index, int) or isinstance(palette_index, bool):
            raise PaletteIndexError(
                f"palette_index must be a zero-based integer, got "
                f"{palette_index!r}", table="CPAL",
            )
        if palette_index < 0:
            raise PaletteIndexError(
                f"palette_index must be zero-based and non-negative, got "
                f"{palette_index}", table="CPAL",
                reference=f"palette[{palette_index}]",
            )
        try:
            cpal = font["CPAL"]
        except Exception as exc:
            raise PaletteIndexError(
                f"Font has no usable CPAL table: {exc}", table="CPAL",
            ) from exc
        palettes = getattr(cpal, "palettes", None)
        if not palettes:
            raise PaletteIndexError("CPAL table contains no palettes", table="CPAL")
        if palette_index >= len(palettes):
            raise PaletteIndexError(
                f"Palette index {palette_index} is out of range: font defines "
                f"{len(palettes)} palette(s) (indices 0..{len(palettes) - 1})",
                table="CPAL", reference=f"CPAL.palettes[{palette_index}]",
            )
        self.index = palette_index
        self.entries = palettes[palette_index]
        self.num_entries = len(self.entries)

    def resolve(self, palette_index: int, alpha: float) -> Tuple[str, float]:
        """Return ``(hex_color, opacity)`` for a COLR color reference."""
        alpha = max(0.0, min(1.0, float(alpha)))
        if palette_index == FOREGROUND_PALETTE_INDEX:
            # Contract: the font foreground color is opaque black.
            return "#000000", alpha
        if palette_index < 0 or palette_index >= self.num_entries:
            raise ColrReferenceOutOfRangeError(
                f"COLR paletteIndex {palette_index} is outside the selected "
                f"CPAL palette {self.index} which has {self.num_entries} "
                f"entries (0..{self.num_entries - 1})",
                table="CPAL",
                reference=f"CPAL.palettes[{self.index}][{palette_index}]",
            )
        color = self.entries[palette_index]
        r = int(color.red)
        g = int(color.green)
        b = int(color.blue)
        cpal_alpha = int(color.alpha) / 255.0
        opacity = alpha * cpal_alpha
        return f"#{r:02X}{g:02X}{b:02X}", max(0.0, min(1.0, opacity))
