"""Image import/export with explicit fidelity bookkeeping.

Design rules (see docs/ARCHITECTURE.md, "Fidelity"):

* The original file bytes are kept verbatim in :class:`SourceImage` so the
  source is always recoverable byte-for-byte, whatever happens to the
  working copy.
* The working copy is an 8-bit straight-alpha RGBA ``numpy`` array. Any
  information that conversion cannot represent (16-bit depth, CMYK, extra
  animation frames, EXIF orientation, ICC profile) is reported in
  ``SourceImage.warnings``; it is never dropped silently.
* EXIF orientation is *not* applied automatically: pixels are shown as
  stored in the file, and the orientation tag is reported.
"""

from __future__ import annotations

import hashlib
import io
import os
import warnings
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image, ImageFile

from .errors import ImageLoadError, UnsupportedFormatError

SUPPORTED_EXTENSIONS: frozenset[str] = frozenset(
    {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
)
SUPPORTED_FORMATS: frozenset[str] = frozenset({"PNG", "JPEG", "WEBP", "BMP", "TIFF", "MPO"})

#: Hard limit against decompression bombs. 400 MP is far beyond normal
#: illustration sizes but still bounded (400 MP RGBA = 1.6 GB).
MAX_PIXELS: int = int(os.environ.get("RASTER_STUDIO_MAX_PIXELS", 400_000_000))

ImageFile.LOAD_TRUNCATED_IMAGES = False


@dataclass(frozen=True)
class SourceImage:
    """An imported original, kept immutable and byte-exact."""

    id: str
    filename: str
    format: str
    mode: str
    width: int
    height: int
    sha256: str
    data: bytes = field(repr=False)
    path: str | None = None
    has_icc_profile: bool = False
    exif_orientation: int | None = None
    frame_count: int = 1
    warnings: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        """JSON-friendly metadata (without the raw bytes)."""
        return {
            "id": self.id,
            "filename": self.filename,
            "path": self.path,
            "format": self.format,
            "mode": self.mode,
            "width": self.width,
            "height": self.height,
            "sha256": self.sha256,
            "byte_size": len(self.data),
            "has_icc_profile": self.has_icc_profile,
            "exif_orientation": self.exif_orientation,
            "frame_count": self.frame_count,
            "warnings": list(self.warnings),
        }


def is_supported_path(path: str | os.PathLike[str]) -> bool:
    return Path(path).suffix.lower() in SUPPORTED_EXTENSIONS


def _open(data: bytes) -> Image.Image:
    Image.MAX_IMAGE_PIXELS = MAX_PIXELS
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            img = Image.open(io.BytesIO(data))
    except Image.DecompressionBombError as exc:
        raise ImageLoadError(
            f"Image exceeds the {MAX_PIXELS:,} pixel safety limit "
            "(set RASTER_STUDIO_MAX_PIXELS to raise it)."
        ) from exc
    except Exception as exc:  # Pillow raises several unrelated types
        raise ImageLoadError(f"Cannot decode image: {exc}") from exc
    if img.width * img.height > MAX_PIXELS:
        raise ImageLoadError(
            f"Image is {img.width}x{img.height}, above the {MAX_PIXELS:,} pixel safety limit "
            "(set RASTER_STUDIO_MAX_PIXELS to raise it)."
        )
    if img.format not in SUPPORTED_FORMATS:
        raise UnsupportedFormatError(f"Unsupported image format: {img.format}")
    return img


def source_from_bytes(data: bytes, filename: str, path: str | None = None) -> SourceImage:
    """Build a :class:`SourceImage` from raw file bytes."""
    img = _open(data)
    warnings: list[str] = []
    frames = int(getattr(img, "n_frames", 1) or 1)
    if frames > 1:
        warnings.append(
            f"File has {frames} frames; only the first frame is used as the working image."
        )
    mode = img.mode
    if mode in ("I;16", "I;16B", "I;16L", "I;16N", "I", "F") or mode.endswith(";16"):
        warnings.append(
            f"Source mode {mode} has more than 8 bits per channel; the working copy is "
            "quantized to 8 bits. The original bytes are preserved unchanged."
        )
    if mode == "CMYK":
        warnings.append(
            "CMYK source converted to RGB without color management; colors may shift. "
            "The original bytes are preserved unchanged."
        )
    icc = bool(img.info.get("icc_profile"))
    if icc:
        warnings.append("Embedded ICC profile is preserved in the original but not applied.")
    orientation: int | None = None
    try:
        orientation = img.getexif().get(0x0112)
    except Exception:  # malformed EXIF must not block import
        orientation = None
    if orientation not in (None, 1):
        warnings.append(
            f"EXIF orientation is {orientation}; pixels are shown as stored, not rotated."
        )
    sha = hashlib.sha256(data).hexdigest()
    return SourceImage(
        id=f"src_{sha[:16]}",
        filename=filename,
        format=str(img.format),
        mode=mode,
        width=img.width,
        height=img.height,
        sha256=sha,
        data=data,
        path=path,
        has_icc_profile=icc,
        exif_orientation=orientation,
        frame_count=frames,
        warnings=tuple(warnings),
    )


def load_source(path: str | os.PathLike[str]) -> SourceImage:
    p = Path(path)
    if not is_supported_path(p):
        raise UnsupportedFormatError(
            f"Unsupported file type '{p.suffix}'. Supported: "
            + ", ".join(sorted(SUPPORTED_EXTENSIONS))
        )
    try:
        data = p.read_bytes()
    except OSError as exc:
        raise ImageLoadError(f"Cannot read {p}: {exc}") from exc
    return source_from_bytes(data, p.name, str(p.resolve()))


def _to_rgba_array(img: Image.Image) -> np.ndarray:
    mode = img.mode
    if mode in ("I;16", "I;16B", "I;16L", "I;16N"):
        a = np.asarray(img, dtype=np.uint16)
        g = (a.astype(np.uint32) * 255 + 32767) // 65535
        g = g.astype(np.uint8)
        return np.dstack([g, g, g, np.full_like(g, 255)])
    if mode in ("I", "F"):
        a = np.asarray(img, dtype=np.float64)
        hi = 65535.0 if a.max(initial=0) > 255 else 255.0
        g = np.clip(np.rint(a / hi * 255.0), 0, 255).astype(np.uint8)
        return np.dstack([g, g, g, np.full_like(g, 255)])
    if mode == "RGBA":
        return np.array(img, dtype=np.uint8)
    if mode == "RGBa":  # premultiplied
        return np.array(img.convert("RGBA"), dtype=np.uint8)
    if mode == "P" and "transparency" in img.info:
        return np.array(img.convert("RGBA"), dtype=np.uint8)
    if mode in ("LA", "La", "PA"):
        return np.array(img.convert("RGBA"), dtype=np.uint8)
    if mode == "L" and "transparency" in img.info:
        return np.array(img.convert("RGBA"), dtype=np.uint8)
    return np.array(img.convert("RGB").convert("RGBA"), dtype=np.uint8)


def decode_rgba(source: SourceImage) -> np.ndarray:
    """Decode the first frame of ``source`` into an ``(H, W, 4)`` uint8 array.

    The returned array is marked read-only: layer pixels are replaced, never
    mutated in place, so undo snapshots can share memory safely.
    """
    img = _open(source.data)
    try:
        img.seek(0)
        img.load()
    except Exception as exc:
        raise ImageLoadError(f"Cannot decode {source.filename}: {exc}") from exc
    arr = np.ascontiguousarray(_to_rgba_array(img))
    if arr.shape != (source.height, source.width, 4):
        raise ImageLoadError(f"Unexpected decoded shape {arr.shape} for {source.filename}")
    arr.setflags(write=False)
    return arr


def load_image_rgba(path: str | os.PathLike[str]) -> tuple[SourceImage, np.ndarray]:
    src = load_source(path)
    return src, decode_rgba(src)


def validate_rgba(arr: np.ndarray) -> np.ndarray:
    if not isinstance(arr, np.ndarray) or arr.dtype != np.uint8 or arr.ndim != 3 or arr.shape[2] != 4:
        raise ValueError("Expected an (H, W, 4) uint8 RGBA array")
    if arr.shape[0] < 1 or arr.shape[1] < 1:
        raise ValueError("Image must be at least 1x1 pixels")
    return arr


def save_png(arr: np.ndarray, path: str | os.PathLike[str]) -> None:
    """Write a straight-alpha RGBA array losslessly as PNG (atomic replace)."""
    validate_rgba(arr)
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    Image.fromarray(np.ascontiguousarray(arr), "RGBA").save(tmp, format="PNG", optimize=False)
    os.replace(tmp, p)


def encode_png(arr: np.ndarray) -> bytes:
    validate_rgba(arr)
    buf = io.BytesIO()
    Image.fromarray(np.ascontiguousarray(arr), "RGBA").save(buf, format="PNG", compress_level=6)
    return buf.getvalue()


def decode_png_bytes(data: bytes) -> np.ndarray:
    img = _open(data)
    arr = np.ascontiguousarray(_to_rgba_array(img))
    arr.setflags(write=False)
    return arr
