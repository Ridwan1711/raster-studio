"""NumPy <-> QImage conversion and per-layer render caches."""

from __future__ import annotations

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage


def rgba_to_qimage(arr: np.ndarray) -> QImage:
    """Straight RGBA uint8 -> premultiplied ARGB32 QImage (deep copy, owns its data)."""
    arr = np.ascontiguousarray(arr)
    h, w = arr.shape[:2]
    img = QImage(arr.data, w, h, w * 4, QImage.Format.Format_RGBA8888)
    return img.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)


def qimage_to_rgba(img: QImage) -> np.ndarray:
    """Any QImage -> straight RGBA uint8 array (copy)."""
    img = img.convertToFormat(QImage.Format.Format_RGBA8888)
    w, h = img.width(), img.height()
    ptr = img.constBits()
    arr = np.frombuffer(ptr, np.uint8, count=img.bytesPerLine() * h).reshape(h, img.bytesPerLine())
    return arr[:, : w * 4].reshape(h, w, 4).copy()


class LayerImageCache:
    """Caches a QImage pyramid per (layer id, pixels, mask) so painting is cheap.

    Level 0 is full resolution. Level k is downscaled by 2**k with smooth
    filtering, used only when the view is zoomed out far enough that the
    reduction is not visible. Pixel-level zoom always uses level 0 with
    nearest-neighbour sampling.
    """

    def __init__(self) -> None:
        # Entries hold the arrays themselves (not id()) so identity checks
        # cannot be fooled by id reuse after garbage collection.
        self._entries: dict[str, tuple[object, object, bool, list[QImage]]] = {}

    def get(self, layer, level: int = 0) -> QImage:
        key = (layer.pixels, layer.mask, bool(layer.mask_enabled))
        entry = self._entries.get(layer.id)
        if entry is None or entry[0] is not key[0] or entry[1] is not key[1] or entry[2] != key[2]:
            arr = layer.pixels
            if layer.mask is not None and layer.mask_enabled:
                arr = np.array(arr)
                arr[..., 3] = (arr[..., 3].astype(np.uint16) * layer.mask // 255).astype(np.uint8)
            entry = (*key, [rgba_to_qimage(arr)])
            self._entries[layer.id] = entry
        levels = entry[3]
        while len(levels) <= level:
            prev = levels[-1]
            if prev.width() <= 64 or prev.height() <= 64:
                break
            levels.append(
                prev.scaled(
                    max(1, prev.width() // 2),
                    max(1, prev.height() // 2),
                    Qt.AspectRatioMode.IgnoreAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
        return levels[min(level, len(levels) - 1)]

    def prune(self, live_ids: set[str]) -> None:
        for lid in list(self._entries):
            if lid not in live_ids:
                del self._entries[lid]
