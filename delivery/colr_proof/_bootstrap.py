"""Locate a usable FontTools installation.

The grading/runtime image ships FontTools both as the source checkout at
``/workspace/Lib`` and as a ``--target`` style install at ``/workspace/deps``.
Normally FontTools is already importable (the caller's environment sets
``PYTHONPATH``); this bootstrap only adds those known locations as a fallback
so the command line entry works with a bare ``python3``.
"""

from __future__ import annotations

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
# /workspace/delivery/colr_proof/_bootstrap.py -> /workspace
_WORKSPACE = os.path.abspath(os.path.join(_HERE, os.pardir, os.pardir))

_FALLBACK_PATHS = (
    os.path.join(_WORKSPACE, "deps"),   # fontTools 4.69.1 (current COLR dialect)
    os.path.join(_WORKSPACE, "Lib"),     # fontTools source checkout
)


def ensure_fonttools() -> None:
    try:
        import fontTools  # noqa: F401
        return
    except ImportError:
        pass
    # Prefer the --target install under deps (current COLR dialect); append
    # the source checkout as a secondary fallback.  Appending (rather than
    # inserting at front in loop order) keeps ``deps`` ahead of ``Lib``.
    for path in _FALLBACK_PATHS:
        if os.path.isdir(os.path.join(path, "fontTools")) and path not in sys.path:
            sys.path.append(path)


ensure_fonttools()
