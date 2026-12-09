################################################
platefont: Per code point plate font assembly
################################################

.. rubric:: Overview:
   :heading-level: 2

:mod:`fontTools.platefont` builds a standalone "plate" TrueType font from
several identified source fonts and a usage manifest.

A normal font merge lets the file order decide which glyph wins for a whole
font, but cannot choose a different source for each Unicode code point.  The
plate builder takes, for every needed code point, an ordered list of allowed
sources and selects the first source that can deliver the glyph completely,
including every component the glyph references inside that same source.

Only the selected code points appear in the output character map.  Each
selected glyph keeps the outline, horizontal advance width and left side
bearing of its chosen source glyph; composite glyphs are flattened to simple
contours during assembly so a component is always interpreted using the
definitions of the source that owns the referencing glyph, even when the
component's own stand alone character is sourced elsewhere.  Glyph numbers in
different source fonts are never treated as related.

The input fonts must be static, non colour, unhinted TrueType fonts sharing
the same units per em.  Simple outlines, integer translation composites,
point aligned composites and multi level references are supported; component
scaling, hinting, text shaping and metrics supplied by components are out of
scope.

Manifest
========

The manifest is a JSON document.  Source paths may be embedded in the
``sources`` object or supplied on the command line / through the API.  Each
``codepoints`` entry pairs a code point (an integer or ``"U+XXXX"`` string)
with its ordered source preference::

    {
      "sources": {
        "foundry-a": "fonts/a.ttf",
        "foundry-b": "fonts/b.ttf"
      },
      "codepoints": [
        {"codepoint": "U+0041", "sources": ["foundry-a", "foundry-b"]},
        {"codepoint": 66,         "sources": ["foundry-b"]},
        {"codepoint": "U+1F600", "sources": ["foundry-a"]}
      ]
    }

Library
=======

.. autofunction:: fontTools.platefont.build_plate_font

The returned report is a JSON-serialisable dictionary.  It summarises the
build, lists every source and whether it was usable, records each distinct
glyph level damage found, and gives, per code point, every attempted source
in priority order together with the final selection or an ``unfulfilled``
status.  Code points without any legal candidate are reported separately and
omitted from the output character map rather than aborting the build.

Damage isolation
================

Two failure layers are kept apart:

* Font level damage (a bad sfnt magic, or an unreadable directory, character
  map or glyph location table) makes a source unusable; every candidate from
  that source is skipped and the next source is tried.
* Glyph level damage (a truncated outline, an out of range component index,
  an invalid point reference or a component cycle) only invalidates glyphs
  that depend on the bad record.  Independent glyphs of the same font stay
  selectable, and a component shared by several characters forces each
  dependent character to re-select on its own.

Reading a damaged font leaves no process-wide state, so a later build in the
same interpreter runs normally.

Command line
============

The same functionality is available as a ``fonttools`` subcommand::

    fonttools platefont \\
        --source foundry-a=fonts/a.ttf \\
        --source foundry-b=fonts/b.ttf \\
        --manifest manifest.json \\
        --output plate.ttf \\
        --report report.json

Without ``--report`` the selection report is printed to standard output.

.. automodule:: fontTools.platefont.manifest
   :members:

.. automodule:: fontTools.platefont.source
   :members:

.. automodule:: fontTools.platefont.glyfparse
   :members:
