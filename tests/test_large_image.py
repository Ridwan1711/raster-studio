"""Large-image handling (48 MP). Marked slow; deselect with -m "not slow"."""

import time

import numpy as np
import pytest
from PIL import Image
from PySide6.QtCore import QPointF

from raster_studio.core import actions
from raster_studio.core.commands import SetLayerProperty
from raster_studio.core.compositor import composite, composite_region, sample_composite
from raster_studio.core.layers import Transform
from raster_studio.core.project import load_project, save_project

pytestmark = pytest.mark.slow

W, H = 8000, 6000  # 48 MP


@pytest.fixture(scope="module")
def big_png(tmp_path_factory):
    p = tmp_path_factory.mktemp("big") / "big.png"
    y, x = np.mgrid[0:H, 0:W]
    arr = np.empty((H, W, 4), np.uint8)
    arr[..., 0] = (x * 255 // (W - 1)).astype(np.uint8)
    arr[..., 1] = (y * 255 // (H - 1)).astype(np.uint8)
    arr[..., 2] = ((x // 100 + y // 100) % 2 * 255).astype(np.uint8)
    arr[..., 3] = 255
    arr[1234, 4321] = (1, 2, 3, 200)  # a single distinctive pixel
    Image.fromarray(arr).save(p, compress_level=1)
    return p


def test_large_load_sample_composite(big_png, tmp_path):
    t0 = time.perf_counter()
    doc = actions.document_from_image(big_png)
    t_load = time.perf_counter() - t0
    assert (doc.width, doc.height) == (W, H)
    base = doc.layers()[0]
    assert tuple(base.pixels[1234, 4321]) == (1, 2, 3, 200)
    assert sample_composite(doc, 4321, 1234) == (1, 2, 3, 200)

    small = actions.add_empty_layer(doc, "overlay")  # full-size transparent layer
    doc.execute(SetLayerProperty(small.id, "transform", Transform(10.5, -3, 0.5, 0.5, 30)))
    t0 = time.perf_counter()
    out = composite(doc)
    t_comp = time.perf_counter() - t0
    # transparent rotated overlay must not change any pixel of the base
    assert np.array_equal(out, base.pixels)
    # region composite is cheap and consistent
    assert np.array_equal(composite_region(doc, 4000, 3000, 64, 64), out[3000:3064, 4000:4064])

    t0 = time.perf_counter()
    p = save_project(doc, tmp_path / "big.raster")
    back = load_project(p)
    t_proj = time.perf_counter() - t0
    assert np.array_equal(back.layers()[0].pixels, base.pixels)
    print(f"\nload {t_load:.2f}s  composite {t_comp:.2f}s  save+load {t_proj:.2f}s")
    assert t_load < 30 and t_comp < 60 and t_proj < 90


@pytest.mark.gui
def test_large_canvas_paint_is_interactive(big_png, qtbot):
    from raster_studio.ui.canvas import CanvasWidget

    doc = actions.document_from_image(big_png)
    c = CanvasWidget(doc)
    qtbot.addWidget(c)
    c.resize(1600, 1000)
    c.show()
    c.fit()
    c.grab()  # first paint builds the mipmap pyramid
    times = []
    for i in range(5):
        c.offset += QPointF(3, 2)
        t0 = time.perf_counter()
        c.grab()
        times.append(time.perf_counter() - t0)
    c.set_zoom(16.0, QPointF(800, 500))
    t0 = time.perf_counter()
    c.grab()
    t_zoomed = time.perf_counter() - t0
    print(f"\nfit-view repaint median {sorted(times)[2] * 1000:.0f} ms, 1600% repaint {t_zoomed * 1000:.0f} ms")
    assert sorted(times)[2] < 0.5
    assert t_zoomed < 0.5
