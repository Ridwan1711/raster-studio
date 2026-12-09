# Changelog

All notable changes are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.1.0] - 2026-12-09
### Added
- Phase 1 foundation: PySide6 desktop app with dark theme, tabbed documents, drag & drop, rulers, guides, grid and pixel grid.
- Canvas zoom (1 %–25 600 %), pan, fit, 100 %, nearest-neighbour pixel zoom, checkerboard/solid backgrounds.
- Layer system: raster layers, pass-through groups, visibility, opacity, lock, rename, reorder (buttons and drag), duplicate, group/ungroup, layer masks (model + compositing).
- Non-destructive transforms (move/scale/rotate), seven blend modes, reference overlays, onion skin and difference compare (view-only).
- Feature-based auto-alignment of one layer onto another.
- Pixel inspector (RGBA/HEX/HSV, alpha, layer-local pixel) and Sample tool.
- Undo/redo with merged gestures and history panel.
- Image import for PNG, JPEG, WEBP, BMP, TIFF with byte-exact original preservation and fidelity warnings.
- Headless compositor (strip-based, multithreaded, premultiplied resampling).
- `.raster` project format v1 with atomic saves and checksum-verified sources.
- Composite PNG export.
- Test suite: 78 tests including GUI and 48-megapixel image tests.
