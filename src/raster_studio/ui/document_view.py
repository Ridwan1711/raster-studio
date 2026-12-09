"""A document tab: canvas framed by rulers. Drag from a ruler to add a guide."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QFont, QMouseEvent, QPainter, QPen
from PySide6.QtWidgets import QGridLayout, QWidget

from ..core.commands import SetGuides
from ..core.document import Document, Guide
from .canvas import CanvasWidget

RULER_SIZE = 20


def _tick_step(zoom: float) -> int:
    """Canvas-pixel distance between labelled ticks, ~>= 60 screen px apart."""
    for step in (1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000, 5000, 10000, 20000, 50000):
        if step * zoom >= 60:
            return step
    return 100000


class Ruler(QWidget):
    def __init__(self, canvas: CanvasWidget, orientation: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.canvas = canvas
        self.orientation = orientation  # "h" ruler along the top, "v" along the left
        self.cursor_pos: float | None = None
        self._dragging = False
        if orientation == "h":
            self.setFixedHeight(RULER_SIZE)
        else:
            self.setFixedWidth(RULER_SIZE)
        self.setToolTip("Drag onto the canvas to create a guide")
        canvas.viewChanged.connect(self.update)
        canvas.cursorInfo.connect(self._on_cursor)

    def _on_cursor(self, info) -> None:
        if info is None:
            self.cursor_pos = None
        else:
            self.cursor_pos = info["x"] if self.orientation == "h" else info["y"]
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(35, 36, 40))
        z = self.canvas.zoom
        off = self.canvas.offset.x() if self.orientation == "h" else self.canvas.offset.y()
        length = self.width() if self.orientation == "h" else self.height()
        step = _tick_step(z)
        minor = step / 5 if step >= 5 else step / (2 if step >= 2 else 1)
        start = math.floor((-off) / z / step) * step
        end = (length - off) / z
        font = QFont(p.font())
        font.setPointSizeF(7)
        p.setFont(font)
        p.setPen(QPen(QColor(150, 152, 158), 1))
        v = start
        while v <= end:
            s = round(off + v * z)
            if self.orientation == "h":
                p.drawLine(s, RULER_SIZE - 8, s, RULER_SIZE)
                p.drawText(s + 2, 9, str(int(v)))
            else:
                p.drawLine(RULER_SIZE - 8, s, RULER_SIZE, s)
                p.save()
                p.translate(9, s + 2)
                p.rotate(90)
                p.drawText(0, 0, str(int(v)))
                p.restore()
            m = v + minor
            while minor * z >= 4 and m < v + step - 1e-9:
                ms = round(off + m * z)
                if self.orientation == "h":
                    p.drawLine(ms, RULER_SIZE - 4, ms, RULER_SIZE)
                else:
                    p.drawLine(RULER_SIZE - 4, ms, RULER_SIZE, ms)
                m += minor
            v += step
        if self.cursor_pos is not None:
            p.setPen(QPen(QColor(76, 145, 255), 1))
            s = round(off + (self.cursor_pos + 0.5) * z)
            if self.orientation == "h":
                p.drawLine(s, 0, s, RULER_SIZE)
            else:
                p.drawLine(0, s, RULER_SIZE, s)
        p.setPen(QPen(QColor(20, 20, 22), 1))
        if self.orientation == "h":
            p.drawLine(0, RULER_SIZE - 1, self.width(), RULER_SIZE - 1)
        else:
            p.drawLine(RULER_SIZE - 1, 0, RULER_SIZE - 1, self.height())
        p.end()

    # Dragging out of the top ruler makes a horizontal guide, out of the
    # left ruler a vertical guide.
    def mousePressEvent(self, e: QMouseEvent) -> None:  # noqa: N802
        if e.button() == Qt.MouseButton.LeftButton:
            self._dragging = True

    def mouseReleaseEvent(self, e: QMouseEvent) -> None:  # noqa: N802
        if not self._dragging:
            return
        self._dragging = False
        gpos = self.mapToGlobal(e.position().toPoint())
        cpos = self.canvas.mapFromGlobal(gpos)
        if not self.canvas.rect().contains(cpos):
            return
        c = self.canvas.to_canvas(QPointF(cpos))
        orient = "h" if self.orientation == "h" else "v"
        value = c.y() if orient == "h" else c.x()
        doc = self.canvas.doc
        doc.execute(SetGuides(list(doc.guides) + [Guide(orient, float(round(value)))]))


class DocumentView(QWidget):
    """Canvas + rulers for one document."""

    def __init__(self, doc: Document, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.doc = doc
        self.canvas = CanvasWidget(doc, self)
        self.h_ruler = Ruler(self.canvas, "h", self)
        self.v_ruler = Ruler(self.canvas, "v", self)
        corner = QWidget(self)
        corner.setFixedSize(RULER_SIZE, RULER_SIZE)
        corner.setStyleSheet("background:#232428")
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(0)
        grid.addWidget(corner, 0, 0)
        grid.addWidget(self.h_ruler, 0, 1)
        grid.addWidget(self.v_ruler, 1, 0)
        grid.addWidget(self.canvas, 1, 1)

    def set_rulers_visible(self, visible: bool) -> None:
        for w in (self.h_ruler, self.v_ruler):
            w.setVisible(visible)
        self.layout().itemAtPosition(0, 0).widget().setVisible(visible)

    def dispose(self) -> None:
        self.canvas.detach()
