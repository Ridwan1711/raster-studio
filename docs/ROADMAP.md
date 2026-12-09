# Roadmap

Each phase must ship working, tested software. Status is kept honest: a feature is listed as done only when it works, validates input, handles errors, is tested and documented.

## Phase 0 — Audit ✅
Repository was empty; architecture proposed in [ARCHITECTURE.md](ARCHITECTURE.md).

## Phase 1 — Foundation ✅ (v0.1.0)
App skeleton, main window, canvas (zoom/pan/fit/pixel zoom/checkerboard), rulers, guides, grid, multiple documents, drag & drop, undo/redo, layer system (raster, groups, opacity, visibility, lock, order, duplicate, masks in the model), non-destructive transforms, blend modes, reference overlay, onion skin, difference compare, auto-align, pixel inspector (basic), `.raster` v1, PNG export.

Known gaps carried forward: on-canvas scale/rotate handles; mask editing UI; area-averaged downscaling in the compositor; cancellation for long tasks.

## Phase 2 — Reconstruction tools
- Selections: rectangle, ellipse, polygon, freeform, color-based (tolerance, contiguous/global), add/subtract/intersect; selection → mask.
- Raster brush and eraser on layers and masks (tiled undo snapshots).
- Vector paths: pen tool, Bézier anchors/handles, stroke & fill (solid + linear/radial gradients), path editing. No automatic simplification.
- Pixel inspector: palette extraction (exact + clustered), color frequency, gradient probe, alpha statistics, color comparison.
- Segmentation assists (OpenCV): connected components, contours, Canny edges, GrabCut background removal, bounding boxes — all producing editable selections/masks.
- Asset extraction: crop selection to new layer/file at original resolution, padding, halo-free transparent PNG.

## Phase 3 — AI-ready export
- Versioned JSON manifest with JSON Schema validation (assets, bounds, layer hierarchy, palettes, source links).
- SVG export of vector paths; batch export; sprite sheets + metadata; cancellable background export.

## Phase 4 — AI interoperability
- `raster-studio` CLI (`inspect`, `palette`, `extract`, `export-manifest`, …) with JSON output.
- MCP server exposing validated, non-destructive tools (`inspect_image`, `sample_pixel`, `detect_contours`, `extract_asset`, `export_manifest`, …).
- Optional localhost HTTP API (explicit opt-in for non-local binding).
- Integration examples and agent documentation.

## Phase 5 — Hardening
Visual regression suite, profiling, security review (archive parsing, API exposure), documentation review, Windows/Linux/macOS packaging.
