"""The interactive canvas: zoom, pan, pixel-accurate display and layer moving.

The canvas renders the document's visible raster layers with QPainter into
a transparent offscreen buffer (so blend modes blend against layers, not
against the checkerboard), then draws that buffer over the background.
Group/blend semantics match :mod:`raster_studio.core.compositor`.

View-only modes (never change the document or exports):

* **Onion skin**: every visible layer except the active one is drawn at a
  reduced opacity, so the active layer can be traced against them.
* **Compare (difference)**: the active layer is drawn with Difference
  against everything below it; aligned identical pixels turn black.
"""

from __future__ import annotations

import math
from enum import Enum

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QImage,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPen,
    QPixmap,
    QTransform,
    QWheelEvent,
)
from PySide6.QtWidgets import QWidget

from ..core.commands import SetGuides, SetLayerProperty
from ..core.compositor import sample_composite
from ..core.document import Document, DocumentEvent, Guide
from ..core.errors import RasterStudioError
from ..core.layers import BlendMode, RasterLayer, Transform
from .qimage import LayerImageCache

MIN_ZOOM = 0.01
MAX_ZOOM = 256.0
PIXEL_GRID_MIN_ZOOM = 8.0
GUIDE_HIT_PX = 4

COMPOSITION = {
    BlendMode.NORMAL: QPainter.CompositionMode.CompositionMode_SourceOver,
    BlendMode.MULTIPLY: QPainter.CompositionMode.CompositionMode_Multiply,
    BlendMode.SCREEN: QPainter.CompositionMode.CompositionMode_Screen,
    BlendMode.OVERLAY: QPainter.CompositionMode.CompositionMode_Overlay,
    BlendMode.DARKEN: QPainter.CompositionMode.CompositionMode_Darken,
    BlendMode.LIGHTEN: QPainter.CompositionMode.CompositionMode_Lighten,
    BlendMode.DIFFERENCE: QPainter.CompositionMode.CompositionMode_Difference,
}


class Tool(str, Enum):
    MOVE = "move"
    PAN = "pan"
    SAMPLE = "sample"


class Background(str, Enum):
    CHECKER = "checker"
    DARK = "dark"
    LIGHT = "light"
    CUSTOM = "custom"


def layer_qtransform(layer: RasterLayer) -> QTransform:
    m = layer.transform.matrix(layer.width, layer.height)
    return QTransform(m[0, 0], m[1, 0], m[0, 1], m[1, 1], m[0, 2], m[1, 2])


def make_checker(size: int = 8, light: str = "#d8d8d8", dark: str = "#a8a8a8") -> QPixmap:
    pm = QPixmap(size * 2, size * 2)
    pm.fill(QColor(light))
    p = QPainter(pm)
    p.fillRect(0, 0, size, size, QColor(dark))
    p.fillRect(size, size, size, size, QColor(dark))
    p.end()
    return pm


class CanvasWidget(QWidget):
    viewChanged = Signal()
    cursorInfo = Signal(object)  # dict or None
    statusMessage = Signal(str)

    def __init__(self, doc: Document, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.doc = doc
        self.zoom = 1.0
        self.offset = QPointF(0, 0)
        self.active_layer_id: str | None = None
        self.tool = Tool.MOVE
        self.background = Background.CHECKER
        self.custom_bg = QColor(128, 128, 128)
        self.show_grid = False
        self.grid_size = 16
        self.grid_color = QColor(0, 200, 255, 90)
        self.show_pixel_grid = True
        self.show_guides = True
        self.onion_skin = False
        self.onion_opacity = 0.35
        self.compare_difference = False
        self.show_active_outline = True
        self._cache = LayerImageCache()
        self._checker = make_checker()
        self._space_down = False
        self._drag_mode: str | None = None
        self._drag_start = QPointF()
        self._drag_origin_transform: Transform | None = None
        self._drag_guide_index: int | None = None
        self._pan_origin = QPointF()
        self._fitted_once = False
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAcceptDrops(False)  # main window handles file drops
        self.setMinimumSize(200, 150)
        self._unsub = doc.subscribe(self._on_doc_event)

    # ------------------------------------------------------------------
    # coordinates
    def view_transform(self) -> QTransform:
        return QTransform(self.zoom, 0, 0, self.zoom, self.offset.x(), self.offset.y())

    def to_canvas(self, p: QPointF) -> QPointF:
        return QPointF((p.x() - self.offset.x()) / self.zoom, (p.y() - self.offset.y()) / self.zoom)

    def to_screen(self, p: QPointF) -> QPointF:
        return QPointF(p.x() * self.zoom + self.offset.x(), p.y() * self.zoom + self.offset.y())

    def canvas_screen_rect(self) -> QRectF:
        return QRectF(self.offset.x(), self.offset.y(), self.doc.width * self.zoom, self.doc.height * self.zoom)

    # ------------------------------------------------------------------
    # view control
    def set_zoom(self, zoom: float, anchor: QPointF | None = None) -> None:
        zoom = max(MIN_ZOOM, min(MAX_ZOOM, zoom))
        if anchor is None:
            anchor = QPointF(self.width() / 2, self.height() / 2)
        c = self.to_canvas(anchor)
        self.zoom = zoom
        self.offset = QPointF(anchor.x() - c.x() * zoom, anchor.y() - c.y() * zoom)
        self._snap_offset()
        self.update()
        self.viewChanged.emit()

    def _snap_offset(self) -> None:
        # At integer zoom levels keep pixel edges on device pixels (no shimmer).
        if self.zoom >= 1 and float(self.zoom).is_integer():
            self.offset = QPointF(round(self.offset.x()), round(self.offset.y()))

    def zoom_in(self) -> None:
        self.set_zoom(self._next_zoom(+1))

    def zoom_out(self) -> None:
        self.set_zoom(self._next_zoom(-1))

    def _next_zoom(self, direction: int) -> float:
        steps = [0.01, 0.02, 0.05, 0.1, 0.125, 0.167, 0.25, 0.333, 0.5, 0.667, 1, 1.5, 2, 3, 4, 6, 8, 12, 16, 24, 32, 48, 64, 96, 128, 192, 256]
        if direction > 0:
            return next((s for s in steps if s > self.zoom * 1.001), MAX_ZOOM)
        return next((s for s in reversed(steps) if s < self.zoom / 1.001), MIN_ZOOM)

    def fit(self) -> None:
        if self.width() < 10 or self.height() < 10:
            return
        margin = 24
        z = min((self.width() - 2 * margin) / self.doc.width, (self.height() - 2 * margin) / self.doc.height)
        self.zoom = max(MIN_ZOOM, min(MAX_ZOOM, z))
        self.offset = QPointF(
            (self.width() - self.doc.width * self.zoom) / 2, (self.height() - self.doc.height * self.zoom) / 2
        )
        self._snap_offset()
        self.update()
        self.viewChanged.emit()

    def actual_size(self) -> None:
        self.set_zoom(1.0)
        self.offset = QPointF(round((self.width() - self.doc.width) / 2), round((self.height() - self.doc.height) / 2))
        self.update()
        self.viewChanged.emit()

    def pan_by(self, dx: float, dy: float) -> None:
        self.offset += QPointF(dx, dy)
        self.update()
        self.viewChanged.emit()

    def set_tool(self, tool: Tool) -> None:
        self.tool = tool
        self._update_cursor()

    def set_active_layer(self, layer_id: str | None) -> None:
        self.active_layer_id = layer_id
        self.update()

    def active_raster(self) -> RasterLayer | None:
        if not self.active_layer_id:
            return None
        try:
            layer = self.doc.find(self.active_layer_id)
        except RasterStudioError:
            return None
        return layer if isinstance(layer, RasterLayer) else None

    # ------------------------------------------------------------------
    def _on_doc_event(self, ev: DocumentEvent) -> None:
        if ev.kind == "structure":
            self._cache.prune({layer.id for layer in self.doc.layers()})
        if ev.kind != "history":
            self.update()

    def closeEvent(self, e) -> None:  # noqa: N802
        self._unsub()
        super().closeEvent(e)

    def detach(self) -> None:
        self._unsub()

    def showEvent(self, e) -> None:  # noqa: N802
        super().showEvent(e)
        if not self._fitted_once:
            self._fitted_once = True
            self.fit()

    # ------------------------------------------------------------------
    # rendering
    def render_layers(self, painter: QPainter, view: QTransform, *, nearest: bool) -> None:
        """Draw the document's layers with ``view`` (canvas -> device)."""
        stack = self.doc.effective_layers()
        active = self.active_layer_id
        scale = math.sqrt(abs(view.determinant())) or 1.0
        for layer, opacity in stack:
            mode = layer.blend_mode
            if self.onion_skin and layer.id != active:
                opacity *= self.onion_opacity
            if self.compare_difference and layer.id == active:
                mode = BlendMode.DIFFERENCE
            if opacity <= 0:
                continue
            lt = layer_qtransform(layer)
            eff_scale = scale * math.sqrt(abs(lt.determinant()))
            level = 0
            if not nearest and eff_scale < 0.5:
                level = min(6, int(math.floor(math.log2(1.0 / eff_scale))))
            img = self._cache.get(layer, level)
            fx = layer.width / img.width()
            fy = layer.height / img.height()
            t = QTransform.fromScale(fx, fy) * lt * view
            painter.setTransform(t)
            painter.setOpacity(opacity)
            painter.setCompositionMode(COMPOSITION[mode])
            smooth = not nearest
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, smooth)
            painter.drawImage(0, 0, img)
        painter.resetTransform()
        painter.setOpacity(1.0)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)

    def render_to_image(self, width: int, height: int, view: QTransform | None = None, *, nearest: bool = True) -> QImage:
        """Render the layers alone into a transparent image (used by tests)."""
        img = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        self.render_layers(p, view or QTransform(), nearest=nearest)
        p.end()
        return img

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(27, 28, 31))
        crect = self.canvas_screen_rect()
        visible = crect.intersected(QRectF(self.rect()))
        if not visible.isEmpty():
            self._paint_background(p, crect, visible)
            buf = QImage(self.size(), QImage.Format.Format_ARGB32_Premultiplied)
            buf.fill(Qt.GlobalColor.transparent)
            bp = QPainter(buf)
            bp.setClipRect(visible)
            self.render_layers(bp, self.view_transform(), nearest=self.zoom >= 1.0)
            bp.end()
            p.drawImage(0, 0, buf)
        self._paint_overlays(p, crect)
        p.end()

    def _paint_background(self, p: QPainter, crect: QRectF, visible: QRectF) -> None:
        if self.background == Background.CHECKER:
            brush = QBrush(self._checker)
            brush.setTransform(QTransform.fromTranslate(crect.x(), crect.y()))
            p.fillRect(visible, brush)
        elif self.background == Background.DARK:
            p.fillRect(visible, QColor(40, 40, 40))
        elif self.background == Background.LIGHT:
            p.fillRect(visible, QColor(250, 250, 250))
        else:
            p.fillRect(visible, self.custom_bg)

    def _paint_overlays(self, p: QPainter, crect: QRectF) -> None:
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        p.setPen(QPen(QColor(0, 0, 0, 160), 1))
        p.drawRect(crect.adjusted(-1, -1, 0, 0))
        view_canvas = QRectF(self.to_canvas(QPointF(0, 0)), self.to_canvas(QPointF(self.width(), self.height())))
        x0 = max(0, int(math.floor(view_canvas.left())))
        y0 = max(0, int(math.floor(view_canvas.top())))
        x1 = min(self.doc.width, int(math.ceil(view_canvas.right())))
        y1 = min(self.doc.height, int(math.ceil(view_canvas.bottom())))
        if self.show_pixel_grid and self.zoom >= PIXEL_GRID_MIN_ZOOM and x1 > x0 and y1 > y0:
            p.setPen(QPen(QColor(128, 128, 128, 70), 1))
            for x in range(x0, x1 + 1):
                sx = round(self.offset.x() + x * self.zoom)
                p.drawLine(sx, round(crect.top()), sx, round(crect.bottom()))
            for y in range(y0, y1 + 1):
                sy = round(self.offset.y() + y * self.zoom)
                p.drawLine(round(crect.left()), sy, round(crect.right()), sy)
        if self.show_grid and self.grid_size * self.zoom >= 4 and x1 > x0:
            p.setPen(QPen(self.grid_color, 1))
            g = self.grid_size
            for x in range((x0 // g) * g, x1 + 1, g):
                sx = round(self.offset.x() + x * self.zoom)
                p.drawLine(sx, round(crect.top()), sx, round(crect.bottom()))
            for y in range((y0 // g) * g, y1 + 1, g):
                sy = round(self.offset.y() + y * self.zoom)
                p.drawLine(round(crect.left()), sy, round(crect.right()), sy)
        layer = self.active_raster()
        if self.show_active_outline and layer is not None and layer.visible:
            pen = QPen(QColor(76, 145, 255), 1, Qt.PenStyle.DashLine)
            p.setPen(pen)
            poly = (layer_qtransform(layer) * self.view_transform()).mapToPolygon(QRect(0, 0, layer.width, layer.height))
            p.drawPolygon(poly)
        if self.show_guides:
            p.setPen(QPen(QColor(0, 230, 255, 200), 1))
            for g in self.doc.guides:
                if g.orientation == "h":
                    sy = round(self.offset.y() + g.position * self.zoom)
                    p.drawLine(0, sy, self.width(), sy)
                else:
                    sx = round(self.offset.x() + g.position * self.zoom)
                    p.drawLine(sx, 0, sx, self.height())

    # ------------------------------------------------------------------
    # input
    def _update_cursor(self) -> None:
        if self._drag_mode == "pan":
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        elif self._space_down or self.tool == Tool.PAN:
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        elif self.tool == Tool.SAMPLE:
            self.setCursor(Qt.CursorShape.CrossCursor)
        else:
            self.setCursor(Qt.CursorShape.ArrowCursor)

    def _guide_at(self, pos: QPointF) -> int | None:
        if not self.show_guides:
            return None
        for i, g in enumerate(self.doc.guides):
            if g.orientation == "h" and abs(self.offset.y() + g.position * self.zoom - pos.y()) <= GUIDE_HIT_PX:
                return i
            if g.orientation == "v" and abs(self.offset.x() + g.position * self.zoom - pos.x()) <= GUIDE_HIT_PX:
                return i
        return None

    def mousePressEvent(self, e: QMouseEvent) -> None:  # noqa: N802
        pos = e.position()
        if e.button() == Qt.MouseButton.MiddleButton or (
            e.button() == Qt.MouseButton.LeftButton and (self._space_down or self.tool == Tool.PAN)
        ):
            self._drag_mode = "pan"
            self._pan_origin = pos
            self._update_cursor()
            return
        if e.button() != Qt.MouseButton.LeftButton:
            return
        if self.tool == Tool.SAMPLE:
            self._emit_cursor(pos, sticky=True)
            return
        gi = self._guide_at(pos)
        if gi is not None:
            self._drag_mode = "guide"
            self._drag_guide_index = gi
            return
        layer = self.active_raster()
        if layer is None:
            self.statusMessage.emit("Select a raster layer to move it.")
            return
        if self.doc.is_locked(layer.id):
            self.statusMessage.emit(f"Layer '{layer.name}' is locked.")
            return
        self._drag_mode = "move"
        self._drag_start = self.to_canvas(pos)
        self._drag_origin_transform = layer.transform
        self.doc.history.close_merge()

    def mouseMoveEvent(self, e: QMouseEvent) -> None:  # noqa: N802
        pos = e.position()
        if self._drag_mode == "pan":
            d = pos - self._pan_origin
            self._pan_origin = pos
            self.pan_by(d.x(), d.y())
            return
        if self._drag_mode == "guide" and self._drag_guide_index is not None:
            c = self.to_canvas(pos)
            guides = list(self.doc.guides)
            g = guides[self._drag_guide_index]
            val = c.y() if g.orientation == "h" else c.x()
            guides[self._drag_guide_index] = Guide(g.orientation, float(round(val)))
            self.doc.history.push(SetGuides(guides), mergeable=True)
            return
        if self._drag_mode == "move" and self._drag_origin_transform is not None:
            layer = self.active_raster()
            if layer is not None:
                c = self.to_canvas(pos)
                dx = c.x() - self._drag_start.x()
                dy = c.y() - self._drag_start.y()
                if e.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                    if abs(dx) > abs(dy):
                        dy = 0
                    else:
                        dx = 0
                t0 = self._drag_origin_transform
                # Whole-pixel moves keep untransformed layers pixel-exact.
                new = Transform(t0.x + round(dx), t0.y + round(dy), t0.scale_x, t0.scale_y, t0.rotation)
                if new != layer.transform:
                    try:
                        self.doc.history.push(
                            SetLayerProperty(layer.id, "transform", new, label="Move Layer"), mergeable=True
                        )
                    except RasterStudioError as exc:
                        self.statusMessage.emit(str(exc))
                        self._drag_mode = None
        self._emit_cursor(pos)

    def mouseReleaseEvent(self, e: QMouseEvent) -> None:  # noqa: N802
        if self._drag_mode == "guide" and self._drag_guide_index is not None:
            # Dropping a guide outside the canvas removes it.
            g = self.doc.guides[self._drag_guide_index]
            limit = self.doc.height if g.orientation == "h" else self.doc.width
            if not 0 <= g.position <= limit:
                guides = [x for i, x in enumerate(self.doc.guides) if i != self._drag_guide_index]
                self.doc.history.push(SetGuides(guides), mergeable=True)
        self._drag_mode = None
        self._drag_guide_index = None
        self._drag_origin_transform = None
        self.doc.history.close_merge()
        self._update_cursor()

    def wheelEvent(self, e: QWheelEvent) -> None:  # noqa: N802
        delta = e.angleDelta()
        if e.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.pan_by(delta.y() / 2, 0)
            return
        steps = delta.y() / 120.0
        if steps == 0:
            return
        self.set_zoom(self.zoom * (1.2 ** steps), e.position())

    def keyPressEvent(self, e: QKeyEvent) -> None:  # noqa: N802
        if e.key() == Qt.Key.Key_Space and not e.isAutoRepeat():
            self._space_down = True
            self._update_cursor()
            return
        arrows = {
            Qt.Key.Key_Left: (-1, 0),
            Qt.Key.Key_Right: (1, 0),
            Qt.Key.Key_Up: (0, -1),
            Qt.Key.Key_Down: (0, 1),
        }
        if e.key() in arrows:
            layer = self.active_raster()
            if layer is None:
                return
            step = 10 if e.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1
            dx, dy = arrows[e.key()]
            t = layer.transform
            try:
                self.doc.history.push(
                    SetLayerProperty(
                        layer.id,
                        "transform",
                        Transform(t.x + dx * step, t.y + dy * step, t.scale_x, t.scale_y, t.rotation),
                        label="Nudge Layer",
                    ),
                    mergeable=True,
                )
            except RasterStudioError as exc:
                self.statusMessage.emit(str(exc))
            return
        super().keyPressEvent(e)

    def keyReleaseEvent(self, e: QKeyEvent) -> None:  # noqa: N802
        if e.key() == Qt.Key.Key_Space and not e.isAutoRepeat():
            self._space_down = False
            self._update_cursor()
            return
        super().keyReleaseEvent(e)

    def leaveEvent(self, _e) -> None:  # noqa: N802
        self.cursorInfo.emit(None)

    def _emit_cursor(self, pos: QPointF, sticky: bool = False) -> None:
        c = self.to_canvas(pos)
        x, y = int(math.floor(c.x())), int(math.floor(c.y()))
        info: dict = {"x": x, "y": y, "inside": 0 <= x < self.doc.width and 0 <= y < self.doc.height, "sticky": sticky}
        if info["inside"]:
            info["rgba"] = sample_composite(self.doc, x, y)
            layer = self.active_raster()
            if layer is not None:
                info["layer"] = self._sample_layer(layer, c)
        self.cursorInfo.emit(info)

    @staticmethod
    def _sample_layer(layer: RasterLayer, c: QPointF):
        inv, ok = layer_qtransform(layer).inverted()
        if not ok:
            return None
        lp = inv.map(c)
        lx, ly = int(math.floor(lp.x())), int(math.floor(lp.y()))
        if 0 <= lx < layer.width and 0 <= ly < layer.height:
            r, g, b, a = (int(v) for v in layer.pixels[ly, lx])
            return {"x": lx, "y": ly, "rgba": (r, g, b, a)}
        return None
