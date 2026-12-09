"""Headless, deterministic layer compositor.

Used for export, pixel sampling of the composite, comparison and the
CLI/MCP. The GUI renders with QPainter for interactivity; both follow the
same rules (see :mod:`raster_studio.core.layers` for group semantics), and
``tests/test_gui_render.py`` checks that they agree.

Math: W3C Compositing and Blending Level 1, separable blend modes, source-over,
computed in float32 premultiplied alpha. Layers are resampled in
premultiplied space so transparent edges do not produce dark halos.
Untransformed or integer-translated layers are copied, not resampled, so
their pixels are reproduced exactly.

Memory: the canvas is processed in horizontal strips (``strip_rows``), so a
large canvas never needs a full-size float buffer.
"""

from __future__ import annotations

import math

import cv2
import numpy as np

from .document import Document
from .layers import BlendMode, RasterLayer, transformed_bounds

DEFAULT_STRIP_ROWS = 512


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


def _layer_region_premul(
    layer: RasterLayer, x0: int, y0: int, w: int, h: int
) -> tuple[np.ndarray, np.ndarray] | None:
    """Return (premultiplied rgb, alpha) of ``layer`` over canvas rect, or None if empty."""
    bx0, by0, bx1, by1 = transformed_bounds(layer.transform, layer.width, layer.height)
    if bx1 <= x0 or by1 <= y0 or bx0 >= x0 + w or by0 >= y0 + h:
        return None

    px = layer.pixels
    alpha_scale = None
    if layer.mask is not None and layer.mask_enabled:
        alpha_scale = layer.mask

    if layer.transform.is_integer_translation:
        tx, ty = int(layer.transform.x), int(layer.transform.y)
        # intersection in canvas coords
        cx0, cy0 = max(x0, tx), max(y0, ty)
        cx1, cy1 = min(x0 + w, tx + layer.width), min(y0 + h, ty + layer.height)
        if cx1 <= cx0 or cy1 <= cy0:
            return None
        src = px[cy0 - ty : cy1 - ty, cx0 - tx : cx1 - tx].astype(np.float32) / 255.0
        a = src[..., 3]
        if alpha_scale is not None:
            a = a * (alpha_scale[cy0 - ty : cy1 - ty, cx0 - tx : cx1 - tx].astype(np.float32) / 255.0)
        rgb = np.zeros((h, w, 3), np.float32)
        alpha = np.zeros((h, w), np.float32)
        rgb[cy0 - y0 : cy1 - y0, cx0 - x0 : cx1 - x0] = src[..., :3] * a[..., None]
        alpha[cy0 - y0 : cy1 - y0, cx0 - x0 : cx1 - x0] = a
        return rgb, alpha

    # General affine: resample premultiplied RGBA. Only the part of the
    # layer that can reach this canvas rect is converted (bounded memory).
    m_full = layer.transform.matrix(layer.width, layer.height)
    inv = np.linalg.inv(m_full)
    rect = np.array([[x0, y0, 1], [x0 + w, y0, 1], [x0, y0 + h, 1], [x0 + w, y0 + h, 1]], dtype=np.float64)
    lp = rect @ inv.T
    lx0 = max(0, int(math.floor(lp[:, 0].min())) - 2)
    ly0 = max(0, int(math.floor(lp[:, 1].min())) - 2)
    lx1 = min(layer.width, int(math.ceil(lp[:, 0].max())) + 2)
    ly1 = min(layer.height, int(math.ceil(lp[:, 1].max())) + 2)
    if lx1 <= lx0 or ly1 <= ly0:
        return None
    f = px[ly0:ly1, lx0:lx1].astype(np.float32) / 255.0
    a = f[..., 3]
    if alpha_scale is not None:
        a = a * (alpha_scale[ly0:ly1, lx0:lx1].astype(np.float32) / 255.0)
    premul = np.dstack([f[..., :3] * a[..., None], a])
    crop = np.array([[1, 0, lx0], [0, 1, ly0], [0, 0, 1]], dtype=np.float64)
    m = m_full @ crop
    shift = np.array([[1, 0, -x0], [0, 1, -y0], [0, 0, 1]], dtype=np.float64)
    m2 = (shift @ m)[:2]
    # OpenCV maps pixel centers; our matrix maps continuous coords where
    # pixel (i, j) covers [i, i+1). Convert: p_cv = p - 0.5 on both sides.
    half = np.array([[1, 0, 0.5], [0, 1, 0.5], [0, 0, 1]], dtype=np.float64)
    unhalf = np.array([[1, 0, -0.5], [0, 1, -0.5], [0, 0, 1]], dtype=np.float64)
    m_cv = (unhalf @ np.vstack([m2, [0, 0, 1]]) @ half)[:2]
    interp = cv2.INTER_LINEAR
    warped = cv2.warpAffine(
        premul, m_cv, (w, h), flags=interp, borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0, 0)
    )
    if warped.ndim == 2:  # 1-pixel-wide edge case
        warped = warped.reshape(h, w, 4)
    return warped[..., :3], warped[..., 3]


def composite_region(
    doc: Document,
    x0: int,
    y0: int,
    w: int,
    h: int,
    *,
    layers: list[tuple[RasterLayer, float]] | None = None,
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
        region = _layer_region_premul(layer, x0, y0, w, h)
        if region is None:
            continue
        cs_p, a_s = region
        if opacity < 1.0:
            cs_p = cs_p * opacity
            a_s = a_s * opacity
        if layer.blend_mode == BlendMode.NORMAL:
            cb = cs_p + cb * (1.0 - a_s)[..., None]
        else:
            with np.errstate(divide="ignore", invalid="ignore"):
                cs = np.where(a_s[..., None] > 0, cs_p / np.maximum(a_s, 1e-12)[..., None], 0.0)
                cbs = np.where(ab[..., None] > 0, cb / np.maximum(ab, 1e-12)[..., None], 0.0)
            mixed = _blend(layer.blend_mode, np.clip(cbs, 0, 1), np.clip(cs, 0, 1))
            cb = (
                cs_p * (1.0 - ab)[..., None]
                + cb * (1.0 - a_s)[..., None]
                + (a_s * ab)[..., None] * mixed
            )
        ab = a_s + ab * (1.0 - a_s)
    return _to_straight_uint8(cb, ab)


def _to_straight_uint8(c: np.ndarray, a: np.ndarray) -> np.ndarray:
    out = np.zeros(c.shape[:2] + (4,), np.uint8)
    a_c = np.clip(a, 0.0, 1.0)
    with np.errstate(divide="ignore", invalid="ignore"):
        straight = np.where(a_c[..., None] > 0, c / np.maximum(a_c, 1e-12)[..., None], 0.0)
    out[..., :3] = np.clip(np.rint(straight * 255.0), 0, 255).astype(np.uint8)
    out[..., 3] = np.clip(np.rint(a_c * 255.0), 0, 255).astype(np.uint8)
    return out


def composite(doc: Document, *, strip_rows: int = DEFAULT_STRIP_ROWS) -> np.ndarray:
    """Composite the whole canvas, strip by strip, into straight RGBA uint8."""
    out = np.zeros((doc.height, doc.width, 4), np.uint8)
    stack = doc.effective_layers()
    for y in range(0, doc.height, strip_rows):
        h = min(strip_rows, doc.height - y)
        out[y : y + h] = composite_region(doc, 0, y, doc.width, h, layers=stack)
    return out


def sample_composite(doc: Document, x: int, y: int) -> tuple[int, int, int, int]:
    if not (0 <= x < doc.width and 0 <= y < doc.height):
        raise ValueError(f"Pixel ({x}, {y}) is outside the {doc.width}x{doc.height} canvas")
    px = composite_region(doc, x, y, 1, 1)[0, 0]
    return int(px[0]), int(px[1]), int(px[2]), int(px[3])
