"""GUI tests (offscreen Qt)."""

import numpy as np
import pytest
from PIL import Image
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtWidgets import QMessageBox

from raster_studio.core import actions
from raster_studio.core.commands import AddLayer, GroupLayers, SetLayerProperty
from raster_studio.core.compositor import composite
from raster_studio.core.document import Document
from raster_studio.core.layers import BlendMode, RasterLayer, Transform
from raster_studio.ui.canvas import CanvasWidget
from raster_studio.ui.document_view import DocumentView
from raster_studio.ui.main_window import MainWindow
from raster_studio.ui.qimage import qimage_to_rgba

from conftest import make_alpha_pattern, make_pattern

pytestmark = pytest.mark.gui


def solid(w, h, rgba):
    a = np.zeros((h, w, 4), np.uint8)
    a[:] = rgba
    return a


def _doc_for_agreement():
    d = Document(48, 40)
    d.execute(AddLayer(RasterLayer(name="base", pixels=make_pattern(48, 40, seed=1))))
    d.execute(AddLayer(RasterLayer(name="alpha", pixels=make_alpha_pattern(32, 32), transform=Transform(7, 3), opacity=0.8)))
    m = RasterLayer(name="mul", pixels=solid(20, 20, (200, 120, 40, 255)), transform=Transform(20, 10),
                    blend_mode=BlendMode.MULTIPLY)
    d.execute(AddLayer(m))
    s = RasterLayer(name="scr", pixels=solid(10, 30, (30, 90, 220, 180)), transform=Transform(2, 5),
                    blend_mode=BlendMode.SCREEN)
    d.execute(AddLayer(s))
    g = GroupLayers([m.id, s.id])
    d.execute(g)
    d.execute(SetLayerProperty(g.group.id, "opacity", 0.6))
    return d


def test_gui_render_matches_compositor(qtbot):
    """The canvas and the headless compositor must show the same pixels."""
    d = _doc_for_agreement()
    c = CanvasWidget(d)
    qtbot.addWidget(c)
    gui = qimage_to_rgba(c.render_to_image(d.width, d.height, nearest=True)).astype(int)
    ref = composite(d).astype(int)
    assert np.abs(gui[..., 3] - ref[..., 3]).max() <= 2
    vis = ref[..., 3] > 16  # unpremultiplied color is ill-conditioned at tiny alpha
    diff = np.abs(gui[..., :3] - ref[..., :3])[vis]
    assert diff.max() <= 4, diff.max()
    assert diff.mean() < 0.6


def test_zoom_keeps_anchor_fixed(qtbot):
    d = Document(100, 100)
    c = CanvasWidget(d)
    qtbot.addWidget(c)
    c.resize(400, 300)
    c.offset = QPointF(10, 20)
    anchor = QPointF(123, 77)
    before = c.to_canvas(anchor)
    c.set_zoom(3.7, anchor)
    after = c.to_canvas(anchor)
    assert abs(before.x() - after.x()) < 1e-6 and abs(before.y() - after.y()) < 1e-6


def test_fit_and_actual(qtbot):
    d = Document(1000, 500)
    c = CanvasWidget(d)
    qtbot.addWidget(c)
    c.resize(548, 548)
    c.fit()
    r = c.canvas_screen_rect()
    assert r.width() <= 548 and abs(r.center().x() - 274) < 1 and abs(r.center().y() - 274) < 1
    c.actual_size()
    assert c.zoom == 1.0


def test_move_tool_drag_is_one_undo_step(qtbot):
    d = Document(100, 100)
    layer = RasterLayer(name="l", pixels=solid(10, 10, (255, 0, 0, 255)))
    d.execute(AddLayer(layer))
    view = DocumentView(d)
    qtbot.addWidget(view)
    view.resize(400, 400)
    view.show()
    c = view.canvas
    c.zoom, c.offset = 2.0, QPointF(0, 0)
    c.set_active_layer(layer.id)
    n = len(d.history.labels())
    qtbot.mousePress(c, Qt.MouseButton.LeftButton, pos=QPoint(10, 10))
    for x in range(12, 50, 4):
        qtbot.mouseMove(c, QPoint(x, 10 + (x - 10) // 2))
    qtbot.mouseRelease(c, Qt.MouseButton.LeftButton, pos=QPoint(48, 29))
    assert layer.transform.x == 19 and layer.transform.y == 10  # 38/2, 19/2 rounded
    assert len(d.history.labels()) == n + 1
    d.history.undo()
    assert layer.transform == Transform()


def test_locked_layer_cannot_be_dragged(qtbot):
    d = Document(50, 50)
    layer = RasterLayer(name="l", pixels=solid(10, 10, (255, 0, 0, 255)), locked=True)
    d.execute(AddLayer(layer))
    c = CanvasWidget(d)
    qtbot.addWidget(c)
    c.resize(200, 200)
    c.set_active_layer(layer.id)
    msgs = []
    c.statusMessage.connect(msgs.append)
    qtbot.mousePress(c, Qt.MouseButton.LeftButton, pos=QPoint(5, 5))
    qtbot.mouseMove(c, QPoint(40, 40))
    qtbot.mouseRelease(c, Qt.MouseButton.LeftButton, pos=QPoint(40, 40))
    assert layer.transform == Transform()
    assert any("locked" in m for m in msgs)


def test_onion_and_compare_are_view_only(qtbot):
    d = _doc_for_agreement()
    before = composite(d)
    c = CanvasWidget(d)
    qtbot.addWidget(c)
    c.set_active_layer(d.raster_layers()[1].id)
    normal = qimage_to_rgba(c.render_to_image(d.width, d.height))
    c.onion_skin = True
    onion = qimage_to_rgba(c.render_to_image(d.width, d.height))
    c.onion_skin, c.compare_difference = False, True
    diff = qimage_to_rgba(c.render_to_image(d.width, d.height))
    assert not np.array_equal(normal, onion) and not np.array_equal(normal, diff)
    assert np.array_equal(composite(d), before)


def test_difference_of_identical_layers_is_black(qtbot):
    arr = make_pattern(30, 20)
    d = Document(30, 20)
    d.execute(AddLayer(RasterLayer(name="a", pixels=arr)))
    top = RasterLayer(name="b", pixels=arr)
    d.execute(AddLayer(top))
    c = CanvasWidget(d)
    qtbot.addWidget(c)
    c.set_active_layer(top.id)
    c.compare_difference = True
    out = qimage_to_rgba(c.render_to_image(30, 20))
    assert out[..., :3].max() == 0


@pytest.fixture
def window(qtbot, monkeypatch, tmp_path):
    monkeypatch.setattr("raster_studio.ui.main_window.QSettings", lambda *a: _MemSettings())
    # Teardown closes the window; answer "Discard" instead of blocking on a modal.
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Discard)
    w = MainWindow()
    w.errors = []
    monkeypatch.setattr(w, "show_error", w.errors.append)  # never block on a modal dialog
    qtbot.addWidget(w)
    w.show()
    return w


class _MemSettings(dict):
    def value(self, k, default=None):
        return self.get(k, default)

    def setValue(self, k, v):  # noqa: N802
        self[k] = v


def _open(qtbot, w, path):
    n = len(w.views())
    w.open_path(str(path))
    qtbot.waitUntil(lambda: len(w.views()) == n + 1, timeout=5000)
    return w.current_view()


def test_window_open_overlay_undo(qtbot, window, png_path, alpha_png_path):
    v = _open(qtbot, window, png_path)
    doc = v.doc
    assert [l.name for l in doc.layers()] == ["pattern"]
    assert doc.layers()[0].locked  # original protected by default
    window._import_layer(str(alpha_png_path), overlay=True)
    qtbot.waitUntil(lambda: len(doc.layers()) == 2, timeout=5000)
    ov = doc.layers()[1]
    assert ov.opacity == 0.5 and ov.role == "reference"
    assert window.layer_panel.current_id() == ov.id
    assert window.layer_panel.tree.topLevelItem(0).data(2, Qt.ItemDataRole.UserRole) == ov.id  # top-first
    window.props.opacity_spin.setValue(30)
    assert abs(ov.opacity - 0.3) < 1e-9
    window.a_undo.trigger()
    assert ov.opacity == 0.5
    window.a_redo.trigger()
    assert abs(ov.opacity - 0.3) < 1e-9
    window.props.tx.setValue(12)
    assert ov.transform.x == 12


def test_window_group_and_reorder(qtbot, window, png_path, alpha_png_path):
    v = _open(qtbot, window, png_path)
    doc = v.doc
    window.new_layer()
    window.new_layer()
    names = [l.name for l in doc.layers()]
    assert names == ["pattern", "Layer 2", "Layer 3"]
    window.move_layer(-1)
    assert [l.name for l in doc.layers()] == ["pattern", "Layer 3", "Layer 2"]
    top_two = [l.id for l in doc.layers()[1:]]
    for it in (window.layer_panel._find_item(i) for i in top_two):
        it.setSelected(True)
    window.group_selected()
    assert doc.root.children[-1].kind == "group"
    window.ungroup()
    assert [l.name for l in doc.layers()] == ["pattern", "Layer 3", "Layer 2"]


def test_window_save_and_reopen(qtbot, window, png_path, tmp_path):
    v = _open(qtbot, window, png_path)
    v.doc.execute(SetLayerProperty(v.doc.layers()[0].id, "name", "renamed"))
    assert v.doc.dirty
    target = tmp_path / "out.raster"
    assert window._save_to(v.doc, str(target))
    assert not v.doc.dirty
    v2 = _open(qtbot, window, target)
    assert [l.name for l in v2.doc.layers()] == ["renamed"]


def test_close_dirty_tab_asks(qtbot, window, png_path, monkeypatch):
    v = _open(qtbot, window, png_path)
    v.doc.execute(SetLayerProperty(v.doc.layers()[0].id, "visible", False))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Cancel)
    assert window.close_tab(window.tabs.currentIndex()) is False
    assert len(window.views()) == 1
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Discard)
    assert window.close_tab(window.tabs.currentIndex()) is True
    assert len(window.views()) == 0


def test_open_corrupt_file_reports_error(qtbot, window, tmp_path, monkeypatch):
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"nope")
    errors = window.errors
    window.open_path(str(bad))
    qtbot.waitUntil(lambda: bool(errors), timeout=5000)
    assert "bad.png" in errors[0] and not window.views()


def test_cursor_sampling(qtbot, window, png_path, pattern):
    v = _open(qtbot, window, png_path)
    c = v.canvas
    c.zoom, c.offset = 4.0, QPointF(0, 0)
    got = []
    c.cursorInfo.connect(got.append)
    qtbot.mouseMove(c, QPoint(4 * 5 + 1, 4 * 7 + 1))
    qtbot.waitUntil(lambda: bool(got))
    info = got[-1]
    assert (info["x"], info["y"]) == (5, 7)
    assert info["rgba"] == tuple(int(x) for x in pattern[7, 5])
