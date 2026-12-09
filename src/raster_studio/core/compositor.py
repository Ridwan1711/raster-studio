"""Headless, deterministic layer compositor.

Used for export, pixel sampling of the composite, comparison and the
CLI/MCP. The GUI renders with QPainter for interactivity; both follow the
same rules (see :mod:`raster_studio.core.layers` for group semantics), and
``tests/test_gui.py::test_gui_render_matches_compositor`` checks that they
agree.

Math: W3C Compositing and Blending Level 1, separable blend modes,
source-over, computed in float32 with premultiplied alpha. Transformed
layers are resampled (bilinear) in premultiplied space so transparent edges
do not produce dark halos. Untransformed or integer-translated layers are
copied, not resampled, so their pixels are reproduced exactly.

Known limitation: strong downscaling (< 50 %) of a layer uses bilinear
sampling and can alias; area-averaged resampling is planned.

Performance/memory:

* Only the part of each layer that has visible content (alpha > 0) and that
  overlaps the requested region is processed.
* The canvas is composited in horizontal strips on a thread pool, so a
  large canvas never needs a full-size float buffer.
* A transformed layer is premultiplied once per :func:`composite` call into
  a 16-bit buffer (8 bytes/pixel of its content box) shared by all strips.
"""

from __future__ import annotations

import math
import os
import weakref
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np

from .document import Document
from .layers import BlendMode, RasterLayer

DEFAULT_STRIP_ROWS = 256

# id(array) -> (weak reference to the array, bbox). Arrays are unhashable,
# so identity is checked through the weak reference.
_bbox_cache: dict[int, tuple[weakref.ref, tuple[int, int, int, int] | None]] = {}


def content_bbox(pixels: np.ndarray) -> tuple[int, int, int, int] | None:
    """``(x0, y0, x1, y1)`` of pixels with alpha > 0 (exclusive end), or None if empty.

    Cached per (immutable) pixel array.
    """
    hit = _bbox_cache.get(id(pixels))
    if hit is not None and hit[0]() is pixels:
        return hit[1]
    a = pixels[..., 3]
    rows = np.flatnonzero(a.any(axis=1))
    if rows.size == 0:
        box = None
    else:
        cols = np.flatnonzero(a[rows[0] : rows[-1] + 1].any(axis=0))
        box = (int(cols[0]), int(rows[0]), int(cols[-1]) + 1, int(rows[-1]) + 1)
    if not pixels.flags.writeable:  # only immutable arrays can be cached safely
        key = id(pixels)
        _bbox_cache[key] = (weakref.ref(pixels, lambda _r, k=key: _bbox_cache.pop(k, None)), box)
    return box


def _blend(mode: BlendMode, cb: np.ndarray, cs: np.ndarray) -> np.ndarray:
    """Separable blend function B(Cb, Cs) on straight colors in [0, 1]."""
    if mode == BlendMode.MULTIPLY:
        return cb * cs
    if mode == BlendMode.SCREEN:
        return cb + cs - cb * cs
    if mode == BlendMode.OVERLAY:
        return np.where(cb <= 0.5, 2.0 * cb * cs, 1.0 - 2.0 * (1.0 - cb) * (1.0 - cs))
    if mode == BlendMode.DARKEN:
        return np.minimum(cb, cs)
    if mode == BlendMode.LIGHTEN:
        return np.maximum(cb, cs)
    if mode == BlendMode.DIFFERENCE:
        return np.abs(cb - cs)
    return cs


def _premul_u16(pixels: np.ndarray, mask: np.ndarray | None) -> np.ndarray:
    """Straight RGBA uint8 -> premultiplied RGBA uint16 (alpha 0..65535)."""
    a = pixels[..., 3].astype(np.uint32) * 257  # 0..65535
    if mask is not None:
        a = (a * mask.astype(np.uint32) + 127) // 255
    out = np.empty(pixels.shape, np.uint16)
    for c in range(3):
        out[..., c] = (pixels[..., c].astype(np.uint32) * a + 127) // 255
    out[..., 3] = a
    return out


class _Prepared:
    """Per-composite cache of premultiplied buffers for transformed layers."""

    def __init__(self) -> None:
        self._data: dict[str, tuple[int, int, np.ndarray]] = {}

    def get(self, layer: RasterLayer, box: tuple[int, int, int, int]) -> tuple[int, int, np.ndarray]:
        hit = self._data.get(layer.id)
        if hit is None:
            bx0, by0, bx1, by1 = box
            mask = None
            if layer.mask is not None and layer.mask_enabled:
                mask = layer.mask[by0:by1, bx0:bx1]
            hit = (bx0, by0, _premul_u16(layer.pixels[by0:by1, bx0:bx1], mask))
            self._data[layer.id] = hit
        return hit


_HALF = np.array([[1, 0, 0.5], [0, 1, 0.5], [0, 0, 1]], dtype=np.float64)
_UNHALF = np.array([[1, 0, -0.5], [0, 1, -0.5], [0, 0, 1]], dtype=np.float64)


def _layer_region(
    layer: RasterLayer, x0: int, y0: int, w: int, h: int, prepared: _Prepared | None
) -> tuple[int, int, np.ndarray, np.ndarray] | None:
    """Premultiplied (rgb, alpha) float32 of ``layer`` inside the canvas rect.

    Returns ``(ox, oy, rgb, alpha)`` where ``ox, oy`` is the offset of the
    returned patch inside the requested rect, or None if nothing overlaps.
    """
    box = content_bbox(layer.pixels)
    if box is None:
        return None
    use_mask = layer.mask is not None and layer.mask_enabled

    if layer.transform.is_integer_translation:
        tx, ty = int(layer.transform.x), int(layer.transform.y)
        cx0, cy0 = max(x0, tx + box[0]), max(y0, ty + box[1])
        cx1, cy1 = min(x0 + w, tx + box[2]), min(y0 + h, ty + box[3])
        if cx1 <= cx0 or cy1 <= cy0:
            return None
        src = layer.pixels[cy0 - ty : cy1 - ty, cx0 - tx : cx1 - tx]
        a = src[..., 3].astype(np.float32)
        a *= 1.0 / 255.0
        if use_mask:
            a *= layer.mask[cy0 - ty : cy1 - ty, cx0 - tx : cx1 - tx].astype(np.float32) * (1.0 / 255.0)
        rgb = src[..., :3].astype(np.float32)
        rgb *= (a * (1.0 / 255.0))[..., None]
        return cx0 - x0, cy0 - y0, rgb, a

    m_full = layer.transform.matrix(layer.width, layer.height)
    # Canvas bounds of the content box, clipped to the requested rect.
    bx0, by0, bx1, by1 = box
    corners = np.array([[bx0, by0, 1], [bx1, by0, 1], [bx0, by1, 1], [bx1, by1, 1]], dtype=np.float64) @ m_full.T
    px0 = max(x0, int(math.floor(corners[:, 0].min())) - 1)
    py0 = max(y0, int(math.floor(corners[:, 1].min())) - 1)
    px1 = min(x0 + w, int(math.ceil(corners[:, 0].max())) + 1)
    py1 = min(y0 + h, int(math.ceil(corners[:, 1].max())) + 1)
    if px1 <= px0 or py1 <= py0:
        return None
    pw, ph = px1 - px0, py1 - py0

    if prepared is not None:
        ox, oy, premul = prepared.get(layer, box)
    else:
        # Single-region request (e.g. sampling one pixel): convert only the
        # part of the layer that can reach the patch.
        inv = np.linalg.inv(m_full)
        rect = np.array([[px0, py0, 1], [px1, py0, 1], [px0, py1, 1], [px1, py1, 1]], dtype=np.float64)
        lp = rect @ inv.T
        lx0 = max(bx0, int(math.floor(lp[:, 0].min())) - 2)
        ly0 = max(by0, int(math.floor(lp[:, 1].min())) - 2)
        lx1 = min(bx1, int(math.ceil(lp[:, 0].max())) + 2)
        ly1 = min(by1, int(math.ceil(lp[:, 1].max())) + 2)
        if lx1 <= lx0 or ly1 <= ly0:
            return None
        mask = layer.mask[ly0:ly1, lx0:lx1] if use_mask else None
        ox, oy, premul = lx0, ly0, _premul_u16(layer.pixels[ly0:ly1, lx0:lx1], mask)

    crop = np.array([[1, 0, ox], [0, 1, oy], [0, 0, 1]], dtype=np.float64)
    shift = np.array([[1, 0, -px0], [0, 1, -py0], [0, 0, 1]], dtype=np.float64)
    # OpenCV addresses pixel centres; our coordinates have pixel (i, j)
    # covering [i, i+1): convert on both sides.
    m_cv = (_UNHALF @ shift @ m_full @ crop @ _HALF)[:2]
    warped = cv2.warpAffine(
        premul, m_cv, (pw, ph), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0, 0)
    )
    warped = warped.reshape(ph, pw, 4).astype(np.float32)
    warped *= 1.0 / 65535.0
    return px0 - x0, py0 - y0, warped[..., :3], warped[..., 3]


def composite_region(
    doc: Document,
    x0: int,
    y0: int,
    w: int,
    h: int,
    *,
    layers: list[tuple[RasterLayer, float]] | None = None,
    _prepared: _Prepared | None = None,
) -> np.ndarray:
    """Composite a canvas rectangle into straight-alpha RGBA uint8."""
    if w <= 0 or h <= 0:
        raise ValueError("Region must have positive size")
    stack = doc.effective_layers() if layers is None else layers
    cb = np.zeros((h, w, 3), np.float32)  # premultiplied backdrop color
    ab = np.zeros((h, w), np.float32)
    for layer, opacity in stack:
        if opacity <= 0:
            continue
        region = _layer_region(layer, x0, y0, w, h, _prepared)
        if region is None:
            continue
        ox, oy, cs_p, a_s = region
        ph, pw = a_s.shape
        if opacity < 1.0:
            cs_p *= opacity
            a_s *= opacity
        cbv = cb[oy : oy + ph, ox : ox + pw]
        abv = ab[oy : oy + ph, ox : ox + pw]
        inv_as = 1.0 - a_s
        if layer.blend_mode == BlendMode.NORMAL:
            cbv *= inv_as[..., None]
            cbv += cs_p
        else:
            with np.errstate(divide="ignore", invalid="ignore"):
                cs = np.where(a_s[..., None] > 0, cs_p / np.maximum(a_s, 1e-12)[..., None], 0.0)
                cbs = np.where(abv[..., None] > 0, cbv / np.maximum(abv, 1e-12)[..., None], 0.0)
            mixed = _blend(layer.blend_mode, np.clip(cbs, 0, 1), np.clip(cs, 0, 1))
            new = cs_p * (1.0 - abv)[..., None] + cbv * inv_as[..., None] + (a_s * abv)[..., None] * mixed
            cbv[...] = new
        abv *= inv_as
        abv += a_s
    return _to_straight_uint8(cb, ab)


def _to_straight_uint8(c: np.ndarray, a: np.ndarray) -> np.ndarray:
    out = np.empty(c.shape[:2] + (4,), np.uint8)
    np.clip(a, 0.0, 1.0, out=a)
    inv = np.zeros_like(a)
    np.divide(255.0, a, out=inv, where=a > 0)
    c *= inv[..., None]
    c += 0.5
    np.clip(c, 0, 255, out=c)
    out[..., :3] = c  # truncation after +0.5 == round half up
    a *= 255.0
    a += 0.5
    out[..., 3] = a
    return out


def composite(doc: Document, *, strip_rows: int = DEFAULT_STRIP_ROWS, workers: int | None = None) -> np.ndarray:
    """Composite the whole canvas into straight RGBA uint8."""
    out = np.empty((doc.height, doc.width, 4), np.uint8)
    stack = doc.effective_layers()
    prepared = _Prepared()
    # Prepare shared buffers up front so worker threads only read them.
    for layer, opacity in stack:
        box = content_bbox(layer.pixels)
        if opacity > 0 and box is not None and not layer.transform.is_integer_translation:
            prepared.get(layer, box)

    def run(y: int) -> None:
        h = min(strip_rows, doc.height - y)
        out[y : y + h] = composite_region(doc, 0, y, doc.width, h, layers=stack, _prepared=prepared)

    rows = range(0, doc.height, strip_rows)
    n = workers if workers is not None else min(8, os.cpu_count() or 1)
    if n <= 1 or len(rows) <= 1:
        for y in rows:
            run(y)
    else:
        with ThreadPoolExecutor(max_workers=n) as ex:
            list(ex.map(run, rows))
    return out


def sample_composite(doc: Document, x: int, y: int) -> tuple[int, int, int, int]:
    if not (0 <= x < doc.width and 0 <= y < doc.height):
        raise ValueError(f"Pixel ({x}, {y}) is outside the {doc.width}x{doc.height} canvas")
    px = composite_region(doc, x, y, 1, 1)[0, 0]
    return int(px[0]), int(px[1]), int(px[2]), int(px[3])
