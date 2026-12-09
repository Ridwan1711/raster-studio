"""The document: canvas, immutable sources, layer tree, guides and undo history."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Iterator

from .commands import UndoStack
from .errors import LayerLockedError, LayerNotFoundError
from .image_io import SourceImage
from .layers import GroupLayer, Layer, RasterLayer

MAX_CANVAS_SIDE = 65_535


@dataclass(frozen=True)
class DocumentEvent:
    """Change notification. ``kind`` is one of:

    ``structure`` (layers added/removed/reordered), ``layer`` (one layer's
    properties or pixels changed), ``canvas`` (size/guides/metadata),
    ``history`` (undo stack state changed).
    """

    kind: str
    layer_id: str | None = None
    prop: str | None = None


@dataclass(frozen=True)
class Guide:
    orientation: str  # "h" (horizontal line at y=position) or "v"
    position: float

    def __post_init__(self) -> None:
        if self.orientation not in ("h", "v"):
            raise ValueError("Guide orientation must be 'h' or 'v'")


@dataclass(eq=False)
class Document:
    width: int
    height: int
    name: str = "Untitled"
    root: GroupLayer = field(default_factory=lambda: GroupLayer(name="root", id="root"))
    sources: dict[str, SourceImage] = field(default_factory=dict)
    guides: list[Guide] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)
    path: str | None = None

    def __post_init__(self) -> None:
        validate_canvas_size(self.width, self.height)
        self.history = UndoStack(self)
        self._listeners: list[Callable[[DocumentEvent], None]] = []

    # -- observation -------------------------------------------------
    def subscribe(self, fn: Callable[[DocumentEvent], None]) -> Callable[[], None]:
        self._listeners.append(fn)

        def unsubscribe() -> None:
            if fn in self._listeners:
                self._listeners.remove(fn)

        return unsubscribe

    def notify(self, event: DocumentEvent) -> None:
        for fn in list(self._listeners):
            fn(event)

    # -- convenience -------------------------------------------------
    def execute(self, command) -> None:
        self.history.push(command)

    @property
    def dirty(self) -> bool:
        return not self.history.is_clean

    # -- tree queries ------------------------------------------------
    def walk(self, group: GroupLayer | None = None) -> Iterator[tuple[Layer, GroupLayer]]:
        """Depth-first (bottom to top) iteration of ``(layer, parent)``."""
        group = group or self.root
        for child in group.children:
            yield child, group
            if isinstance(child, GroupLayer):
                yield from self.walk(child)

    def layers(self) -> list[Layer]:
        return [layer for layer, _ in self.walk()]

    def raster_layers(self) -> list[RasterLayer]:
        return [layer for layer in self.layers() if isinstance(layer, RasterLayer)]

    def find(self, layer_id: str) -> Layer:
        if layer_id == self.root.id:
            return self.root
        for layer, _ in self.walk():
            if layer.id == layer_id:
                return layer
        raise LayerNotFoundError(f"No layer with id '{layer_id}'")

    def find_by_name(self, name: str) -> list[Layer]:
        return [layer for layer in self.layers() if layer.name == name]

    def parent_of(self, layer_id: str) -> GroupLayer:
        for layer, parent in self.walk():
            if layer.id == layer_id:
                return parent
        raise LayerNotFoundError(f"No layer with id '{layer_id}'")

    def index_of(self, layer_id: str) -> int:
        parent = self.parent_of(layer_id)
        for i, c in enumerate(parent.children):
            if c.id == layer_id:
                return i
        raise LayerNotFoundError(layer_id)  # pragma: no cover

    def ancestors(self, layer_id: str) -> list[GroupLayer]:
        out: list[GroupLayer] = []
        current = layer_id
        while current != self.root.id:
            parent = self.parent_of(current)
            if parent is self.root:
                break
            out.append(parent)
            current = parent.id
        return out

    def is_locked(self, layer_id: str) -> bool:
        layer = self.find(layer_id)
        return layer.locked or any(a.locked for a in self.ancestors(layer_id))

    def require_unlocked(self, layer_id: str) -> None:
        if self.is_locked(layer_id):
            raise LayerLockedError(f"Layer '{self.find(layer_id).name}' is locked")

    def is_descendant(self, maybe_child_id: str, ancestor_id: str) -> bool:
        anc = self.find(ancestor_id)
        if not isinstance(anc, GroupLayer):
            return False
        return any(layer.id == maybe_child_id for layer, _ in self.walk(anc))

    def effective_layers(self) -> list[tuple[RasterLayer, float]]:
        """Visible raster layers bottom-to-top with group opacity folded in."""
        out: list[tuple[RasterLayer, float]] = []

        def rec(group: GroupLayer, opacity: float) -> None:
            for child in group.children:
                if not child.visible:
                    continue
                o = opacity * child.opacity
                if isinstance(child, GroupLayer):
                    rec(child, o)
                elif isinstance(child, RasterLayer):
                    out.append((child, o))

        rec(self.root, 1.0)
        return out

    # -- raw mutation (used only by commands) ------------------------
    def _insert(self, layer: Layer, parent_id: str, index: int) -> None:
        parent = self.find(parent_id)
        if not isinstance(parent, GroupLayer):
            raise LayerNotFoundError(f"'{parent_id}' is not a group")
        index = max(0, min(index, len(parent.children)))
        parent.children.insert(index, layer)

    def _remove(self, layer_id: str) -> tuple[str, int, Layer]:
        parent = self.parent_of(layer_id)
        idx = self.index_of(layer_id)
        layer = parent.children.pop(idx)
        return parent.id, idx, layer


def validate_canvas_size(width: int, height: int) -> None:
    if not (isinstance(width, int) and isinstance(height, int)):
        raise ValueError("Canvas width and height must be integers")
    if not (1 <= width <= MAX_CANVAS_SIDE and 1 <= height <= MAX_CANVAS_SIDE):
        raise ValueError(f"Canvas size must be between 1 and {MAX_CANVAS_SIDE} pixels per side")
