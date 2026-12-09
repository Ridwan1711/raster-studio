"""Layer model.

Layers are plain data. Every mutation of a layer that belongs to a
:class:`~raster_studio.core.document.Document` must go through a command
(see :mod:`raster_studio.core.commands`) so it is undoable and observers
are notified.

Group semantics (deliberately simple, identical in the GUI and the headless
compositor): a group is *pass-through*. Its opacity multiplies its
children's opacity, its visibility hides all children, and it has no blend
mode of its own. Children blend directly onto whatever is below the group.
"""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass, field
from enum import Enum

import numpy as np


class BlendMode(str, Enum):
    NORMAL = "normal"
    MULTIPLY = "multiply"
    SCREEN = "screen"
    OVERLAY = "overlay"
    DARKEN = "darken"
    LIGHTEN = "lighten"
    DIFFERENCE = "difference"


def new_layer_id() -> str:
    return "lyr_" + uuid.uuid4().hex[:12]


@dataclass(frozen=True)
class Transform:
    """Placement of a raster layer on the canvas.

    Applied as: scale and rotate about the layer's own center, then
    translate so the layer's top-left (before scale/rotation) sits at
    ``(x, y)`` in canvas pixels. Rotation is in degrees, clockwise on screen
    (y axis points down).
    """

    x: float = 0.0
    y: float = 0.0
    scale_x: float = 1.0
    scale_y: float = 1.0
    rotation: float = 0.0

    def __post_init__(self) -> None:
        for name in ("x", "y", "scale_x", "scale_y", "rotation"):
            v = getattr(self, name)
            if not math.isfinite(v):
                raise ValueError(f"Transform.{name} must be finite, got {v}")
        if self.scale_x == 0 or self.scale_y == 0:
            raise ValueError("Transform scale must be non-zero")

    @property
    def is_identity(self) -> bool:
        return self == Transform()

    @property
    def is_integer_translation(self) -> bool:
        return (
            self.scale_x == 1.0
            and self.scale_y == 1.0
            and self.rotation % 360 == 0
            and float(self.x).is_integer()
            and float(self.y).is_integer()
        )

    def matrix(self, width: int, height: int) -> np.ndarray:
        """3x3 affine matrix mapping layer pixel coords to canvas coords."""
        cx, cy = width / 2.0, height / 2.0
        t = math.radians(self.rotation)
        c, s = math.cos(t), math.sin(t)
        to_origin = np.array([[1, 0, -cx], [0, 1, -cy], [0, 0, 1]], dtype=np.float64)
        scale = np.array([[self.scale_x, 0, 0], [0, self.scale_y, 0], [0, 0, 1]], dtype=np.float64)
        rot = np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]], dtype=np.float64)
        back = np.array([[1, 0, cx + self.x], [0, 1, cy + self.y], [0, 0, 1]], dtype=np.float64)
        return back @ rot @ scale @ to_origin

    def to_dict(self) -> dict:
        return {
            "x": self.x,
            "y": self.y,
            "scale_x": self.scale_x,
            "scale_y": self.scale_y,
            "rotation": self.rotation,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Transform":
        return cls(
            x=float(d.get("x", 0.0)),
            y=float(d.get("y", 0.0)),
            scale_x=float(d.get("scale_x", 1.0)),
            scale_y=float(d.get("scale_y", 1.0)),
            rotation=float(d.get("rotation", 0.0)),
        )


def transformed_bounds(transform: Transform, width: int, height: int) -> tuple[float, float, float, float]:
    """Axis-aligned bounds ``(x0, y0, x1, y1)`` of a transformed layer."""
    m = transform.matrix(width, height)
    corners = np.array([[0, 0, 1], [width, 0, 1], [0, height, 1], [width, height, 1]], dtype=np.float64)
    pts = corners @ m.T
    return (float(pts[:, 0].min()), float(pts[:, 1].min()), float(pts[:, 0].max()), float(pts[:, 1].max()))


@dataclass(eq=False)
class Layer:
    name: str
    id: str = field(default_factory=new_layer_id)
    visible: bool = True
    opacity: float = 1.0
    locked: bool = False

    @property
    def kind(self) -> str:  # pragma: no cover - overridden
        raise NotImplementedError


@dataclass(eq=False)
class RasterLayer(Layer):
    """A bitmap layer.

    ``pixels`` is an ``(H, W, 4)`` uint8 straight-alpha RGBA array that is
    treated as immutable: edits replace the array. ``mask`` is an optional
    ``(H, W)`` uint8 array multiplied into alpha when ``mask_enabled``.
    ``source_id`` links the layer to the original it was decoded from, and
    ``source_rect`` records which part of that original it covers.
    """

    pixels: np.ndarray = field(default_factory=lambda: np.zeros((1, 1, 4), np.uint8))
    blend_mode: BlendMode = BlendMode.NORMAL
    transform: Transform = field(default_factory=Transform)
    mask: np.ndarray | None = None
    mask_enabled: bool = True
    source_id: str | None = None
    source_rect: tuple[int, int, int, int] | None = None  # x, y, w, h in source pixels
    role: str = "content"  # "content" | "reference"

    def __post_init__(self) -> None:
        set_pixels_readonly(self.pixels)
        if self.mask is not None:
            self.mask = validate_mask(self.mask, self.pixels)

    @property
    def kind(self) -> str:
        return "raster"

    @property
    def width(self) -> int:
        return int(self.pixels.shape[1])

    @property
    def height(self) -> int:
        return int(self.pixels.shape[0])


@dataclass(eq=False)
class GroupLayer(Layer):
    children: list[Layer] = field(default_factory=list)
    expanded: bool = True

    @property
    def kind(self) -> str:
        return "group"


def set_pixels_readonly(arr: np.ndarray) -> np.ndarray:
    if not isinstance(arr, np.ndarray) or arr.dtype != np.uint8 or arr.ndim != 3 or arr.shape[2] != 4:
        raise ValueError("Raster layer pixels must be an (H, W, 4) uint8 array")
    if arr.shape[0] < 1 or arr.shape[1] < 1:
        raise ValueError("Raster layer must be at least 1x1")
    arr.setflags(write=False)
    return arr


def validate_mask(mask: np.ndarray, pixels: np.ndarray) -> np.ndarray:
    if not isinstance(mask, np.ndarray) or mask.dtype != np.uint8 or mask.shape != pixels.shape[:2]:
        raise ValueError("Layer mask must be a uint8 array with the layer's (H, W) shape")
    mask.setflags(write=False)
    return mask


def clone_layer(layer: Layer, *, new_ids: bool = True, suffix: str = " copy") -> Layer:
    """Deep-enough copy for duplication. Pixel arrays are shared (immutable)."""
    lid = new_layer_id() if new_ids else layer.id
    if isinstance(layer, RasterLayer):
        return RasterLayer(
            name=layer.name + suffix,
            id=lid,
            visible=layer.visible,
            opacity=layer.opacity,
            locked=False,
            pixels=layer.pixels,
            blend_mode=layer.blend_mode,
            transform=layer.transform,
            mask=layer.mask,
            mask_enabled=layer.mask_enabled,
            source_id=layer.source_id,
            source_rect=layer.source_rect,
            role=layer.role,
        )
    if isinstance(layer, GroupLayer):
        return GroupLayer(
            name=layer.name + suffix,
            id=lid,
            visible=layer.visible,
            opacity=layer.opacity,
            locked=False,
            children=[clone_layer(c, new_ids=new_ids, suffix="") for c in layer.children],
            expanded=layer.expanded,
        )
    raise TypeError(f"Unknown layer type {type(layer)!r}")
