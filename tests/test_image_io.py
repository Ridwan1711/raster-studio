import hashlib

import numpy as np
import pytest
from PIL import Image

from raster_studio.core import image_io
from raster_studio.core.errors import ImageLoadError, UnsupportedFormatError

from conftest import make_alpha_pattern, make_pattern


def test_png_roundtrip_is_exact(png_path, pattern, tmp_path):
    src, arr = image_io.load_image_rgba(png_path)
    assert arr.shape == (48, 64, 4)
    assert np.array_equal(arr, pattern)
    out = tmp_path / "out.png"
    image_io.save_png(arr, out)
    assert np.array_equal(np.array(Image.open(out)), pattern)


def test_original_bytes_preserved(png_path):
    src = image_io.load_source(png_path)
    raw = png_path.read_bytes()
    assert src.data == raw
    assert src.sha256 == hashlib.sha256(raw).hexdigest()
    assert src.width == 64 and src.height == 48


def test_alpha_values_preserved(alpha_png_path):
    _, arr = image_io.load_image_rgba(alpha_png_path)
    assert np.array_equal(arr, make_alpha_pattern())
    assert set(np.unique(arr[..., 3])) == set(range(256))


def test_decoded_array_is_readonly(png_path):
    _, arr = image_io.load_image_rgba(png_path)
    with pytest.raises(ValueError):
        arr[0, 0, 0] = 1


@pytest.mark.parametrize("fmt,ext,lossless", [
    ("JPEG", ".jpg", False), ("JPEG", ".jpeg", False), ("WEBP", ".webp", True),
    ("BMP", ".bmp", True), ("TIFF", ".tif", True), ("TIFF", ".tiff", True),
])
def test_supported_formats(tmp_path, fmt, ext, lossless):
    rgb = make_pattern(40, 30)[..., :3]
    p = tmp_path / f"img{ext}"
    kw = {"lossless": True} if fmt == "WEBP" else {}
    Image.fromarray(rgb, "RGB").save(p, format=fmt, **kw)
    src, arr = image_io.load_image_rgba(p)
    assert arr.shape == (30, 40, 4)
    assert (arr[..., 3] == 255).all()
    if lossless:
        assert np.array_equal(arr[..., :3], rgb)


def test_palette_with_transparency(tmp_path):
    img = Image.new("P", (4, 4))
    img.putpalette([255, 0, 0, 0, 255, 0] + [0] * 762)
    img.putpixel((0, 0), 1)
    img.info["transparency"] = 0
    p = tmp_path / "pal.png"
    img.save(p, transparency=0)
    _, arr = image_io.load_image_rgba(p)
    assert tuple(arr[0, 0]) == (0, 255, 0, 255)
    assert arr[1, 1, 3] == 0


def test_16bit_grayscale_scaled_and_warned(tmp_path):
    a = np.array([[0, 65535], [32768, 257]], dtype=np.uint16)
    p = tmp_path / "g16.png"
    Image.fromarray(a).save(p)
    src, arr = image_io.load_image_rgba(p)
    assert arr[0, 0, 0] == 0 and arr[0, 1, 0] == 255 and arr[1, 1, 0] == 1
    assert any("8 bits" in w for w in src.warnings)


def test_exif_orientation_reported_not_applied(tmp_path):
    img = Image.fromarray(make_pattern(20, 10)[..., :3], "RGB")
    exif = Image.Exif()
    exif[0x0112] = 6
    p = tmp_path / "rot.jpg"
    img.save(p, exif=exif)
    src, arr = image_io.load_image_rgba(p)
    assert src.exif_orientation == 6
    assert arr.shape[:2] == (10, 20)
    assert any("orientation" in w for w in src.warnings)


def test_unsupported_extension(tmp_path):
    p = tmp_path / "x.gif"
    Image.new("RGB", (2, 2)).save(p)
    with pytest.raises(UnsupportedFormatError):
        image_io.load_source(p)


def test_corrupt_file(tmp_path):
    p = tmp_path / "bad.png"
    p.write_bytes(b"not an image")
    with pytest.raises(ImageLoadError):
        image_io.load_source(p)


def test_missing_file(tmp_path):
    with pytest.raises(ImageLoadError):
        image_io.load_source(tmp_path / "nope.png")


def test_pixel_limit(tmp_path, monkeypatch):
    p = tmp_path / "big.png"
    Image.new("RGB", (100, 100)).save(p)
    monkeypatch.setattr(image_io, "MAX_PIXELS", 1000)
    with pytest.raises(ImageLoadError, match="safety limit"):
        image_io.load_source(p)
