"""Native ``.raster`` project format (schema version 1).

A ``.raster`` file is a ZIP archive::

    project.json            document, layer tree, source metadata
    sources/<source_id>.<ext>   original files, byte-for-byte
    layers/<layer_id>.png   raster layer pixels (lossless RGBA PNG)
    masks/<layer_id>.png    layer masks (8-bit grayscale PNG)

A raster layer whose pixels are exactly its decoded source stores
``{"source": <id>}`` instead of a PNG, so references are not duplicated.
Saving writes a temporary file and atomically replaces the target, so an
interrupted save never corrupts an existing project. See
docs/PROJECT_FORMAT.md.
"""

from __future__ import annotations

import io
import json
import os
import zipfile
from pathlib import Path, PurePosixPath

import numpy as np
from PIL import Image

from .. import __version__
from .document import Document, Guide
from .errors import ProjectFormatError
from .image_io import decode_png_bytes, decode_rgba, encode_png, source_from_bytes
from .layers import BlendMode, GroupLayer, Layer, RasterLayer, Transform

FORMAT_ID = "raster-studio-project"
SCHEMA_VERSION = 1
PROJECT_EXTENSION = ".raster"
_EXT_BY_FORMAT = {"PNG": "png", "JPEG": "jpg", "MPO": "jpg", "WEBP": "webp", "BMP": "bmp", "TIFF": "tif"}


def _layer_to_dict(layer: Layer, zf: zipfile.ZipFile, doc: Document, decoded_cache: dict) -> dict:
    base = {
        "id": layer.id,
        "name": layer.name,
        "kind": layer.kind,
        "visible": layer.visible,
        "opacity": layer.opacity,
        "locked": layer.locked,
    }
    if isinstance(layer, GroupLayer):
        base["expanded"] = layer.expanded
        base["children"] = [_layer_to_dict(c, zf, doc, decoded_cache) for c in layer.children]
        return base
    assert isinstance(layer, RasterLayer)
    base.update(
        {
            "width": layer.width,
            "height": layer.height,
            "blend_mode": layer.blend_mode.value,
            "transform": layer.transform.to_dict(),
            "mask_enabled": layer.mask_enabled,
            "source_id": layer.source_id,
            "source_rect": list(layer.source_rect) if layer.source_rect else None,
            "role": layer.role,
        }
    )
    pixels_ref = None
    if layer.source_id in doc.sources and layer.source_rect == (0, 0, layer.width, layer.height):
        src = doc.sources[layer.source_id]
        if layer.source_id not in decoded_cache:
            decoded_cache[layer.source_id] = decode_rgba(src)
        dec = decoded_cache[layer.source_id]
        if dec is layer.pixels or (dec.shape == layer.pixels.shape and np.array_equal(dec, layer.pixels)):
            pixels_ref = {"source": layer.source_id}
    if pixels_ref is None:
        name = f"layers/{layer.id}.png"
        zf.writestr(name, encode_png(layer.pixels))
        pixels_ref = {"file": name}
    base["pixels"] = pixels_ref
    if layer.mask is not None:
        name = f"masks/{layer.id}.png"
        buf = io.BytesIO()
        Image.fromarray(layer.mask, "L").save(buf, format="PNG")
        zf.writestr(name, buf.getvalue())
        base["mask"] = name
    else:
        base["mask"] = None
    return base


def save_project(doc: Document, path: str | os.PathLike[str], *, mark_clean: bool = True) -> Path:
    p = Path(path)
    if p.suffix.lower() != PROJECT_EXTENSION:
        p = p.with_suffix(PROJECT_EXTENSION)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".saving")
    try:
        with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            sources = []
            for src in doc.sources.values():
                ext = _EXT_BY_FORMAT.get(src.format, "bin")
                fname = f"sources/{src.id}.{ext}"
                zf.writestr(fname, src.data, compress_type=zipfile.ZIP_STORED)
                meta = src.to_dict()
                meta["file"] = fname
                sources.append(meta)
            cache: dict = {}
            layers = [_layer_to_dict(c, zf, doc, cache) for c in doc.root.children]
            manifest = {
                "format": FORMAT_ID,
                "schema_version": SCHEMA_VERSION,
                "app_version": __version__,
                "document": {
                    "name": doc.name,
                    "width": doc.width,
                    "height": doc.height,
                    "guides": [{"orientation": g.orientation, "position": g.position} for g in doc.guides],
                    "metadata": doc.metadata,
                },
                "sources": sources,
                "layers": layers,
            }
            zf.writestr("project.json", json.dumps(manifest, indent=2))
        os.replace(tmp, p)
    finally:
        if tmp.exists():
            tmp.unlink()
    doc.path = str(p)
    if mark_clean:
        doc.history.set_clean()
    return p


def _safe_member(name: object, prefix: str) -> str:
    if not isinstance(name, str):
        raise ProjectFormatError("Invalid archive member reference")
    pp = PurePosixPath(name)
    if pp.is_absolute() or ".." in pp.parts or not name.startswith(prefix):
        raise ProjectFormatError(f"Refusing suspicious archive path '{name}'")
    return name


def _read(zf: zipfile.ZipFile, name: str) -> bytes:
    try:
        return zf.read(name)
    except KeyError:
        raise ProjectFormatError(f"Project is missing '{name}'") from None


def _req(d: dict, key: str, typ):
    if key not in d or not isinstance(d[key], typ):
        raise ProjectFormatError(f"Invalid or missing '{key}' in project data")
    return d[key]


def load_project(path: str | os.PathLike[str]) -> Document:
    p = Path(path)
    try:
        zf = zipfile.ZipFile(p)
    except (OSError, zipfile.BadZipFile) as exc:
        raise ProjectFormatError(f"Not a valid .raster project: {exc}") from exc
    with zf:
        try:
            manifest = json.loads(_read(zf, "project.json"))
        except json.JSONDecodeError as exc:
            raise ProjectFormatError(f"project.json is not valid JSON: {exc}") from exc
        if not isinstance(manifest, dict) or manifest.get("format") != FORMAT_ID:
            raise ProjectFormatError("Not a Raster Studio project")
        version = manifest.get("schema_version")
        if not isinstance(version, int) or version > SCHEMA_VERSION or version < 1:
            raise ProjectFormatError(
                f"Unsupported project schema version {version!r}; this build reads up to {SCHEMA_VERSION}"
            )
        d = _req(manifest, "document", dict)
        try:
            doc = Document(
                width=_req(d, "width", int),
                height=_req(d, "height", int),
                name=str(d.get("name", p.stem)),
                metadata=dict(d.get("metadata") or {}),
            )
            doc.guides = [Guide(g["orientation"], float(g["position"])) for g in d.get("guides", [])]
        except (ValueError, KeyError, TypeError) as exc:
            raise ProjectFormatError(f"Invalid document data: {exc}") from exc

        for meta in _req(manifest, "sources", list):
            fname = _safe_member(meta.get("file"), "sources/")
            src = source_from_bytes(_read(zf, fname), str(meta.get("filename", fname)), meta.get("path"))
            if src.sha256 != meta.get("sha256"):
                raise ProjectFormatError(f"Source {fname} is corrupted (checksum mismatch)")
            doc.sources[src.id] = src

        decoded: dict[str, np.ndarray] = {}

        def build(ld: dict) -> Layer:
            if not isinstance(ld, dict):
                raise ProjectFormatError("Layer entry must be an object")
            kind = ld.get("kind")
            common = dict(
                name=str(_req(ld, "name", str)),
                id=str(_req(ld, "id", str)),
                visible=bool(ld.get("visible", True)),
                opacity=float(ld.get("opacity", 1.0)),
                locked=bool(ld.get("locked", False)),
            )
            if not 0.0 <= common["opacity"] <= 1.0:
                raise ProjectFormatError(f"Layer {common['id']} has invalid opacity")
            if kind == "group":
                return GroupLayer(
                    **common,
                    expanded=bool(ld.get("expanded", True)),
                    children=[build(c) for c in _req(ld, "children", list)],
                )
            if kind != "raster":
                raise ProjectFormatError(f"Unknown layer kind {kind!r}")
            pref = _req(ld, "pixels", dict)
            if "source" in pref:
                sid = pref["source"]
                if sid not in doc.sources:
                    raise ProjectFormatError(f"Layer references unknown source {sid!r}")
                if sid not in decoded:
                    decoded[sid] = decode_rgba(doc.sources[sid])
                pixels = decoded[sid]
            else:
                pixels = decode_png_bytes(_read(zf, _safe_member(pref.get("file"), "layers/")))
            mask = None
            if ld.get("mask"):
                m_img = Image.open(io.BytesIO(_read(zf, _safe_member(ld["mask"], "masks/"))))
                mask = np.array(m_img.convert("L"), dtype=np.uint8)
            rect = ld.get("source_rect")
            try:
                return RasterLayer(
                    **common,
                    pixels=pixels,
                    blend_mode=BlendMode(ld.get("blend_mode", "normal")),
                    transform=Transform.from_dict(ld.get("transform") or {}),
                    mask=mask,
                    mask_enabled=bool(ld.get("mask_enabled", True)),
                    source_id=ld.get("source_id"),
                    source_rect=tuple(int(v) for v in rect) if rect else None,
                    role=str(ld.get("role", "content")),
                )
            except ValueError as exc:
                raise ProjectFormatError(f"Invalid layer {common['id']}: {exc}") from exc

        doc.root.children = [build(ld) for ld in _req(manifest, "layers", list)]
        ids = [layer.id for layer in doc.layers()]
        if len(ids) != len(set(ids)):
            raise ProjectFormatError("Duplicate layer ids in project")
    doc.path = str(p)
    doc.history.set_clean()
    return doc
