"""Undoable commands and the undo stack.

Every document mutation is a :class:`Command`. Commands validate in
``__init__``/``do`` before touching state, so a failing command leaves the
document unchanged and is not pushed onto the stack.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import numpy as np

from .errors import InvalidOperationError
from .layers import (
    BlendMode,
    GroupLayer,
    Layer,
    RasterLayer,
    Transform,
    clone_layer,
    set_pixels_readonly,
    validate_mask,
)

if TYPE_CHECKING:
    from .document import Document, Guide


class Command:
    label: str = "Edit"

    def do(self, doc: "Document") -> None:
        raise NotImplementedError

    def undo(self, doc: "Document") -> None:
        raise NotImplementedError

    def merge(self, other: "Command") -> bool:
        """Absorb ``other`` (executed right after self). Return True if merged."""
        return False


class UndoStack:
    def __init__(self, doc: "Document", limit: int = 500) -> None:
        self._doc = doc
        self._done: list[Command] = []
        self._undone: list[Command] = []
        self._limit = limit
        self._clean_marker: Command | None = None
        self._clean_is_empty = True
        self._merge_open = False

    # state ------------------------------------------------------------
    @property
    def can_undo(self) -> bool:
        return bool(self._done)

    @property
    def can_redo(self) -> bool:
        return bool(self._undone)

    @property
    def undo_label(self) -> str | None:
        return self._done[-1].label if self._done else None

    @property
    def redo_label(self) -> str | None:
        return self._undone[-1].label if self._undone else None

    @property
    def is_clean(self) -> bool:
        if self._clean_is_empty:
            return not self._done
        return bool(self._done) and self._done[-1] is self._clean_marker

    def set_clean(self) -> None:
        self._clean_marker = self._done[-1] if self._done else None
        self._clean_is_empty = not self._done
        self._merge_open = False
        self._doc.notify(_history_event())

    def labels(self) -> list[str]:
        return [c.label for c in self._done]

    def close_merge(self) -> None:
        """End an interactive gesture so the next command is not merged."""
        self._merge_open = False

    # operations -------------------------------------------------------
    def push(self, cmd: Command, *, mergeable: bool = False) -> None:
        cmd.do(self._doc)
        self._undone.clear()
        if (
            mergeable
            and self._merge_open
            and self._done
            and self._done[-1] is not self._clean_marker
            and self._done[-1].merge(cmd)
        ):
            pass
        else:
            self._done.append(cmd)
            if len(self._done) > self._limit:
                dropped = self._done.pop(0)
                if dropped is self._clean_marker:
                    self._clean_marker = None
                    self._clean_is_empty = False
        self._merge_open = mergeable
        self._doc.notify(_history_event())

    def undo(self) -> bool:
        if not self._done:
            return False
        cmd = self._done.pop()
        cmd.undo(self._doc)
        self._undone.append(cmd)
        self._merge_open = False
        self._doc.notify(_history_event())
        return True

    def redo(self) -> bool:
        if not self._undone:
            return False
        cmd = self._undone.pop()
        cmd.do(self._doc)
        self._done.append(cmd)
        self._merge_open = False
        self._doc.notify(_history_event())
        return True


def _history_event():
    from .document import DocumentEvent

    return DocumentEvent("history")


def _event(kind: str, layer_id: str | None = None, prop: str | None = None):
    from .document import DocumentEvent

    return DocumentEvent(kind, layer_id, prop)


# ---------------------------------------------------------------------------
# Structure commands
# ---------------------------------------------------------------------------


class AddLayer(Command):
    def __init__(self, layer: Layer, parent_id: str = "root", index: int | None = None, label: str = "Add Layer"):
        self.layer = layer
        self.parent_id = parent_id
        self.index = index
        self.label = label

    def do(self, doc):
        parent = doc.find(self.parent_id)
        if not isinstance(parent, GroupLayer):
            raise InvalidOperationError("Parent must be a group")
        if any(layer.id == self.layer.id for layer in doc.layers()):
            raise InvalidOperationError(f"Layer id '{self.layer.id}' already exists")
        idx = len(parent.children) if self.index is None else self.index
        doc._insert(self.layer, self.parent_id, idx)
        doc.notify(_event("structure", self.layer.id))

    def undo(self, doc):
        doc._remove(self.layer.id)
        doc.notify(_event("structure", self.layer.id))


class RemoveLayer(Command):
    label = "Delete Layer"

    def __init__(self, layer_id: str):
        self.layer_id = layer_id
        self._saved: tuple[str, int, Layer] | None = None

    def do(self, doc):
        doc.require_unlocked(self.layer_id)
        layer = doc.find(self.layer_id)
        if isinstance(layer, GroupLayer):
            for child, _ in doc.walk(layer):
                if child.locked:
                    raise InvalidOperationError(
                        f"Group contains locked layer '{child.name}'; unlock it before deleting the group"
                    )
        self._saved = doc._remove(self.layer_id)
        doc.notify(_event("structure", self.layer_id))

    def undo(self, doc):
        assert self._saved is not None
        parent_id, idx, layer = self._saved
        doc._insert(layer, parent_id, idx)
        doc.notify(_event("structure", self.layer_id))


class MoveLayer(Command):
    """Move a layer to ``index`` inside ``parent_id`` (index counted after removal)."""

    label = "Reorder Layer"

    def __init__(self, layer_id: str, parent_id: str, index: int):
        self.layer_id = layer_id
        self.parent_id = parent_id
        self.index = index
        self._old: tuple[str, int] | None = None

    def do(self, doc):
        if self.layer_id == self.parent_id or doc.is_descendant(self.parent_id, self.layer_id):
            raise InvalidOperationError("Cannot move a group into itself")
        target = doc.find(self.parent_id)
        if not isinstance(target, GroupLayer):
            raise InvalidOperationError("Target parent must be a group")
        old_parent, old_idx, layer = doc._remove(self.layer_id)
        self._old = (old_parent, old_idx)
        doc._insert(layer, self.parent_id, self.index)
        doc.notify(_event("structure", self.layer_id))

    def undo(self, doc):
        assert self._old is not None
        _, _, layer = doc._remove(self.layer_id)
        doc._insert(layer, self._old[0], self._old[1])
        doc.notify(_event("structure", self.layer_id))


def move_layer_by(doc: "Document", layer_id: str, delta: int) -> MoveLayer | None:
    """Build a MoveLayer that shifts a layer up (+) or down (-) among siblings."""
    parent = doc.parent_of(layer_id)
    idx = doc.index_of(layer_id)
    new_idx = max(0, min(len(parent.children) - 1, idx + delta))
    if new_idx == idx:
        return None
    return MoveLayer(layer_id, parent.id, new_idx)


class DuplicateLayer(Command):
    label = "Duplicate Layer"

    def __init__(self, layer_id: str):
        self.layer_id = layer_id
        self.copy: Layer | None = None

    def do(self, doc):
        src = doc.find(self.layer_id)
        if self.copy is None:
            self.copy = clone_layer(src)
        parent = doc.parent_of(self.layer_id)
        doc._insert(self.copy, parent.id, doc.index_of(self.layer_id) + 1)
        doc.notify(_event("structure", self.copy.id))

    def undo(self, doc):
        assert self.copy is not None
        doc._remove(self.copy.id)
        doc.notify(_event("structure", self.copy.id))


class GroupLayers(Command):
    """Wrap sibling layers into a new group placed at the topmost one's position."""

    label = "Group Layers"

    def __init__(self, layer_ids: list[str], name: str = "Group"):
        if not layer_ids:
            raise InvalidOperationError("Nothing to group")
        self.layer_ids = list(layer_ids)
        self.group = GroupLayer(name=name)
        self._positions: list[tuple[str, int]] = []

    def do(self, doc):
        parents = {doc.parent_of(i).id for i in self.layer_ids}
        if len(parents) != 1:
            raise InvalidOperationError("Layers to group must share the same parent")
        parent_id = parents.pop()
        ordered = sorted(self.layer_ids, key=doc.index_of)
        idxs = [doc.index_of(i) for i in ordered]
        if idxs != list(range(idxs[0], idxs[0] + len(idxs))):
            # Grouping non-adjacent layers would move them past the layers in
            # between and change the composite; refuse rather than reorder.
            raise InvalidOperationError(
                "Layers to group must be adjacent; reorder them first so the image does not change"
            )
        insert_at = doc.index_of(ordered[-1]) - (len(ordered) - 1)
        self._positions = [(i, doc.index_of(i)) for i in ordered]
        moved = []
        for lid in reversed(ordered):
            moved.append(doc._remove(lid)[2])
        self.group.children = list(reversed(moved))
        doc._insert(self.group, parent_id, insert_at)
        self._parent_id = parent_id
        doc.notify(_event("structure", self.group.id))

    def undo(self, doc):
        doc._remove(self.group.id)
        children = list(self.group.children)
        self.group.children = []
        for (lid, idx), layer in zip(self._positions, children):
            doc._insert(layer, self._parent_id, idx)
        doc.notify(_event("structure", self.group.id))


class UngroupLayer(Command):
    """Dissolve a group, folding its opacity/visibility into its children."""

    label = "Ungroup"

    def __init__(self, group_id: str):
        self.group_id = group_id
        self._saved: tuple[str, int, GroupLayer, list[tuple[float, bool]]] | None = None

    def do(self, doc):
        group = doc.find(self.group_id)
        if not isinstance(group, GroupLayer) or group is doc.root:
            raise InvalidOperationError("Layer is not a group")
        doc.require_unlocked(self.group_id)
        parent_id, idx, _ = doc._remove(self.group_id)
        originals = [(c.opacity, c.visible) for c in group.children]
        self._saved = (parent_id, idx, group, originals)
        for offset, child in enumerate(group.children):
            child.opacity = child.opacity * group.opacity
            child.visible = child.visible and group.visible
            doc._insert(child, parent_id, idx + offset)
        doc.notify(_event("structure", self.group_id))

    def undo(self, doc):
        assert self._saved is not None
        parent_id, idx, group, originals = self._saved
        for child, (opacity, visible) in zip(group.children, originals):
            doc._remove(child.id)
            child.opacity = opacity
            child.visible = visible
        doc._insert(group, parent_id, idx)
        doc.notify(_event("structure", self.group_id))


# ---------------------------------------------------------------------------
# Property commands
# ---------------------------------------------------------------------------

_ALWAYS_ALLOWED = {"name", "visible", "locked", "expanded"}


def _validate_prop(layer: Layer, prop: str, value: Any) -> Any:
    if prop == "name":
        if not isinstance(value, str) or not value.strip():
            raise InvalidOperationError("Layer name must be a non-empty string")
        return value.strip()[:200]
    if prop in ("visible", "locked", "expanded", "mask_enabled"):
        if not isinstance(value, bool):
            raise InvalidOperationError(f"{prop} must be a boolean")
        if prop == "expanded" and not isinstance(layer, GroupLayer):
            raise InvalidOperationError("Only groups can be expanded")
        if prop == "mask_enabled" and not isinstance(layer, RasterLayer):
            raise InvalidOperationError("Only raster layers have masks")
        return value
    if prop == "opacity":
        try:
            v = float(value)
        except (TypeError, ValueError):
            raise InvalidOperationError("Opacity must be a number") from None
        if not 0.0 <= v <= 1.0:
            raise InvalidOperationError("Opacity must be between 0 and 1")
        return v
    if prop == "blend_mode":
        if not isinstance(layer, RasterLayer):
            raise InvalidOperationError("Groups are pass-through and have no blend mode")
        try:
            return BlendMode(value)
        except ValueError:
            raise InvalidOperationError(
                f"Unknown blend mode '{value}'. Use one of: {', '.join(m.value for m in BlendMode)}"
            ) from None
    if prop == "transform":
        if not isinstance(layer, RasterLayer):
            raise InvalidOperationError("Only raster layers can be transformed")
        if isinstance(value, dict):
            value = Transform.from_dict(value)
        if not isinstance(value, Transform):
            raise InvalidOperationError("transform must be a Transform")
        return value
    if prop == "role":
        if value not in ("content", "reference"):
            raise InvalidOperationError("role must be 'content' or 'reference'")
        if not isinstance(layer, RasterLayer):
            raise InvalidOperationError("Only raster layers have a role")
        return value
    raise InvalidOperationError(f"Unknown or read-only layer property '{prop}'")


class SetLayerProperty(Command):
    def __init__(self, layer_id: str, prop: str, value: Any, label: str | None = None):
        self.layer_id = layer_id
        self.prop = prop
        self.value = value
        self.old: Any = None
        self.label = label or f"Change {prop.replace('_', ' ').title()}"

    def do(self, doc):
        layer = doc.find(self.layer_id)
        value = _validate_prop(layer, self.prop, self.value)
        if self.prop not in _ALWAYS_ALLOWED:
            doc.require_unlocked(self.layer_id)
        self.value = value
        self.old = getattr(layer, self.prop)
        setattr(layer, self.prop, value)
        doc.notify(_event("layer", self.layer_id, self.prop))

    def undo(self, doc):
        layer = doc.find(self.layer_id)
        setattr(layer, self.prop, self.old)
        doc.notify(_event("layer", self.layer_id, self.prop))

    def merge(self, other):
        if isinstance(other, SetLayerProperty) and other.layer_id == self.layer_id and other.prop == self.prop:
            self.value = other.value
            return True
        return False


class ReplacePixels(Command):
    """Swap a raster layer's pixel array (and optionally its mask)."""

    def __init__(self, layer_id: str, pixels: np.ndarray, label: str = "Edit Pixels"):
        self.layer_id = layer_id
        self.pixels = set_pixels_readonly(pixels)
        self.label = label
        self._old: tuple[np.ndarray, np.ndarray | None] | None = None

    def do(self, doc):
        layer = doc.find(self.layer_id)
        if not isinstance(layer, RasterLayer):
            raise InvalidOperationError("Not a raster layer")
        doc.require_unlocked(self.layer_id)
        self._old = (layer.pixels, layer.mask)
        if layer.mask is not None and layer.mask.shape != self.pixels.shape[:2]:
            layer.mask = None
        layer.pixels = self.pixels
        doc.notify(_event("layer", self.layer_id, "pixels"))

    def undo(self, doc):
        layer = doc.find(self.layer_id)
        assert self._old is not None
        layer.pixels, layer.mask = self._old
        doc.notify(_event("layer", self.layer_id, "pixels"))


class SetMask(Command):
    label = "Edit Mask"

    def __init__(self, layer_id: str, mask: np.ndarray | None):
        self.layer_id = layer_id
        self.mask = mask
        self._old: np.ndarray | None = None

    def do(self, doc):
        layer = doc.find(self.layer_id)
        if not isinstance(layer, RasterLayer):
            raise InvalidOperationError("Only raster layers have masks")
        doc.require_unlocked(self.layer_id)
        if self.mask is not None:
            self.mask = validate_mask(self.mask, layer.pixels)
        self._old = layer.mask
        layer.mask = self.mask
        doc.notify(_event("layer", self.layer_id, "mask"))

    def undo(self, doc):
        layer = doc.find(self.layer_id)
        layer.mask = self._old
        doc.notify(_event("layer", self.layer_id, "mask"))


class SetGuides(Command):
    label = "Edit Guides"

    def __init__(self, guides: list["Guide"]):
        self.guides = list(guides)
        self._old: list | None = None

    def do(self, doc):
        self._old = list(doc.guides)
        doc.guides = list(self.guides)
        doc.notify(_event("canvas", prop="guides"))

    def undo(self, doc):
        doc.guides = list(self._old or [])
        doc.notify(_event("canvas", prop="guides"))

    def merge(self, other):
        if isinstance(other, SetGuides):
            self.guides = other.guides
            return True
        return False


class Macro(Command):
    """Several commands executed and undone as one step."""

    def __init__(self, label: str, commands: list[Command]):
        self.label = label
        self.commands = commands

    def do(self, doc):
        done: list[Command] = []
        try:
            for c in self.commands:
                c.do(doc)
                done.append(c)
        except Exception:
            for c in reversed(done):
                c.undo(doc)
            raise

    def undo(self, doc):
        for c in reversed(self.commands):
            c.undo(doc)
