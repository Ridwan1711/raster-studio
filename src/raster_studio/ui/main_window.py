"""Main application window."""

from __future__ import annotations

import colorsys
import logging
from functools import partial
from pathlib import Path

from PySide6.QtCore import QByteArray, QSettings, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QColor, QDragEnterEvent, QDropEvent, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QColorDialog,
    QDockWidget,
    QFileDialog,
    QInputDialog,
    QLabel,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QTabWidget,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from .. import APP_NAME, __version__
from ..core import actions
from ..core.align import AlignmentError, estimate_alignment
from ..core.commands import (
    DuplicateLayer,
    GroupLayers,
    RemoveLayer,
    SetLayerProperty,
    UngroupLayer,
    move_layer_by,
)
from ..core.compositor import composite
from ..core.document import Document, DocumentEvent
from ..core.errors import RasterStudioError
from ..core.image_io import SUPPORTED_EXTENSIONS, decode_rgba, load_source, save_png
from ..core.layers import GroupLayer, RasterLayer
from ..core.project import PROJECT_EXTENSION, load_project, save_project
from .canvas import Background, Tool
from .document_view import DocumentView
from .layer_panel import LayerPanel
from .properties_panel import PropertiesPanel
from .workers import run_in_background

log = logging.getLogger("raster_studio.ui")

IMAGE_FILTER = "Images (" + " ".join(f"*{e}" for e in sorted(SUPPORTED_EXTENSIONS)) + ")"
PROJECT_FILTER = f"Raster Studio project (*{PROJECT_EXTENSION})"
OPEN_FILTER = f"Images and projects (*{PROJECT_EXTENSION} " + " ".join(f"*{e}" for e in sorted(SUPPORTED_EXTENSIONS)) + f");;{IMAGE_FILTER};;{PROJECT_FILTER}"


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.resize(1440, 900)
        self.setAcceptDrops(True)
        self.settings = QSettings("RasterStudio", "RasterStudio")
        self._doc_unsub = None
        self._active_layer: str | None = None
        self._busy = 0

        self.tabs = QTabWidget()
        self.tabs.setTabsClosable(True)
        self.tabs.setMovable(True)
        self.tabs.setDocumentMode(True)
        self.tabs.tabCloseRequested.connect(self.close_tab)
        self.empty = QLabel(
            "<div style='color:#8a8d94;font-size:13pt'>Drop an image or project here<br>"
            "<span style='font-size:9pt'>or use File → Open (Ctrl+O)</span></div>"
        )
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.tabs.addTab(self.empty, "Start")
        self.tabs.tabBar().setTabButton(0, self.tabs.tabBar().ButtonPosition.RightSide, None)
        self.setCentralWidget(self.tabs)

        self._build_actions()
        self._build_menus()
        self._build_tools()
        self._build_docks()
        self._build_status()
        self._restore_settings()
        self.tabs.currentChanged.connect(self._on_tab_changed)
        self._update_actions()

    # ------------------------------------------------------------------
    # construction
    def _act(self, text: str, slot=None, shortcut=None, tip: str | None = None, checkable=False) -> QAction:
        a = QAction(text, self)
        if shortcut:
            a.setShortcut(QKeySequence(shortcut))
        if tip:
            a.setToolTip(tip)
            a.setStatusTip(tip)
        a.setCheckable(checkable)
        if slot is not None:
            a.triggered.connect(slot)
        return a

    def _build_actions(self) -> None:
        S = QKeySequence.StandardKey
        self.a_new = self._act("&New Canvas…", self.new_canvas, S.New)
        self.a_open = self._act("&Open…", self.open_dialog, S.Open, "Open an image (as a new document) or a .raster project")
        self.a_import = self._act("Import Image as &Layer…", self.import_layer_dialog, "Ctrl+Shift+I")
        self.a_overlay = self._act(
            "Add &Reference Overlay…", self.overlay_dialog, "Ctrl+Shift+O",
            "Load an image above the current layers at 50% opacity as a tracing reference (unlocked so it can be aligned)",
        )
        self.a_save = self._act("&Save", self.save, S.Save)
        self.a_save_as = self._act("Save &As…", self.save_as, S.SaveAs)
        self.a_export = self._act("&Export Composite PNG…", self.export_png, "Ctrl+E")
        self.a_close = self._act("&Close", lambda: self.close_tab(self.tabs.currentIndex()), S.Close)
        self.a_quit = self._act("&Quit", self.close, S.Quit)

        self.a_undo = self._act("&Undo", self.undo, S.Undo)
        self.a_redo = self._act("&Redo", self.redo, S.Redo)
        # Windows users expect Ctrl+Y as well
        self.a_redo.setShortcuts([QKeySequence(S.Redo), QKeySequence("Ctrl+Y")])

        self.a_zoom_in = self._act("Zoom &In", lambda: self._canvas_call("zoom_in"), S.ZoomIn)
        self.a_zoom_in.setShortcuts([QKeySequence(S.ZoomIn), QKeySequence("Ctrl+=")])
        self.a_zoom_out = self._act("Zoom &Out", lambda: self._canvas_call("zoom_out"), S.ZoomOut)
        self.a_fit = self._act("&Fit to Window", lambda: self._canvas_call("fit"), "Ctrl+0")
        self.a_actual = self._act("&Actual Pixels (100%)", lambda: self._canvas_call("actual_size"), "Ctrl+1")
        self.a_grid = self._act("&Grid", self._sync_view_flags, "Ctrl+'", checkable=True)
        self.a_pixel_grid = self._act("&Pixel Grid (≥ 800%)", self._sync_view_flags, checkable=True)
        self.a_pixel_grid.setChecked(True)
        self.a_rulers = self._act("&Rulers", self._sync_view_flags, "Ctrl+R", checkable=True)
        self.a_rulers.setChecked(True)
        self.a_guides = self._act("G&uides", self._sync_view_flags, "Ctrl+;", checkable=True)
        self.a_guides.setChecked(True)
        self.a_clear_guides = self._act("Clear Guides", self.clear_guides)
        self.a_grid_size = self._act("Grid &Spacing…", self.set_grid_size)
        self.a_onion = self._act(
            "&Onion Skin", self._sync_view_flags, "O", "Fade every layer except the active one (view only)", True
        )
        self.a_compare = self._act(
            "&Compare (Difference)", self._sync_view_flags, "D",
            "Show the active layer as a difference against the layers below (view only)", True,
        )
        self.bg_group = QActionGroup(self)
        self.bg_actions = {}
        for bg, label in (
            (Background.CHECKER, "Checkerboard"),
            (Background.DARK, "Dark"),
            (Background.LIGHT, "Light"),
            (Background.CUSTOM, "Custom Color…"),
        ):
            a = self._act(label, partial(self.set_background, bg), checkable=True)
            self.bg_group.addAction(a)
            self.bg_actions[bg] = a
        self.bg_actions[Background.CHECKER].setChecked(True)

        self.a_new_layer = self._act("New Layer", self.new_layer, "Ctrl+Shift+N", "New transparent layer")
        self.a_new_group = self._act("New Group", self.new_group, "Ctrl+Shift+G", "New empty group")
        self.a_dup = self._act("Duplicate", self.duplicate_layer, "Ctrl+J", "Duplicate the active layer")
        self.a_delete = self._act("Delete", self.delete_layer, "Delete", "Delete the active layer")
        self.a_up = self._act("Raise", lambda: self.move_layer(+1), "Ctrl+]", "Move layer up")
        self.a_down = self._act("Lower", lambda: self.move_layer(-1), "Ctrl+[", "Move layer down")
        self.a_group = self._act("Group", self.group_selected, "Ctrl+G", "Group the selected layers")
        self.a_ungroup = self._act("Ungroup", self.ungroup, "Ctrl+Shift+U")
        self.a_lock = self._act("Toggle Lock", self.toggle_lock, "Ctrl+/")
        self.a_autoalign = self._act(
            "Auto-Align to Layer…", self.auto_align,
            tip="Estimate move/scale/rotation that overlays the active layer on another layer (feature matching)",
        )

        self.tool_group = QActionGroup(self)
        self.tool_actions = {}
        for tool, label, key, tip in (
            (Tool.MOVE, "Move", "V", "Move the active layer (arrows nudge 1 px, Shift+arrows 10 px). Drag guides."),
            (Tool.PAN, "Hand", "H", "Pan the canvas (or hold Space / use the middle mouse button)"),
            (Tool.SAMPLE, "Sample", "I", "Click to pin a pixel's color in the inspector"),
        ):
            a = self._act(label, partial(self.set_tool, tool), key, tip, True)
            self.tool_group.addAction(a)
            self.tool_actions[tool] = a
        self.tool_actions[Tool.MOVE].setChecked(True)
        self.a_about = self._act("&About", self.about)

    def _build_menus(self) -> None:
        mb = self.menuBar()
        m = mb.addMenu("&File")
        for a in (self.a_new, self.a_open, None, self.a_import, self.a_overlay, None, self.a_save, self.a_save_as,
                  self.a_export, None, self.a_close, self.a_quit):
            m.addSeparator() if a is None else m.addAction(a)
        self.recent_menu = m.addMenu("Open &Recent")
        m.insertMenu(self.a_import, self.recent_menu)
        m = mb.addMenu("&Edit")
        m.addAction(self.a_undo)
        m.addAction(self.a_redo)
        m = mb.addMenu("&View")
        for a in (self.a_zoom_in, self.a_zoom_out, self.a_fit, self.a_actual, None, self.a_rulers, self.a_guides,
                  self.a_clear_guides, self.a_grid, self.a_grid_size, self.a_pixel_grid, None, self.a_onion,
                  self.a_compare):
            m.addSeparator() if a is None else m.addAction(a)
        bg = m.addMenu("Canvas &Background")
        for a in self.bg_actions.values():
            bg.addAction(a)
        self.view_menu = m
        m = mb.addMenu("&Layer")
        for a in (self.a_new_layer, self.a_new_group, self.a_dup, self.a_delete, None, self.a_up, self.a_down,
                  None, self.a_group, self.a_ungroup, self.a_lock, None, self.a_autoalign):
            m.addSeparator() if a is None else m.addAction(a)
        m = mb.addMenu("&Help")
        m.addAction(self.a_about)

    def _build_tools(self) -> None:
        tb = QToolBar("Tools", self)
        tb.setObjectName("tools")
        tb.setOrientation(Qt.Orientation.Vertical)
        tb.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        tb.setMovable(False)
        for a in self.tool_actions.values():
            tb.addAction(a)
        tb.addSeparator()
        tb.addAction(self.a_onion)
        tb.addAction(self.a_compare)
        self.addToolBar(Qt.ToolBarArea.LeftToolBarArea, tb)

    def _build_docks(self) -> None:
        self.layer_panel = LayerPanel(
            [self.a_new_layer, self.a_new_group, None, self.a_dup, self.a_delete, None, self.a_up, self.a_down, None,
             self.a_group, self.a_ungroup]
        )
        self.layer_panel.activeLayerChanged.connect(self._on_active_layer)
        self.layer_panel.errorOccurred.connect(self.show_error)
        self.props = PropertiesPanel()
        self.props.errorOccurred.connect(self.show_error)
        self.history = QListWidget()
        self.inspector = QLabel("<i>Hover the canvas to inspect pixels</i>")
        self.inspector.setTextFormat(Qt.TextFormat.RichText)
        self.inspector.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.inspector.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.inspector.setWordWrap(True)
        self.swatch = QLabel()
        self.swatch.setFixedSize(64, 28)
        self.swatch.setStyleSheet("border:1px solid #555; background: transparent")
        inspector_box = QWidget()
        ib = QVBoxLayout(inspector_box)
        ib.setContentsMargins(8, 8, 8, 8)
        ib.addWidget(self.swatch)
        ib.addWidget(self.inspector, 1)
        self._docks = {}
        for title, w, area in (
            ("Layers", self.layer_panel, Qt.DockWidgetArea.RightDockWidgetArea),
            ("Properties", self.props, Qt.DockWidgetArea.RightDockWidgetArea),
            ("Pixel Inspector", inspector_box, Qt.DockWidgetArea.RightDockWidgetArea),
            ("History", self.history, Qt.DockWidgetArea.RightDockWidgetArea),
        ):
            d = QDockWidget(title, self)
            d.setObjectName(title.lower().replace(" ", "_"))
            d.setWidget(w)
            self.addDockWidget(area, d)
            self._docks[title] = d
        self.tabifyDockWidget(self._docks["Pixel Inspector"], self._docks["History"])
        self._docks["Pixel Inspector"].raise_()
        panels = self.view_menu.addMenu("&Panels")
        for d in self._docks.values():
            panels.addAction(d.toggleViewAction())

    def _build_status(self) -> None:
        sb = self.statusBar()
        self.st_pos = QLabel("–")
        self.st_color = QLabel("")
        self.st_zoom = QLabel("")
        self.st_size = QLabel("")
        sb.addPermanentWidget(self.st_pos)
        sb.addPermanentWidget(self.st_color)
        sb.addPermanentWidget(self.st_size)
        sb.addPermanentWidget(self.st_zoom)

    # ------------------------------------------------------------------
    # settings
    def _restore_settings(self) -> None:
        geo = self.settings.value("window/geometry")
        state = self.settings.value("window/state")
        if isinstance(geo, QByteArray):
            self.restoreGeometry(geo)
        if isinstance(state, QByteArray):
            self.restoreState(state)
        self._rebuild_recent()

    def _remember(self, path: str) -> None:
        recent = [p for p in (self.settings.value("recent", []) or []) if p != path]
        recent.insert(0, path)
        self.settings.setValue("recent", recent[:12])
        self._rebuild_recent()

    def _rebuild_recent(self) -> None:
        self.recent_menu.clear()
        recent = self.settings.value("recent", []) or []
        if isinstance(recent, str):
            recent = [recent]
        for p in recent:
            self.recent_menu.addAction(p, partial(self.open_path, p))
        self.recent_menu.setEnabled(bool(recent))

    # ------------------------------------------------------------------
    # document management
    def views(self) -> list[DocumentView]:
        return [w for i in range(self.tabs.count()) if isinstance(w := self.tabs.widget(i), DocumentView)]

    def current_view(self) -> DocumentView | None:
        w = self.tabs.currentWidget()
        return w if isinstance(w, DocumentView) else None

    def current_doc(self) -> Document | None:
        v = self.current_view()
        return v.doc if v else None

    def add_document(self, doc: Document) -> DocumentView:
        view = DocumentView(doc)
        c = view.canvas
        c.cursorInfo.connect(self._on_cursor)
        c.viewChanged.connect(self._update_zoom_label)
        c.statusMessage.connect(lambda m: self.statusBar().showMessage(m, 4000))
        idx = self.empty_index()
        if idx is not None:
            self.tabs.removeTab(idx)
        i = self.tabs.addTab(view, doc.name)
        self.tabs.setCurrentIndex(i)
        self._sync_view_flags()
        doc.subscribe(lambda ev, d=doc: self._on_doc_event(d, ev))
        top = doc.layers()[-1] if doc.layers() else None
        self.layer_panel.select(top.id if top else None)
        for src in doc.sources.values():
            for w in src.warnings:
                self.statusBar().showMessage(f"{src.filename}: {w}", 8000)
                log.warning("import warning", extra={"data": {"file": src.filename, "warning": w}})
        return view

    def empty_index(self) -> int | None:
        idx = self.tabs.indexOf(self.empty)
        return idx if idx >= 0 else None

    def _on_tab_changed(self, _i: int) -> None:
        doc = self.current_doc()
        self.layer_panel.set_document(doc)
        self.props.set_document(doc)
        self._refresh_history()
        self._sync_view_flags()
        if doc is not None:
            v = self.current_view()
            self.layer_panel.select(v.canvas.active_layer_id)
            self.st_size.setText(f"{doc.width} × {doc.height} px")
        else:
            self.st_size.setText("")
        self._update_zoom_label()
        self._update_actions()

    def _on_doc_event(self, doc: Document, ev: DocumentEvent) -> None:
        if ev.kind == "history":
            for i in range(self.tabs.count()):
                w = self.tabs.widget(i)
                if isinstance(w, DocumentView) and w.doc is doc:
                    self.tabs.setTabText(i, doc.name + (" •" if doc.dirty else ""))
            if doc is self.current_doc():
                self._refresh_history()
                self._update_actions()

    def _refresh_history(self) -> None:
        self.history.clear()
        doc = self.current_doc()
        if doc is None:
            return
        self.history.addItem("Open")
        for label in doc.history.labels():
            self.history.addItem(label)
        self.history.setCurrentRow(self.history.count() - 1)
        self.history.scrollToBottom()

    def _on_active_layer(self, layer_id) -> None:
        self._active_layer = layer_id
        v = self.current_view()
        if v is not None:
            v.canvas.set_active_layer(layer_id)
        self.props.set_layer(layer_id)
        self._update_actions()

    def _update_actions(self) -> None:
        doc = self.current_doc()
        has = doc is not None
        layer = None
        if has and self._active_layer:
            try:
                layer = doc.find(self._active_layer)
            except RasterStudioError:
                layer = None
        for a in (self.a_import, self.a_overlay, self.a_save, self.a_save_as, self.a_export, self.a_close,
                  self.a_zoom_in, self.a_zoom_out, self.a_fit, self.a_actual, self.a_new_layer, self.a_new_group,
                  self.a_clear_guides):
            a.setEnabled(has)
        for a in (self.a_dup, self.a_delete, self.a_up, self.a_down, self.a_group, self.a_lock):
            a.setEnabled(layer is not None)
        self.a_ungroup.setEnabled(isinstance(layer, GroupLayer))
        self.a_autoalign.setEnabled(isinstance(layer, RasterLayer) and len(doc.raster_layers()) > 1)
        self.a_undo.setEnabled(has and doc.history.can_undo)
        self.a_redo.setEnabled(has and doc.history.can_redo)
        self.a_undo.setText(f"&Undo {doc.history.undo_label}" if has and doc.history.can_undo else "&Undo")
        self.a_redo.setText(f"&Redo {doc.history.redo_label}" if has and doc.history.can_redo else "&Redo")

    # ------------------------------------------------------------------
    # file operations
    def _begin_busy(self, msg: str) -> None:
        self._busy += 1
        self.statusBar().showMessage(msg)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)

    def _end_busy(self) -> None:
        self._busy = max(0, self._busy - 1)
        QApplication.restoreOverrideCursor()
        self.statusBar().clearMessage()

    def new_canvas(self) -> None:
        text, ok = QInputDialog.getText(self, "New Canvas", "Size (width × height in px):", text="1920x1080")
        if not ok:
            return
        try:
            w, h = (int(v) for v in text.lower().replace("×", "x").replace(" ", "").split("x"))
            doc = actions.blank_document(w, h)
        except (ValueError, RasterStudioError) as exc:
            self.show_error(f"Invalid size '{text}': {exc}")
            return
        self.add_document(doc)

    def open_dialog(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Open", self.settings.value("last_dir", ""), OPEN_FILTER)
        for p in paths:
            self.open_path(p)

    def open_path(self, path: str) -> None:
        p = Path(path)
        self.settings.setValue("last_dir", str(p.parent))
        loader = load_project if p.suffix.lower() == PROJECT_EXTENSION else actions.document_from_image
        self._begin_busy(f"Opening {p.name}…")

        def done(doc: Document) -> None:
            self._end_busy()
            self.add_document(doc)
            self._remember(str(p))

        def failed(exc: Exception) -> None:
            self._end_busy()
            self.show_error(f"Could not open {p.name}:\n{exc}")

        run_in_background(lambda: loader(p), done, failed)

    def _import_layer(self, path: str, *, overlay: bool) -> None:
        doc = self.current_doc()
        if doc is None:
            return
        p = Path(path)
        self._begin_busy(f"Importing {p.name}…")

        def decode():
            src = load_source(p)
            return src, decode_rgba(src)

        def done(result) -> None:
            self._end_busy()
            src, pixels = result
            if self.current_doc() is not doc:
                self.show_error("The document changed while importing; import cancelled.")
                return
            try:
                layer = actions.add_source_layer(
                    doc, src, pixels,
                    opacity=0.5 if overlay else 1.0,
                    role="reference" if overlay else "content",
                    name=("ref: " if overlay else "") + p.stem,
                    center=True,
                )
            except RasterStudioError as exc:
                self.show_error(str(exc))
                return
            self.layer_panel.select(layer.id)
            for w in src.warnings:
                self.statusBar().showMessage(f"{src.filename}: {w}", 8000)

        def failed(exc: Exception) -> None:
            self._end_busy()
            self.show_error(f"Could not import {p.name}:\n{exc}")

        run_in_background(decode, done, failed)

    def import_layer_dialog(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Import as Layer", self.settings.value("last_dir", ""), IMAGE_FILTER)
        for p in paths:
            self._import_layer(p, overlay=False)

    def overlay_dialog(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "Add Reference Overlay", self.settings.value("last_dir", ""), IMAGE_FILTER)
        if p:
            self._import_layer(p, overlay=True)

    def save(self) -> bool:
        doc = self.current_doc()
        if doc is None:
            return False
        if not doc.path or not doc.path.lower().endswith(PROJECT_EXTENSION):
            return self.save_as()
        return self._save_to(doc, doc.path)

    def save_as(self) -> bool:
        doc = self.current_doc()
        if doc is None:
            return False
        start = str(Path(self.settings.value("last_dir", "")) / (doc.name + PROJECT_EXTENSION))
        p, _ = QFileDialog.getSaveFileName(self, "Save Project", start, PROJECT_FILTER)
        if not p:
            return False
        return self._save_to(doc, p)

    def _save_to(self, doc: Document, path: str) -> bool:
        # Saving runs on the GUI thread: it reads live layer objects, and a
        # consistent snapshot matters more than a responsive UI for a moment.
        self._begin_busy("Saving…")
        try:
            out = save_project(doc, path)
        except Exception as exc:
            self._end_busy()
            log.exception("save failed")
            self.show_error(f"Could not save project:\n{exc}")
            return False
        self._end_busy()
        doc.name = out.stem
        self._on_doc_event(doc, DocumentEvent("history"))
        self._remember(str(out))
        self.statusBar().showMessage(f"Saved {out}", 4000)
        return True

    def export_png(self) -> None:
        doc = self.current_doc()
        if doc is None:
            return
        start = str(Path(self.settings.value("last_dir", "")) / (doc.name + ".png"))
        p, _ = QFileDialog.getSaveFileName(self, "Export Composite PNG", start, "PNG (*.png)")
        if not p:
            return
        self._begin_busy("Exporting…")
        try:
            save_png(composite(doc), p)
        except Exception as exc:
            self._end_busy()
            self.show_error(f"Export failed:\n{exc}")
            return
        self._end_busy()
        self.statusBar().showMessage(f"Exported {p}", 4000)

    def close_tab(self, index: int) -> bool:
        w = self.tabs.widget(index)
        if not isinstance(w, DocumentView):
            return True
        if w.doc.dirty:
            self.tabs.setCurrentIndex(index)
            r = QMessageBox.question(
                self, "Unsaved changes", f"Save changes to '{w.doc.name}' before closing?",
                QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
            )
            if r == QMessageBox.StandardButton.Cancel:
                return False
            if r == QMessageBox.StandardButton.Save and not self.save():
                return False
        w.dispose()
        self.tabs.removeTab(index)
        w.deleteLater()
        if not self.views():
            self.tabs.addTab(self.empty, "Start")
            self.tabs.tabBar().setTabButton(0, self.tabs.tabBar().ButtonPosition.RightSide, None)
        return True

    def closeEvent(self, e) -> None:  # noqa: N802
        for i in reversed(range(self.tabs.count())):
            if not self.close_tab(i):
                e.ignore()
                return
        self.settings.setValue("window/geometry", self.saveGeometry())
        self.settings.setValue("window/state", self.saveState())
        e.accept()

    # drag & drop: images open as new documents; hold Shift to add them as
    # reference overlays to the current document instead.
    def dragEnterEvent(self, e: QDragEnterEvent) -> None:  # noqa: N802
        if e.mimeData().hasUrls() and any(self._droppable(u.toLocalFile()) for u in e.mimeData().urls()):
            e.acceptProposedAction()

    @staticmethod
    def _droppable(path: str) -> bool:
        suffix = Path(path).suffix.lower()
        return suffix in SUPPORTED_EXTENSIONS or suffix == PROJECT_EXTENSION

    def dropEvent(self, e: QDropEvent) -> None:  # noqa: N802
        overlay = bool(e.modifiers() & Qt.KeyboardModifier.ShiftModifier) and self.current_doc() is not None
        for u in e.mimeData().urls():
            path = u.toLocalFile()
            if not self._droppable(path):
                continue
            if overlay and Path(path).suffix.lower() != PROJECT_EXTENSION:
                self._import_layer(path, overlay=True)
            else:
                self.open_path(path)
        e.acceptProposedAction()

    # ------------------------------------------------------------------
    # edit / layer commands
    def _run(self, cmd) -> bool:
        doc = self.current_doc()
        if doc is None or cmd is None:
            return False
        try:
            doc.execute(cmd)
            return True
        except RasterStudioError as exc:
            self.show_error(str(exc))
            return False

    def undo(self) -> None:
        doc = self.current_doc()
        if doc:
            doc.history.undo()

    def redo(self) -> None:
        doc = self.current_doc()
        if doc:
            doc.history.redo()

    def _insert_point(self) -> tuple[str, int | None]:
        doc = self.current_doc()
        if doc and self._active_layer:
            try:
                layer = doc.find(self._active_layer)
                if isinstance(layer, GroupLayer):
                    return layer.id, None
                parent = doc.parent_of(layer.id)
                return parent.id, doc.index_of(layer.id) + 1
            except RasterStudioError:
                pass
        return "root", None

    def new_layer(self) -> None:
        doc = self.current_doc()
        if doc is None:
            return
        parent, idx = self._insert_point()
        n = len(doc.layers()) + 1
        try:
            layer = actions.add_empty_layer(doc, f"Layer {n}", parent_id=parent, index=idx)
        except RasterStudioError as exc:
            self.show_error(str(exc))
            return
        self.layer_panel.select(layer.id)

    def new_group(self) -> None:
        doc = self.current_doc()
        if doc is None:
            return
        name, ok = QInputDialog.getText(self, "New Group", "Name (e.g. head, hair, eyes):", text="Group")
        if not ok or not name.strip():
            return
        parent, idx = self._insert_point()
        g = actions.add_group(doc, name.strip(), parent_id=parent, index=idx)
        self.layer_panel.select(g.id)

    def duplicate_layer(self) -> None:
        if self._active_layer:
            cmd = DuplicateLayer(self._active_layer)
            if self._run(cmd):
                self.layer_panel.select(cmd.copy.id)

    def delete_layer(self) -> None:
        ids = self.layer_panel.selected_ids() or ([self._active_layer] if self._active_layer else [])
        doc = self.current_doc()
        if not ids or doc is None:
            return
        # Skip ids nested inside other selected groups.
        ids = [i for i in ids if not any(o != i and doc.is_descendant(i, o) for o in ids)]
        from ..core.commands import Macro

        self._run(Macro("Delete Layers" if len(ids) > 1 else "Delete Layer", [RemoveLayer(i) for i in ids]))

    def move_layer(self, delta: int) -> None:
        doc = self.current_doc()
        if doc and self._active_layer:
            lid = self._active_layer
            self._run(move_layer_by(doc, lid, delta))
            self.layer_panel.select(lid)

    def group_selected(self) -> None:
        ids = self.layer_panel.selected_ids()
        if not ids:
            return
        cmd = GroupLayers(ids, name="Group")
        if self._run(cmd):
            self.layer_panel.select(cmd.group.id)

    def ungroup(self) -> None:
        if self._active_layer:
            self._run(UngroupLayer(self._active_layer))

    def toggle_lock(self) -> None:
        doc = self.current_doc()
        if doc and self._active_layer:
            layer = doc.find(self._active_layer)
            self._run(SetLayerProperty(layer.id, "locked", not layer.locked, label="Toggle Lock"))

    def auto_align(self) -> None:
        doc = self.current_doc()
        if doc is None or not self._active_layer:
            return
        moving = doc.find(self._active_layer)
        if not isinstance(moving, RasterLayer):
            return
        others = [layer for layer in doc.raster_layers() if layer.id != moving.id]
        names = [f"{layer.name}  ({layer.width}×{layer.height})" for layer in others]
        choice, ok = QInputDialog.getItem(self, "Auto-Align", f"Align '{moving.name}' onto:", names, 0, False)
        if not ok:
            return
        ref = others[names.index(choice)]
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            result = estimate_alignment(ref, moving)
        except AlignmentError as exc:
            QApplication.restoreOverrideCursor()
            self.show_error(str(exc))
            return
        QApplication.restoreOverrideCursor()
        if self._run(SetLayerProperty(moving.id, "transform", result.transform, label="Auto-Align")):
            t = result.transform
            self.statusBar().showMessage(
                f"Aligned with {result.inliers}/{result.matches} matches, RMS {result.rms_error_px:.2f} px "
                f"(scale {t.scale_x * 100:.2f}%, rotation {t.rotation:.2f}°). Undo with Ctrl+Z.",
                10000,
            )

    # ------------------------------------------------------------------
    # view
    def _canvas_call(self, name: str) -> None:
        v = self.current_view()
        if v:
            getattr(v.canvas, name)()

    def set_tool(self, tool: Tool) -> None:
        if tool != Tool.SAMPLE:
            self.inspector.setProperty("pinned", False)
        for v in self.views():
            v.canvas.set_tool(tool)

    def set_background(self, bg: Background) -> None:
        if bg == Background.CUSTOM:
            v = self.current_view()
            start = v.canvas.custom_bg if v else QColor(128, 128, 128)
            c = QColorDialog.getColor(start, self, "Canvas Background")
            if not c.isValid():
                return
            for view in self.views():
                view.canvas.custom_bg = c
        for view in self.views():
            view.canvas.background = bg
            view.canvas.update()

    def set_grid_size(self) -> None:
        v = self.current_view()
        cur = v.canvas.grid_size if v else 16
        n, ok = QInputDialog.getInt(self, "Grid Spacing", "Grid spacing (px):", cur, 1, 10000)
        if ok:
            for view in self.views():
                view.canvas.grid_size = n
                view.canvas.update()
            self.a_grid.setChecked(True)
            self._sync_view_flags()

    def clear_guides(self) -> None:
        from ..core.commands import SetGuides

        doc = self.current_doc()
        if doc and doc.guides:
            self._run(SetGuides([]))

    def _sync_view_flags(self) -> None:
        bg = next((b for b, a in self.bg_actions.items() if a.isChecked()), Background.CHECKER)
        tool = next((t for t, a in self.tool_actions.items() if a.isChecked()), Tool.MOVE)
        for v in self.views():
            c = v.canvas
            c.show_grid = self.a_grid.isChecked()
            c.show_pixel_grid = self.a_pixel_grid.isChecked()
            c.show_guides = self.a_guides.isChecked()
            c.onion_skin = self.a_onion.isChecked()
            c.compare_difference = self.a_compare.isChecked()
            c.background = bg
            c.set_tool(tool)
            v.set_rulers_visible(self.a_rulers.isChecked())
            c.update()

    def _update_zoom_label(self) -> None:
        v = self.current_view()
        self.st_zoom.setText(f"{v.canvas.zoom * 100:.1f}%" if v else "")

    def _on_cursor(self, info) -> None:
        if info is None:
            self.st_pos.setText("–")
            return
        self.st_pos.setText(f"x {info['x']}  y {info['y']}")
        if not info.get("inside"):
            self.st_color.setText("")
            if not self.inspector.property("pinned"):
                self.inspector.setText("<i>Outside canvas</i>")
            return
        r, g, b, a = info["rgba"]
        self.st_color.setText(f"#{r:02X}{g:02X}{b:02X}{a:02X}  rgba({r},{g},{b},{a})")
        if info.get("sticky"):
            self.inspector.setProperty("pinned", True)
        elif self.inspector.property("pinned"):
            return
        self.inspector.setText(self._inspector_html(info))
        # The swatch shows the color opaque; alpha is listed separately.
        self.swatch.setStyleSheet(f"border:1px solid #555; background: rgb({r},{g},{b})")

    @staticmethod
    def _inspector_html(info) -> str:
        r, g, b, a = info["rgba"]
        h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        rows = [
            ("Canvas pixel", f"{info['x']}, {info['y']}"),
            ("HEX", f"#{r:02X}{g:02X}{b:02X}"),
            ("HEXA", f"#{r:02X}{g:02X}{b:02X}{a:02X}"),
            ("RGBA", f"{r}, {g}, {b}, {a}"),
            ("Alpha", f"{a / 255:.3f}"),
            ("HSV", f"{h * 360:.1f}°, {s * 100:.1f}%, {v * 100:.1f}%"),
        ]
        layer = info.get("layer")
        if layer:
            lr, lg, lb, la = layer["rgba"]
            rows.append(("Active layer px", f"{layer['x']}, {layer['y']}"))
            rows.append(("Layer RGBA", f"{lr}, {lg}, {lb}, {la}"))
        body = "".join(f"<tr><td style='color:#8a8d94;padding-right:10px'>{k}</td><td><tt>{v}</tt></td></tr>" for k, v in rows)
        pin = "<br><i style='color:#8a8d94'>Pinned (Sample tool). Move with Move/Hand tool to unpin.</i>" if info.get("sticky") else ""
        return f"<b>Composite</b> <span style='color:#8a8d94'>(swatch shows color without alpha)</span><table>{body}</table>{pin}"

    def show_error(self, msg: str) -> None:
        log.warning("user-facing error", extra={"data": {"error": msg}})
        QMessageBox.warning(self, APP_NAME, msg)

    def about(self) -> None:
        QMessageBox.about(
            self, f"About {APP_NAME}",
            f"<b>{APP_NAME}</b> {__version__}<br>Open-source visual reconstruction workspace.<br>"
            "Licensed under the Apache License 2.0.",
        )
