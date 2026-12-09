#!/usr/bin/env python3
"""Top-level convenience entry for the ``colr_proof`` package.

The maintained package lives at ``/workspace/delivery/colr_proof`` (the
delivery directory is the import root used by the task test runner).

Two modes work:

* ``python3 /workspace/colr_proof.py FONT GLYPH PALETTE VIEWPORT ...`` runs
  the command line interface;
* ``import colr_proof`` with ``/workspace`` on ``sys.path`` (this file
  shadows the package directory) transparently exposes the real package's
  public API by aliasing this module's ``__path__`` at the delivery package.
"""

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_DELIVERY = os.path.join(_HERE, "delivery")
_PKG_INIT = os.path.join(_DELIVERY, "colr_proof", "__init__.py")

if __name__ == "__main__":
    if os.path.isdir(_DELIVERY) and _DELIVERY not in sys.path:
        sys.path.insert(0, _DELIVERY)
    from colr_proof.__main__ import main  # noqa: E402

    if __name__ == "__main__":
        raise SystemExit(main())
else:
    # Imported as ``colr_proof`` from /workspace: make this module behave as
    # the delivery package so relative submodule imports resolve, then run
    # the real package __init__ in this module's namespace.
    if os.path.isfile(_PKG_INIT):
        _pkg_dir = os.path.join(_DELIVERY, "colr_proof")
        __path__ = [_pkg_dir]  # type: ignore[name-defined]
        # This shim is loaded as the top-level module ``colr_proof``; tell the
        # import machinery that it behaves as the ``colr_proof`` package so
        # the real __init__'s relative imports (``from . import ...``) work.
        globals()["__package__"] = "colr_proof"
        with open(_PKG_INIT, encoding="utf-8") as _fh:
            exec(compile(_fh.read(), _PKG_INIT, "exec"), globals())
