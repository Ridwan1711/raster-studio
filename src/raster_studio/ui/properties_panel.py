"""Properties of the active layer: opacity, blend, transform, alignment."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..core import actions
from ..core.commands import SetLayerProperty
from ..core.document import Document, DocumentEvent
from ..core.errors import RasterStudioError
from ..core.layers import BlendMode, GroupLayer, RasterLayer, Transform


def _spin(lo: float, hi: float, decimals: int = 2, suffix: str = "", step: float = 1.0) -> QDoubleSpinBox:
    s = QDoubleSpinBox()
    s.setRange(lo, hi)
    s.setDecimals(decimals)
    s.setSingleStep(step)
    s.setSuffix(suffix)
    s.setKeyboardTracking(False)
    s.setAccelerated(True)
    return s


class PropertiesPanel(QWidget):
    errorOccurred = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.doc: Document | None = None
        self.layer_id: str | None = None
        self._unsub = None
        self._loading = False

        self.info = QLabel("No layer selected")
        self.info.setWordWrap(True)
        self.info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self.opacity_slider = QSlider(Qt.Orientation.Horizontal)
        self.opacity_slider.setRange(0, 100)
        self.opacity_spin = QSpinBox()
        self.opacity_spin.setRange(0, 100)
        self.opacity_spin.setSuffix(" %")
        self.opacity_spin.setKeyboardTracking(False)
        orow = QHBoxLayout()
        orow.addWidget(self.opacity_slider, 1)
        orow.addWidget(self.opacity_spin)
        self.blend = QComboBox()
        for m in BlendMode:
            self.blend.addItem(m.value.title(), m.value)
        self.role = QComboBox()
        self.role.addItem("Content", "content")
        self.role.addItem("Reference", "reference")
        self.role.setToolTip("Reference layers are tracing sources; exports can treat them separately.")
        self.mask_enabled = QCheckBox("Mask enabled")

        general = QGroupBox("Layer")
        form = QFormLayout(general)
        form.addRow("Opacity", orow)
        form.addRow("Blend", self.blend)
        form.addRow("Role", self.role)
        form.addRow("", self.mask_enabled)

        self.tx = _spin(-1e6, 1e6, 2, " px")
        self.ty = _spin(-1e6, 1e6, 2, " px")
        self.sx = _spin(0.01, 100000, 2, " %", 5)
        self.sy = _spin(0.01, 100000, 2, " %", 5)
        self.rot = _spin(-360, 360, 2, " °", 1)
        self.keep_aspect = QCheckBox("Keep aspect")
        self.keep_aspect.setChecked(True)
        self.reset_tf = QPushButton("Reset")
        self.reset_tf.setToolTip("Reset scale and rotation (keeps position)")
        tf = QGroupBox("Transform (non-destructive)")
        tgrid = QGridLayout(tf)
        tgrid.addWidget(QLabel("X"), 0, 0)
        tgrid.addWidget(self.tx, 0, 1)
        tgrid.addWidget(QLabel("Y"), 0, 2)
        tgrid.addWidget(self.ty, 0, 3)
        tgrid.addWidget(QLabel("W"), 1, 0)
        tgrid.addWidget(self.sx, 1, 1)
        tgrid.addWidget(QLabel("H"), 1, 2)
        tgrid.addWidget(self.sy, 1, 3)
        tgrid.addWidget(QLabel("Rot"), 2, 0)
        tgrid.addWidget(self.rot, 2, 1)
        tgrid.addWidget(self.keep_aspect, 2, 2, 1, 2)
        tgrid.addWidget(self.reset_tf, 3, 0, 1, 4)

        align = QGroupBox("Align to canvas")
        agrid = QGridLayout(align)
        labels = {
            "left": "Left", "hcenter": "H-Center", "right": "Right",
            "top": "Top", "vcenter": "V-Center", "bottom": "Bottom",
        }
        self.align_buttons = {}
        for i, (mode, text) in enumerate(labels.items()):
            b = QPushButton(text)
            b.clicked.connect(lambda _=False, m=mode: self._align(m))
            agrid.addWidget(b, i // 3, i % 3)
            self.align_buttons[mode] = b

        lay = QVBoxLayout(self)
        lay.addWidget(self.info)
        lay.addWidget(general)
        lay.addWidget(tf)
        lay.addWidget(align)
        lay.addStretch(1)

        self.opacity_slider.valueChanged.connect(self._opacity_from_slider)
        self.opacity_slider.sliderReleased.connect(self._end_gesture)
        self.opacity_spin.valueChanged.connect(self._opacity_from_spin)
        self.blend.currentIndexChanged.connect(self._blend_changed)
        self.role.currentIndexChanged.connect(self._role_changed)
        self.mask_enabled.toggled.connect(self._mask_toggled)
        for w in (self.tx, self.ty, self.sx, self.sy, self.rot):
            w.valueChanged.connect(self._transform_changed)
        self.reset_tf.clicked.connect(self._reset_transform)
        self._groups = (general, tf, align)
        self.refresh()

    # ------------------------------------------------------------------
    def set_document(self, doc: Document | None) -> None:
        if self._unsub:
            self._unsub()
            self._unsub = None
        self.doc = doc
        self.layer_id = None
        if doc is not None:
            self._unsub = doc.subscribe(self._on_event)
        self.refresh()

    def set_layer(self, layer_id: str | None) -> None:
        self.layer_id = layer_id
        self.refresh()

    def _layer(self):
        if self.doc is None or self.layer_id is None:
            return None
        try:
            return self.doc.find(self.layer_id)
        except RasterStudioError:
            return None

    def _on_event(self, ev: DocumentEvent) -> None:
        if ev.kind == "structure" or (ev.kind == "layer" and ev.layer_id == self.layer_id):
            self.refresh()

    def refresh(self) -> None:
        layer = self._layer()
        self._loading = True
        try:
            general, tf, align = self._groups
            if layer is None:
                self.info.setText("No layer selected")
                for g in self._groups:
                    g.setEnabled(False)
                return
            locked = self.doc.is_locked(layer.id)
            is_raster = isinstance(layer, RasterLayer)
            general.setEnabled(not locked)
            tf.setEnabled(is_raster and not locked)
            align.setEnabled(is_raster and not locked)
            self.opacity_slider.setValue(round(layer.opacity * 100))
            self.opacity_spin.setValue(round(layer.opacity * 100))
            self.blend.setEnabled(is_raster)
            self.role.setEnabled(is_raster)
            if isinstance(layer, GroupLayer):
                self.info.setText(f"<b>{layer.name}</b><br>Group · {len(layer.children)} item(s) · pass-through")
                self.mask_enabled.setVisible(False)
                return
            assert isinstance(layer, RasterLayer)
            src = self.doc.sources.get(layer.source_id) if layer.source_id else None
            lines = [f"<b>{layer.name}</b>", f"{layer.width} × {layer.height} px"]
            if src is not None:
                lines.append(f"Source: {src.filename} ({src.format}, {src.mode})")
            if locked:
                lines.append("<i>Locked — unlock to edit</i>")
            self.info.setText("<br>".join(lines))
            self.blend.setCurrentIndex(self.blend.findData(layer.blend_mode.value))
            self.role.setCurrentIndex(self.role.findData(layer.role))
            self.mask_enabled.setVisible(layer.mask is not None)
            self.mask_enabled.setChecked(layer.mask_enabled)
            t = layer.transform
            self.tx.setValue(t.x)
            self.ty.setValue(t.y)
            self.sx.setValue(t.scale_x * 100)
            self.sy.setValue(t.scale_y * 100)
            self.rot.setValue(t.rotation)
        finally:
            self._loading = False

    # ------------------------------------------------------------------
    def _run(self, cmd, mergeable: bool = False) -> None:
        try:
            self.doc.history.push(cmd, mergeable=mergeable)
        except RasterStudioError as exc:
            self.errorOccurred.emit(str(exc))
            self.refresh()

    def _end_gesture(self) -> None:
        if self.doc is not None:
            self.doc.history.close_merge()

    def _opacity_from_slider(self, v: int) -> None:
        if self._loading or self._layer() is None:
            return
        self._run(SetLayerProperty(self.layer_id, "opacity", v / 100.0, label="Change Opacity"),
                  mergeable=self.opacity_slider.isSliderDown())

    def _opacity_from_spin(self, v: int) -> None:
        if self._loading or self._layer() is None:
            return
        self._run(SetLayerProperty(self.layer_id, "opacity", v / 100.0, label="Change Opacity"))

    def _blend_changed(self) -> None:
        if self._loading or not isinstance(self._layer(), RasterLayer):
            return
        self._run(SetLayerProperty(self.layer_id, "blend_mode", self.blend.currentData(), label="Change Blend Mode"))

    def _role_changed(self) -> None:
        if self._loading or not isinstance(self._layer(), RasterLayer):
            return
        self._run(SetLayerProperty(self.layer_id, "role", self.role.currentData(), label="Change Role"))

    def _mask_toggled(self, on: bool) -> None:
        if self._loading or not isinstance(self._layer(), RasterLayer):
            return
        self._run(SetLayerProperty(self.layer_id, "mask_enabled", on, label="Toggle Mask"))

    def _transform_changed(self) -> None:
        layer = self._layer()
        if self._loading or not isinstance(layer, RasterLayer):
            return
        sx, sy = self.sx.value() / 100.0, self.sy.value() / 100.0
        old = layer.transform
        if self.keep_aspect.isChecked():
            if self.sender() is self.sx and old.scale_x:
                sy = old.scale_y * (sx / old.scale_x)
            elif self.sender() is self.sy and old.scale_y:
                sx = old.scale_x * (sy / old.scale_y)
        try:
            new = Transform(self.tx.value(), self.ty.value(), sx, sy, self.rot.value())
        except ValueError as exc:
            self.errorOccurred.emit(str(exc))
            return
        if new != old:
            self._run(SetLayerProperty(layer.id, "transform", new, label="Transform Layer"))

    def _reset_transform(self) -> None:
        layer = self._layer()
        if not isinstance(layer, RasterLayer):
            return
        t = layer.transform
        self._run(SetLayerProperty(layer.id, "transform", Transform(t.x, t.y), label="Reset Transform"))

    def _align(self, mode: str) -> None:
        if self.layer_id is None:
            return
        try:
            actions.align_to_canvas(self.doc, self.layer_id, mode)
        except RasterStudioError as exc:
            self.errorOccurred.emit(str(exc))
