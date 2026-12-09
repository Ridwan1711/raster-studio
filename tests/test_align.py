import cv2
import numpy as np
import pytest

from raster_studio.core.align import AlignmentError, estimate_alignment
from raster_studio.core.commands import AddLayer
from raster_studio.core.compositor import composite_region
from raster_studio.core.document import Document
from raster_studio.core.layers import RasterLayer, Transform


def textured(w=320, h=240, seed=3):
    rng = np.random.default_rng(seed)
    img = np.zeros((h, w, 3), np.uint8)
    for _ in range(120):
        x, y = rng.integers(0, w), rng.integers(0, h)
        r = int(rng.integers(4, 20))
        color = tuple(int(c) for c in rng.integers(0, 256, 3))
        if rng.random() < 0.5:
            cv2.rectangle(img, (int(x), int(y)), (int(x) + r, int(y) + r // 2), color, -1)
        else:
            cv2.circle(img, (int(x), int(y)), r, color, -1)
    return np.dstack([img, np.full((h, w), 255, np.uint8)])


def test_recovers_known_similarity_transform():
    base = textured()
    ref = RasterLayer(name="ref", pixels=base)
    # The moving layer is a crop of the reference taken at (30, 20).
    crop = base[20:200, 30:280].copy()
    mov = RasterLayer(name="mov", pixels=crop)
    result = estimate_alignment(ref, mov)
    assert abs(result.transform.x - 30) < 0.5
    assert abs(result.transform.y - 20) < 0.5
    assert abs(result.transform.rotation) < 0.3
    assert abs(result.transform.scale_x - 1) < 0.01
    assert result.inliers >= 12


def test_recovers_rotation_and_scale():
    base = textured(400, 300, seed=5)
    ref = RasterLayer(name="ref", pixels=base)
    # Render the reference through a known transform into a new layer, then
    # align that layer back: the estimated transform must invert it.
    d = Document(400, 300)
    d.execute(AddLayer(RasterLayer(name="r", pixels=base, transform=Transform(10, 6, 0.9, 0.9, 8))))
    rendered = composite_region(d, 0, 0, 400, 300)
    rendered[..., 3] = 255
    mov = RasterLayer(name="mov", pixels=rendered)
    res = estimate_alignment(ref, mov)
    # composing: mov drawn with res.transform should map back onto base
    d2 = Document(400, 300)
    d2.execute(AddLayer(RasterLayer(name="m", pixels=rendered, transform=res.transform)))
    assert abs(res.transform.rotation + 8) < 0.5
    assert abs(res.transform.scale_x - 1 / 0.9) < 0.02
    back = composite_region(d2, 0, 0, 400, 300).astype(int)
    center = (slice(100, 200), slice(130, 270))
    err = np.abs(back[center][..., :3] - base[center][..., :3].astype(int))
    assert np.median(err) <= 2  # round trip lands on the original pixels


def test_flat_image_fails_honestly():
    flat = np.zeros((100, 100, 4), np.uint8)
    flat[..., 3] = 255
    with pytest.raises(AlignmentError):
        estimate_alignment(RasterLayer(name="a", pixels=flat), RasterLayer(name="b", pixels=flat.copy()))
