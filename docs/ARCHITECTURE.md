# Architecture

## Phase 0 audit (2026-12-09)

- **Repository state:** `Ridwan1711/raster-studio` was empty (no commits). There was no existing code, dependency set or design to preserve, so the project starts greenfield.
- **Environment checked:** Python 3.13, PySide6 6.12, Pillow 13, NumPy 2.5, OpenCV 5.1 (headless wheel). All pure-pip, all OSI-licensed (see `THIRD_PARTY_LICENSES.md`).
- **Main risks identified, and how they are addressed:**

| Risk | Mitigation |
|---|---|
| Display and export disagree (Qt painting vs. NumPy maths) | One set of rules (`core/layers.py`), and a test that renders through the real canvas and compares against the headless compositor. |
| Silent loss of fidelity on import (16-bit, CMYK, ICC, EXIF rotation, animation) | Originals are stored byte-for-byte; every conversion that can lose information adds a warning to `SourceImage.warnings`. EXIF orientation is reported, not applied. |
| Halos when transforming transparent images | Resampling happens on premultiplied alpha; tested. |
| Large images freeze the UI or exhaust memory | Decoding runs on a worker thread; the canvas paints from cached mipmaps; the compositor works in strips on a thread pool and only touches pixels with content. A 48 MP test is part of the suite. |
| UI-coupled logic that the CLI/MCP cannot reuse | `raster_studio.core` never imports Qt. All edits are command objects usable headlessly. |
| Premature abstraction | No plugin system, no event bus, no DI framework. Plain dataclasses, a command stack and a listener list. |

## Package layout

```
src/raster_studio/
  core/                 # Qt-free domain + engines (usable by GUI, CLI, MCP, tests)
    image_io.py         # import/export, SourceImage (immutable originals)
    layers.py           # Layer, RasterLayer, GroupLayer, Transform, BlendMode
    document.py         # Document: canvas, layer tree, sources, guides, events
    commands.py         # Undoable commands + UndoStack
    actions.py          # High-level validated operations (one undo step each)
    compositor.py       # Deterministic NumPy/OpenCV compositor
    align.py            # Feature-based auto-alignment
    project.py          # .raster format (save/load)
    errors.py           # Exception hierarchy
  ui/                   # PySide6 desktop app
    app.py, main_window.py, canvas.py, document_view.py (rulers),
    layer_panel.py, properties_panel.py, qimage.py, theme.py, workers.py
  logging_setup.py      # JSON-lines log file + console
```

Planned additions follow the same split: `core/selection.py`, `core/paths.py` (vector), `core/segment.py`, `core/inspect.py`, `core/export/` in Phases 2–3; `cli.py`, `mcp_server.py`, `api/` in Phase 4.

## Domain model

- **SourceImage** — the imported file: raw bytes, SHA-256, format, mode, size, warnings. Immutable, content-addressed (`src_<sha prefix>`). Sources are never removed by undo or layer deletion, so the original is always recoverable from a document or project.
- **RasterLayer** — straight-alpha RGBA `uint8` pixels (treated as immutable; edits replace the array), optional `uint8` mask, `Transform`, blend mode, opacity, visibility, lock, `role` (`content` or `reference`), and a link back to its source (`source_id`, `source_rect`).
- **GroupLayer** — children ordered bottom→top. **Pass-through semantics:** opacity multiplies into children, visibility hides children, no group blend mode, no isolation. Chosen because it is simple, predictable, and identical in Qt and NumPy. Isolated groups with their own blend mode can be added later as an explicit option.
- **Transform** — `x, y, scale_x, scale_y, rotation` applied as: scale and rotate about the layer's centre, then place the layer's (unrotated) top-left at `(x, y)`. Coordinates are continuous with pixel `(i, j)` covering `[i, i+1)`.
- **Locking** — a locked layer (or a layer inside a locked group) rejects pixel, mask, transform, opacity, blend and delete operations. Name, visibility and the lock itself stay editable. Images opened as documents start as a locked reference layer.

## Edits, undo and notifications

Every mutation is a `Command` with `do`/`undo`, pushed onto the document's `UndoStack`. Commands validate before changing state, so a failed command changes nothing and is not recorded. Interactive gestures (slider drags, layer drags, arrow nudges) push *mergeable* commands that collapse into one history step until `close_merge()`.

The document notifies listeners with `DocumentEvent(kind, layer_id, prop)`: `structure`, `layer`, `canvas`, `history`. The GUI panels subscribe; there is no global event bus.

## Rendering

- **GUI** (`ui/canvas.py`): a custom `QWidget`, not `QGraphicsView`, for full control of pixel-exact drawing. Each frame draws the background, then renders visible layers with `QPainter` composition modes into a transparent offscreen buffer (so blend modes act on layers, not on the checkerboard), then overlays (grid, pixel grid at ≥ 800 %, guides, active-layer outline). Above 100 % zoom sampling is nearest-neighbour; below 50 % effective scale a cached mipmap level is used.
- **Headless** (`core/compositor.py`): W3C separable blend formulas in float32 premultiplied alpha. Integer-translated layers are copied exactly; other transforms use bilinear resampling of premultiplied 16-bit data. Known limitation: heavy downscaling can alias (area resampling planned).
- **Agreement:** `tests/test_gui.py::test_gui_render_matches_compositor` requires alpha within 2 and color within 4 levels (8-bit premultiplied rounding inside Qt) where alpha > 16.

View-only modes (onion skin, difference compare, grid, guides visibility) never modify the document or exports.

## Threading

Only pure work runs off the GUI thread (`ui/workers.py`): decoding files, building a new document. Document mutation always happens on the GUI thread. The compositor uses a thread pool internally on immutable data. Cancellation for long tasks arrives with the export pipeline in Phase 3.

## Fidelity rules (enforced by tests)

1. Import never alters the stored original (`test_original_bytes_preserved`).
2. Lossless formats round-trip exactly; every alpha value survives (`test_alpha_values_preserved`).
3. Identity and integer moves reproduce pixels exactly (`test_identity_is_exact`, `test_integer_translation_exact`).
4. Scaling transparent art does not darken edges (`test_no_dark_halo_when_scaling`).
5. Projects round-trip structure and pixels, and embed originals byte-for-byte (`test_project.py`).

## Decisions and alternatives considered

| Decision | Alternatives | Why |
|---|---|---|
| Custom canvas widget | `QGraphicsView` | Blend modes need an isolated offscreen layer stack; pixel grid and exact pixel mapping are simpler without the scene graph. |
| Own `UndoStack` | `QUndoStack` | Must work headlessly for CLI/MCP and tests. |
| Immutable pixel arrays | In-place edits + diff-based undo | Simple, safe sharing between undo states and duplicates. Memory cost of full-layer snapshots is acceptable until painting tools arrive; tiled storage will be evaluated in Phase 2. |
| ZIP-based `.raster` | SQLite, folder bundle | Single file, inspectable with any unzip tool, easy atomic replace. |
| Apache-2.0 | MIT, GPL | Permissive with an explicit patent grant; compatible with all current dependencies. |
