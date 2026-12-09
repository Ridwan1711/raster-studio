import numpy as np
import pytest

from raster_studio.core import actions
from raster_studio.core.commands import (
    AddLayer, DuplicateLayer, GroupLayers, MoveLayer, RemoveLayer, SetLayerProperty,
    UngroupLayer, move_layer_by,
)
from raster_studio.core.document import Document
from raster_studio.core.errors import InvalidOperationError, LayerLockedError, LayerNotFoundError
from raster_studio.core.layers import BlendMode, GroupLayer, RasterLayer, Transform


def solid(w, h, rgba):
    a = np.zeros((h, w, 4), np.uint8)
    a[:] = rgba
    return a


def names(doc, group=None):
    group = group or doc.root
    return [c.name for c in group.children]


@pytest.fixture
def doc():
    d = Document(10, 10)
    for n in "abc":
        d.execute(AddLayer(RasterLayer(name=n, pixels=solid(10, 10, (0, 0, 0, 255)))))
    return d


def test_add_undo_redo(doc):
    assert names(doc) == ["a", "b", "c"]
    doc.history.undo()
    assert names(doc) == ["a", "b"]
    doc.history.redo()
    assert names(doc) == ["a", "b", "c"]


def test_layer_ordering(doc):
    c = doc.find_by_name("c")[0]
    doc.execute(MoveLayer(c.id, "root", 0))
    assert names(doc) == ["c", "a", "b"]
    doc.history.undo()
    assert names(doc) == ["a", "b", "c"]
    a = doc.find_by_name("a")[0]
    doc.execute(move_layer_by(doc, a.id, +1))
    assert names(doc) == ["b", "a", "c"]
    assert move_layer_by(doc, doc.find_by_name("c")[0].id, +1) is None


def test_opacity_validation_and_merge(doc):
    a = doc.find_by_name("a")[0]
    for v in (0.9, 0.7, 0.5):
        doc.history.push(SetLayerProperty(a.id, "opacity", v), mergeable=True)
    doc.history.close_merge()
    assert a.opacity == 0.5
    doc.history.undo()
    assert a.opacity == 1.0  # whole slider drag undone in one step
    with pytest.raises(InvalidOperationError):
        doc.execute(SetLayerProperty(a.id, "opacity", 1.5))
    with pytest.raises(InvalidOperationError):
        doc.execute(SetLayerProperty(a.id, "blend_mode", "nonsense"))
    assert a.opacity == 1.0


def test_lock_blocks_edits_but_not_visibility(doc):
    a = doc.find_by_name("a")[0]
    doc.execute(SetLayerProperty(a.id, "locked", True))
    with pytest.raises(LayerLockedError):
        doc.execute(SetLayerProperty(a.id, "opacity", 0.2))
    with pytest.raises(LayerLockedError):
        doc.execute(SetLayerProperty(a.id, "transform", Transform(5, 5)))
    with pytest.raises(LayerLockedError):
        doc.execute(RemoveLayer(a.id))
    doc.execute(SetLayerProperty(a.id, "visible", False))
    assert a.visible is False
    assert a in doc.layers()


def test_failed_command_not_pushed(doc):
    labels = doc.history.labels()
    with pytest.raises(LayerNotFoundError):
        doc.execute(SetLayerProperty("lyr_missing", "opacity", 0.5))
    assert doc.history.labels() == labels


def test_group_lock_inherited(doc):
    ids = [l.id for l in doc.layers()]
    g = GroupLayers(ids[:2], name="G")
    doc.execute(g)
    doc.execute(SetLayerProperty(g.group.id, "locked", True))
    with pytest.raises(LayerLockedError):
        doc.execute(SetLayerProperty(ids[0], "opacity", 0.1))


def test_group_and_ungroup_roundtrip(doc):
    a, b, c = (doc.find_by_name(n)[0] for n in "abc")
    g = GroupLayers([a.id, b.id], name="G")
    doc.execute(g)
    assert names(doc) == ["G", "c"]
    assert names(doc, g.group) == ["a", "b"]
    doc.execute(SetLayerProperty(g.group.id, "opacity", 0.5))
    doc.execute(UngroupLayer(g.group.id))
    assert names(doc) == ["a", "b", "c"]
    assert a.opacity == 0.5
    doc.history.undo()
    assert names(doc) == ["G", "c"] and a.opacity == 1.0
    doc.history.undo(); doc.history.undo()
    assert names(doc) == ["a", "b", "c"]
    doc.history.redo()
    assert names(doc) == ["G", "c"]


def test_group_noncontiguous_rejected(doc):
    a, b, c = (doc.find_by_name(n)[0] for n in "abc")
    with pytest.raises(InvalidOperationError, match="adjacent"):
        doc.execute(GroupLayers([a.id, c.id], name="G"))
    assert names(doc) == ["a", "b", "c"]  # stacking order (and composite) unchanged


def test_cannot_move_group_into_itself(doc):
    g = actions.add_group(doc, "G")
    inner = actions.add_group(doc, "inner", parent_id=g.id)
    with pytest.raises(InvalidOperationError):
        doc.execute(MoveLayer(g.id, inner.id, 0))


def test_duplicate_shares_pixels_new_id(doc):
    a = doc.find_by_name("a")[0]
    cmd = DuplicateLayer(a.id)
    doc.execute(cmd)
    assert names(doc) == ["a", "a copy", "b", "c"]
    assert cmd.copy.id != a.id and cmd.copy.pixels is a.pixels
    doc.history.undo()
    assert names(doc) == ["a", "b", "c"]


def test_remove_undo_restores_position(doc):
    b = doc.find_by_name("b")[0]
    doc.execute(RemoveLayer(b.id))
    assert names(doc) == ["a", "c"]
    doc.history.undo()
    assert names(doc) == ["a", "b", "c"]


def test_dirty_tracking(doc):
    doc.history.set_clean()
    assert not doc.dirty
    a = doc.find_by_name("a")[0]
    doc.execute(SetLayerProperty(a.id, "name", "renamed"))
    assert doc.dirty
    doc.history.undo()
    assert not doc.dirty


def test_events_emitted(doc):
    seen = []
    doc.subscribe(seen.append)
    a = doc.find_by_name("a")[0]
    doc.execute(SetLayerProperty(a.id, "visible", False))
    kinds = [(e.kind, e.prop) for e in seen]
    assert ("layer", "visible") in kinds and ("history", None) in kinds


def test_group_has_no_blend_mode(doc):
    g = actions.add_group(doc)
    with pytest.raises(InvalidOperationError):
        doc.execute(SetLayerProperty(g.id, "blend_mode", BlendMode.MULTIPLY))


def test_transform_validation():
    with pytest.raises(ValueError):
        Transform(scale_x=0)
    with pytest.raises(ValueError):
        Transform(x=float("nan"))


def test_align_to_canvas():
    d = Document(100, 50)
    layer = RasterLayer(name="l", pixels=solid(10, 10, (1, 2, 3, 255)))
    d.execute(AddLayer(layer))
    actions.align_to_canvas(d, layer.id, "right")
    assert layer.transform.x == 90
    actions.align_to_canvas(d, layer.id, "vcenter")
    assert layer.transform.y == 20
    d.history.undo()
    assert layer.transform.y == 0
