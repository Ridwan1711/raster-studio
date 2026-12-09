"""High-level, validated document operations shared by GUI, CLI and MCP.

Each function performs one user-level action as a single undo step.
"""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np

from .commands import AddLayer, Macro, SetLayerProperty
from .document import Document
from .errors import InvalidOperationError
from .image_io import SourceImage, decode_rgba, load_source
from .layers import BlendMode, GroupLayer, RasterLayer, Transform, transformed_bounds


def document_from_image(path: str | os.PathLike[str]) -> Document:
    """Create a document whose canvas matches the image, with the image as a locked base layer."""
    src = load_source(path)
    doc = Document(width=src.width, height=src.height, name=Path(path).stem)
    doc.sources[src.id] = src
    layer = RasterLayer(
        name=Path(path).stem,
        pixels=decode_rgba(src),
        source_id=src.id,
        source_rect=(0, 0, src.width, src.height),
        role="reference",
        locked=True,
    )
    doc.root.children.append(layer)  # initial state, not an undoable edit
    doc.history.set_clean()
    return doc


def blank_document(width: int, height: int, name: str = "Untitled") -> Document:
    doc = Document(width=width, height=height, name=name)
    doc.history.set_clean()
    return doc


def register_source(doc: Document, src: SourceImage) -> None:
    # Sources are content-addressed; registering twice is harmless. They are
    # never removed by undo, which keeps originals recoverable.
    doc.sources.setdefault(src.id, src)


def add_image_layer(
    doc: Document,
    path: str | os.PathLike[str],
    *,
    parent_id: str = "root",
    index: int | None = None,
    opacity: float = 1.0,
    role: str = "content",
    name: str | None = None,
    center: bool = False,
) -> RasterLayer:
    """Import an image file as a new layer (e.g. a tracing reference overlay)."""
    src = load_source(path)
    return add_source_layer(
        doc, src, decode_rgba(src), parent_id=parent_id, index=index, opacity=opacity,
        role=role, name=name or Path(path).stem, center=center,
    )


def add_source_layer(
    doc: Document,
    src: SourceImage,
    pixels: np.ndarray,
    *,
    parent_id: str = "root",
    index: int | None = None,
    opacity: float = 1.0,
    role: str = "content",
    name: str | None = None,
    center: bool = False,
) -> RasterLayer:
    """Add an already-decoded source as a new layer (one undo step)."""
    if not 0.0 <= opacity <= 1.0:
        raise InvalidOperationError("Opacity must be between 0 and 1")
    if role not in ("content", "reference"):
        raise InvalidOperationError("role must be 'content' or 'reference'")
    transform = Transform()
    if center:
        transform = Transform(x=float((doc.width - src.width) // 2), y=float((doc.height - src.height) // 2))
    layer = RasterLayer(
        name=name or Path(src.filename).stem,
        pixels=pixels,
        opacity=opacity,
        source_id=src.id,
        source_rect=(0, 0, src.width, src.height),
        role=role,
        transform=transform,
    )
    doc.execute(AddLayer(layer, parent_id, index, label="Import Image Layer"))
    register_source(doc, src)
    return layer


def add_empty_layer(doc: Document, name: str = "Layer", *, parent_id: str = "root", index: int | None = None) -> RasterLayer:
    pixels = np.zeros((doc.height, doc.width, 4), np.uint8)
    layer = RasterLayer(name=name, pixels=pixels)
    doc.execute(AddLayer(layer, parent_id, index, label="New Layer"))
    return layer


def add_group(doc: Document, name: str = "Group", *, parent_id: str = "root", index: int | None = None) -> GroupLayer:
    group = GroupLayer(name=name)
    doc.execute(AddLayer(group, parent_id, index, label="New Group"))
    return group


def set_transform(doc: Document, layer_id: str, transform: Transform, *, mergeable: bool = False) -> None:
    doc.history.push(SetLayerProperty(layer_id, "transform", transform, label="Transform Layer"), mergeable=mergeable)


def set_opacity(doc: Document, layer_id: str, opacity: float, *, mergeable: bool = False) -> None:
    doc.history.push(SetLayerProperty(layer_id, "opacity", opacity, label="Change Opacity"), mergeable=mergeable)


def set_blend_mode(doc: Document, layer_id: str, mode: BlendMode | str) -> None:
    doc.execute(SetLayerProperty(layer_id, "blend_mode", mode, label="Change Blend Mode"))


ALIGN_MODES = ("left", "hcenter", "right", "top", "vcenter", "bottom")


def align_to_canvas(doc: Document, layer_id: str, mode: str) -> None:
    """Snap a raster layer's transformed bounds to a canvas edge or center."""
    if mode not in ALIGN_MODES:
        raise InvalidOperationError(f"Align mode must be one of {ALIGN_MODES}")
    layer = doc.find(layer_id)
    if not isinstance(layer, RasterLayer):
        raise InvalidOperationError("Only raster layers can be aligned")
    t = layer.transform
    x0, y0, x1, y1 = transformed_bounds(t, layer.width, layer.height)
    dx = dy = 0.0
    if mode == "left":
        dx = -x0
    elif mode == "right":
        dx = doc.width - x1
    elif mode == "hcenter":
        dx = doc.width / 2 - (x0 + x1) / 2
    elif mode == "top":
        dy = -y0
    elif mode == "bottom":
        dy = doc.height - y1
    elif mode == "vcenter":
        dy = doc.height / 2 - (y0 + y1) / 2
    new = Transform(round(t.x + dx, 4), round(t.y + dy, 4), t.scale_x, t.scale_y, t.rotation)
    doc.execute(SetLayerProperty(layer_id, "transform", new, label=f"Align {mode}"))


def apply_transform_to_layers(doc: Document, changes: dict[str, Transform], label: str) -> None:
    doc.execute(Macro(label, [SetLayerProperty(lid, "transform", t) for lid, t in changes.items()]))
