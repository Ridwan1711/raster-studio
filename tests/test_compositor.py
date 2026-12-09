import numpy as np
import pytest

from raster_studio.core.commands import AddLayer, SetLayerProperty, GroupLayers
from raster_studio.core.compositor import composite, composite_region, sample_composite
from raster_studio.core.document import Document
from raster_studio.core.layers import BlendMode, RasterLayer, Transform

from conftest import make_alpha_pattern, make_pattern


def solid(w, h, rgba):
    a = np.zeros((h, w, 4), np.uint8)
    a[:] = rgba
    return a


def single(arr, **kw):
    d = Document(arr.shape[1], arr.shape[0])
    d.execute(AddLayer(RasterLayer(name="l", pixels=arr, **kw)))
    return d


def test_identity_is_exact():
    arr = make_pattern(70, 33)
    assert np.array_equal(composite(single(arr)), arr)


def test_alpha_identity_is_exact():
    arr = make_alpha_pattern()
    out = composite(single(arr))
    vis = arr[..., 3] > 0
    assert np.array_equal(out[..., 3], arr[..., 3])
    # Straight color survives premultiply/unpremultiply except where alpha is
    # tiny and color is mathematically ambiguous (alpha < 8 allows +-? rounding).
    diff = np.abs(out[..., :3].astype(int) - arr[..., :3].astype(int))[vis]
    assert diff.max() == 0


def test_strips_match_single_pass():
    arr = make_pattern(50, 130)
    d = single(arr)
    d.execute(AddLayer(RasterLayer(name="top", pixels=make_alpha_pattern(50, 130), opacity=0.6,
                                   blend_mode=BlendMode.MULTIPLY)))
    a = composite(d, strip_rows=7)
    b = composite_region(d, 0, 0, 50, 130)
    assert np.array_equal(a, b)


def test_integer_translation_exact():
    arr = make_pattern(10, 10)
    d = Document(20, 20)
    d.execute(AddLayer(RasterLayer(name="l", pixels=arr, transform=Transform(5, 3))))
    out = composite(d)
    assert np.array_equal(out[3:13, 5:15], arr)
    assert (out[:3] == 0).all() and (out[:, :5] == 0).all()


def test_negative_translation_clips():
    arr = make_pattern(10, 10)
    d = Document(10, 10)
    d.execute(AddLayer(RasterLayer(name="l", pixels=arr, transform=Transform(-4, -2))))
    assert np.array_equal(composite(d)[:8, :6], arr[2:, 4:])


def test_opacity():
    d = single(solid(4, 4, (200, 100, 50, 255)), opacity=0.5)
    px = sample_composite(d, 1, 1)
    assert px == (200, 100, 50, 128)


def test_normal_over():
    d = single(solid(2, 2, (0, 0, 255, 255)))
    d.execute(AddLayer(RasterLayer(name="t", pixels=solid(2, 2, (255, 0, 0, 255)), opacity=0.25)))
    assert sample_composite(d, 0, 0) == (64, 0, 191, 255)


@pytest.mark.parametrize("mode,expected", [
    (BlendMode.MULTIPLY, (100, 41, 0)),
    (BlendMode.SCREEN, (255, 214, 200)),
    (BlendMode.DIFFERENCE, (155, 154, 200)),
    (BlendMode.DARKEN, (100, 51, 0)),
    (BlendMode.LIGHTEN, (255, 204, 200)),
])
def test_blend_modes_opaque(mode, expected):
    d = single(solid(2, 2, (255, 204, 0, 255)))
    d.execute(AddLayer(RasterLayer(name="t", pixels=solid(2, 2, (100, 51, 200, 255)), blend_mode=mode)))
    r, g, b, a = sample_composite(d, 0, 0)
    assert a == 255
    for got, exp in zip((r, g, b), expected):
        assert abs(got - exp) <= 1


def test_blend_over_transparent_is_source():
    d = Document(2, 2)
    d.execute(AddLayer(RasterLayer(name="t", pixels=solid(2, 2, (100, 51, 200, 255)), blend_mode=BlendMode.MULTIPLY)))
    assert sample_composite(d, 0, 0) == (100, 51, 200, 255)


def test_hidden_and_group_opacity():
    d = single(solid(2, 2, (0, 0, 0, 255)))
    top = RasterLayer(name="t", pixels=solid(2, 2, (255, 255, 255, 255)))
    d.execute(AddLayer(top))
    g = GroupLayers([top.id])
    d.execute(g)
    d.execute(SetLayerProperty(g.group.id, "opacity", 0.5))
    assert sample_composite(d, 0, 0)[0] in (127, 128)
    d.execute(SetLayerProperty(g.group.id, "visible", False))
    assert sample_composite(d, 0, 0) == (0, 0, 0, 255)


def test_mask_applies_to_alpha():
    mask = np.zeros((2, 2), np.uint8)
    mask[0, 0] = 255
    mask[0, 1] = 128
    d = single(solid(2, 2, (10, 20, 30, 255)), mask=mask)
    assert sample_composite(d, 0, 0) == (10, 20, 30, 255)
    assert sample_composite(d, 1, 0) == (10, 20, 30, 128)
    assert sample_composite(d, 0, 1)[3] == 0
    layer = d.raster_layers()[0]
    d.execute(SetLayerProperty(layer.id, "mask_enabled", False))
    assert sample_composite(d, 0, 1) == (10, 20, 30, 255)


def test_no_dark_halo_when_scaling():
    """Upscaling a white shape on transparent must not produce grey edges."""
    arr = np.zeros((8, 8, 4), np.uint8)
    arr[2:6, 2:6] = (255, 255, 255, 255)
    d = Document(32, 32)
    d.execute(AddLayer(RasterLayer(name="l", pixels=arr, transform=Transform(12, 12, 4.0, 4.0))))
    out = composite(d)
    vis = out[..., 3] > 0
    assert vis.any()
    assert out[..., :3][vis].min() >= 254  # premultiplied resampling keeps color


def test_rotation_180_matches_flip():
    arr = make_pattern(9, 7)
    d = Document(9, 7)
    d.execute(AddLayer(RasterLayer(name="l", pixels=arr, transform=Transform(rotation=180))))
    out = composite(d)
    assert np.array_equal(out, arr[::-1, ::-1])


def test_sample_out_of_bounds():
    with pytest.raises(ValueError):
        sample_composite(single(make_pattern(4, 4)), 4, 0)
