"""Tiny librsvg+cairo pixel probe used by optional visual tests.

The delivery environment ships ``librsvg-2.so.2``; tests skip when it is
absent so the suite stays portable.
"""

from __future__ import annotations

import ctypes
import ctypes.util
from typing import Optional, Tuple


def _load(name: str):
    try:
        return ctypes.CDLL(name)
    except OSError:
        return None


_rsvg = _load("librsvg-2.so.2") or _load(ctypes.util.find_library("rsvg-2") or "")
_cairo = _load("libcairo.so.2") or _load(ctypes.util.find_library("cairo") or "")


def librsvg_available() -> bool:
    return _rsvg is not None and _cairo is not None


class _Dim(ctypes.Structure):
    _fields_ = [("width", ctypes.c_int), ("height", ctypes.c_int),
                ("em", ctypes.c_double), ("ex", ctypes.c_double)]


if librsvg_available():
    _rsvg.rsvg_handle_new_from_data.restype = ctypes.c_void_p
    _rsvg.rsvg_handle_new_from_data.argtypes = [
        ctypes.c_char_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_void_p)]
    _rsvg.rsvg_handle_render_cairo.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    _rsvg.rsvg_handle_render_cairo.restype = ctypes.c_int
    _rsvg.rsvg_handle_get_dimensions.argtypes = [ctypes.c_void_p,
                                                 ctypes.POINTER(_Dim)]
    _cairo.cairo_image_surface_create.restype = ctypes.c_void_p
    _cairo.cairo_image_surface_create.argtypes = [ctypes.c_int, ctypes.c_int,
                                                  ctypes.c_int]
    _cairo.cairo_create.restype = ctypes.c_void_p
    _cairo.cairo_create.argtypes = [ctypes.c_void_p]
    _cairo.cairo_scale.argtypes = [ctypes.c_void_p, ctypes.c_double,
                                   ctypes.c_double]
    _cairo.cairo_image_surface_get_data.restype = ctypes.c_void_p
    _cairo.cairo_image_surface_get_data.argtypes = [ctypes.c_void_p]
    _cairo.cairo_image_surface_get_stride.restype = ctypes.c_int
    _cairo.cairo_image_surface_get_stride.argtypes = [ctypes.c_void_p]
    _cairo.cairo_destroy.argtypes = [ctypes.c_void_p]
    _cairo.cairo_surface_destroy.argtypes = [ctypes.c_void_p]


def render_rgba(svg: str, width: int, height: int,
                scale_to_fit: bool = False):
    """Render SVG string to an ARGB32 surface; return ``(w,h,stride,bytes)``
    where bytes is the raw BGRA buffer (kept alive via the returned tuple)."""
    if not librsvg_available():
        raise RuntimeError("librsvg unavailable")
    data = svg.encode("utf-8")
    handle = _rsvg.rsvg_handle_new_from_data(data, len(data), None)
    if not handle:
        raise RuntimeError("rsvg failed to parse SVG")
    dim = _Dim()
    _rsvg.rsvg_handle_get_dimensions(handle, ctypes.byref(dim))
    iw, ih = dim.width or width, dim.height or height
    surf = _cairo.cairo_image_surface_create(0, width, height)
    cr = _cairo.cairo_create(surf)
    if scale_to_fit and (width, height) != (iw, ih):
        _cairo.cairo_scale(cr, width / iw, height / ih)
    ok = _rsvg.rsvg_handle_render_cairo(handle, cr)
    if not ok:
        raise RuntimeError("rsvg render failed")
    ptr = _cairo.cairo_image_surface_get_data(surf)
    stride = _cairo.cairo_image_surface_get_stride(surf)
    buf = (ctypes.c_ubyte * (stride * height)).from_address(ptr)
    raw = bytes(buf)
    _cairo.cairo_destroy(cr)
    _cairo.cairo_surface_destroy(surf)
    return width, height, stride, raw


def pixel(rendered, x: int, y: int) -> Tuple[int, int, int, int]:
    w, h, stride, raw = rendered
    x = max(0, min(w - 1, int(x)))
    y = max(0, min(h - 1, int(y)))
    o = y * stride + x * 4
    b, g, r, a = raw[o:o + 4]
    return r, g, b, a
