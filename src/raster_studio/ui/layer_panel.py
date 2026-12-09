"""Layer tree panel: visibility, lock, rename, select, drag-reorder."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QAction, QDropEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QToolBar,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core.commands import MoveLayer, SetLayerProperty
from ..core.document import Document, DocumentEvent
from ..core.errors import RasterStudioError
from ..core.layers import GroupLayer, Layer, RasterLayer

ID_ROLE = Qt.ItemDataRole.UserRole
COL_VIS, COL_LOCK, COL_NAME = 0, 1, 2


class _LayerTree(QTreeWidget):
    dropRequested = Signal(str, str, int)  # layer_id, parent_id, index

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.doc: Document | None = None
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)

    def dropEvent(self, e: QDropEvent) -> None:  # noqa: N802
        if self.doc is None:
            e.ignore()
            return
        dragged = self.currentItem()
        target = self.itemAt(e.position().toPoint())
        if dragged is None:
            e.ignore()
            return
        lid = dragged.data(COL_NAME, ID_ROLE)
        pos = self.dropIndicatorPosition()
        try:
            if target is None or pos == QAbstractItemView.DropIndicatorPosition.OnViewport:
                parent_id, index = "root", len(self.doc.root.children)
            else:
                tid = target.data(COL_NAME, ID_ROLE)
                tlayer = self.doc.find(tid)
                if pos == QAbstractItemView.DropIndicatorPosition.OnItem and isinstance(tlayer, GroupLayer):
                    parent_id, index = tid, len(tlayer.children)
                else:
                    parent = self.doc.parent_of(tid)
                    tidx = self.doc.index_of(tid)
                    # The list is shown top-first, so "above" means a higher index.
                    index = tidx + 1 if pos == QAbstractItemView.DropIndicatorPosition.AboveItem else tidx
                    parent_id = parent.id
                    if self.doc.parent_of(lid).id == parent_id and self.doc.index_of(lid) < index:
                        index -= 1
        except RasterStudioError:
            e.ignore()
            return
        e.setDropAction(Qt.DropAction.IgnoreAction)  # we rebuild from the model
        e.accept()
        self.dropRequested.emit(lid, parent_id, index)


class LayerPanel(QWidget):
    activeLayerChanged = Signal(object)  # str | None
    errorOccurred = Signal(str)

    def __init__(self, actions: list[QAction | None], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.doc: Document | None = None
        self._unsub = None
        self._building = False
        self.tree = _LayerTree(self)
        self.tree.setColumnCount(3)
        self.tree.setHeaderHidden(True)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tree.setAlternatingRowColors(True)
        self.tree.setIndentation(14)
        hdr = self.tree.header()
        hdr.setSectionResizeMode(COL_VIS, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(COL_LOCK, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(COL_NAME, QHeaderView.ResizeMode.Stretch)
        hdr.setStretchLastSection(True)
        self.tree.setColumnWidth(COL_VIS, 26)
        self.tree.setColumnWidth(COL_LOCK, 26)
        self.tree.setTreePosition(COL_NAME)
        self.tree.itemChanged.connect(self._on_item_changed)
        self.tree.itemSelectionChanged.connect(self._on_selection)
        self.tree.itemClicked.connect(self._on_clicked)
        self.tree.dropRequested.connect(self._on_drop)
        bar = QToolBar(self)
        bar.setIconSize(QSize(16, 16))
        bar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        for a in actions:
            if a is None:
                bar.addSeparator()
            else:
                bar.addAction(a)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.tree)
        lay.addWidget(bar)

    # ------------------------------------------------------------------
    def set_document(self, doc: Document | None) -> None:
        if self._unsub:
            self._unsub()
            self._unsub = None
        self.doc = doc
        self.tree.doc = doc
        if doc is not None:
            self._unsub = doc.subscribe(self._on_event)
        self.rebuild()

    def selected_ids(self) -> list[str]:
        return [it.data(COL_NAME, ID_ROLE) for it in self.tree.selectedItems()]

    def current_id(self) -> str | None:
        it = self.tree.currentItem()
        return it.data(COL_NAME, ID_ROLE) if it is not None else None

    def select(self, layer_id: str | None) -> None:
        if layer_id is None:
            self.tree.clearSelection()
            return
        it = self._find_item(layer_id)
        if it is not None:
            self.tree.setCurrentItem(it)

    # ------------------------------------------------------------------
    def _find_item(self, layer_id: str) -> QTreeWidgetItem | None:
        stack = [self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount())]
        while stack:
            it = stack.pop()
            if it.data(COL_NAME, ID_ROLE) == layer_id:
                return it
            stack.extend(it.child(i) for i in range(it.childCount()))
        return None

    def _fill(self, it: QTreeWidgetItem, layer: Layer) -> None:
        it.setText(COL_VIS, "👁" if layer.visible else "·")
        it.setToolTip(COL_VIS, "Toggle visibility")
        it.setText(COL_LOCK, "🔒" if layer.locked else "")
        it.setToolTip(COL_LOCK, "Toggle lock")
        label = layer.name
        if isinstance(layer, RasterLayer):
            extras = []
            if layer.role == "reference":
                extras.append("ref")
            if layer.opacity < 1:
                extras.append(f"{round(layer.opacity * 100)}%")
            if layer.blend_mode.value != "normal":
                extras.append(layer.blend_mode.value)
            if layer.mask is not None:
                extras.append("mask")
            if extras:
                label += "   [" + ", ".join(extras) + "]"
            it.setToolTip(COL_NAME, f"{layer.width}×{layer.height} px raster layer")
        else:
            it.setToolTip(COL_NAME, "Group (pass-through)")
        it.setText(COL_NAME, label)
        it.setData(COL_NAME, ID_ROLE, layer.id)
        flags = (
            Qt.ItemFlag.ItemIsEnabled
            | Qt.ItemFlag.ItemIsSelectable
            | Qt.ItemFlag.ItemIsEditable
            | Qt.ItemFlag.ItemIsDragEnabled
        )
        if isinstance(layer, GroupLayer):
            flags |= Qt.ItemFlag.ItemIsDropEnabled
        it.setFlags(flags)

    def rebuild(self) -> None:
        current = self.current_id()
        selected = set(self.selected_ids())
        self._building = True
        self.tree.clear()
        if self.doc is not None:

            def add(parent_item, group: GroupLayer) -> None:
                for layer in reversed(group.children):
                    it = QTreeWidgetItem()
                    self._fill(it, layer)
                    if parent_item is None:
                        self.tree.addTopLevelItem(it)
                    else:
                        parent_item.addChild(it)
                    if isinstance(layer, GroupLayer):
                        add(it, layer)
                        it.setExpanded(layer.expanded)
                    if layer.id in selected:
                        it.setSelected(True)

            add(None, self.doc.root)
            if current:
                it = self._find_item(current)
                if it is not None:
                    self.tree.setCurrentItem(it)
        self._building = False
        self._on_selection()

    def _on_event(self, ev: DocumentEvent) -> None:
        if ev.kind == "structure":
            self.rebuild()
        elif ev.kind == "layer" and ev.layer_id:
            it = self._find_item(ev.layer_id)
            if it is not None:
                self._building = True
                self._fill(it, self.doc.find(ev.layer_id))
                self._building = False

    def _on_item_changed(self, it: QTreeWidgetItem, col: int) -> None:
        if self._building or self.doc is None or col != COL_NAME:
            return
        lid = it.data(COL_NAME, ID_ROLE)
        layer = self.doc.find(lid)
        text = it.text(COL_NAME)
        if "   [" in text:
            text = text.split("   [", 1)[0]
        if text.strip() and text != layer.name:
            self._run(SetLayerProperty(lid, "name", text, label="Rename Layer"))
        else:
            self._building = True
            self._fill(it, layer)
            self._building = False

    def _on_clicked(self, it: QTreeWidgetItem, col: int) -> None:
        if self.doc is None:
            return
        lid = it.data(COL_NAME, ID_ROLE)
        layer = self.doc.find(lid)
        if col == COL_VIS:
            self._run(SetLayerProperty(lid, "visible", not layer.visible, label="Toggle Visibility"))
        elif col == COL_LOCK:
            self._run(SetLayerProperty(lid, "locked", not layer.locked, label="Toggle Lock"))

    def _on_selection(self) -> None:
        if self._building:
            return
        self.activeLayerChanged.emit(self.current_id())

    def _on_drop(self, lid: str, parent_id: str, index: int) -> None:
        self._run(MoveLayer(lid, parent_id, index))
        self.select(lid)

    def _run(self, cmd) -> None:
        try:
            self.doc.execute(cmd)
        except RasterStudioError as exc:
            self.errorOccurred.emit(str(exc))
