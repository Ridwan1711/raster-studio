# Raster Studio

**Open-source visual reconstruction workspace and AI-ready image-to-code toolkit.**

Raster Studio helps humans and AI agents take a reference image apart precisely: inspect pixels, overlay and align references like tracing paper, organise components into layers, and (in upcoming phases) trace, segment, extract assets and export structured, machine-readable data that downstream tools can turn into HTML/CSS, SVG, Canvas, React, game-engine scenes and more.

Core principle: **maximum visual fidelity with minimal information loss.** Originals are never modified; every edit is non-destructive and undoable.

> Status: **Phase 1 (foundation) — early alpha.** See [Status](#status) for exactly what works today. Nothing below "Planned" exists yet.

## Status

| Area | State | Notes |
|---|---|---|
| Image import (PNG, JPG/JPEG, WEBP, BMP, TIFF) | ✅ Works | Original bytes kept verbatim (SHA-256). 16-bit, CMYK, multi-frame, ICC and EXIF orientation are reported, never silently dropped. |
| Canvas: zoom, pan, fit, 100 %, pixel zoom to 25 600 % | ✅ Works | Nearest-neighbour above 100 %, mipmaps when zoomed out. 48 MP image repaints in ~5 ms in tests. |
| Checkerboard / dark / light / custom background | ✅ Works | |
| Rulers, guides (drag from rulers), grid, pixel grid | ✅ Works | Guides are saved in the project. |
| Multiple documents (tabs), drag & drop | ✅ Works | Drop = open; **Shift+drop** = add as reference overlay. |
| Undo / redo with history panel | ✅ Works | Slider drags and mouse moves merge into one step. |
| Layers: raster, groups, visibility, opacity, names, lock, order, duplicate, group/ungroup, drag-reorder | ✅ Works | Groups are pass-through (see [Architecture](docs/ARCHITECTURE.md)). |
| Non-destructive transforms (move, scale, rotate) | ✅ Works | Numeric in Properties; drag/arrow-nudge on canvas. No on-canvas scale/rotate handles yet. |
| Blend modes (normal, multiply, screen, overlay, darken, lighten, difference) | ✅ Works | GUI and headless compositor verified to agree. |
| Reference overlay, onion skin, difference compare | ✅ Works | Onion skin & compare are view-only. |
| Auto-align a layer onto another (feature matching) | ✅ Works | Similarity transform via ORB + RANSAC; reports inliers/RMS; refuses instead of guessing on flat art. |
| Layer masks | ⚠️ Partial | Stored, composited, saved, toggleable. **No mask painting tools yet** (Phase 2). |
| Pixel inspector (RGBA, HEX, HSV, alpha, layer-local pixel) | ✅ Works (basic) | Palette/frequency/gradient analysis is Phase 2. |
| Native `.raster` project format v1 | ✅ Works | Atomic save, checksum-verified sources. [Spec](docs/PROJECT_FORMAT.md). |
| Export composite PNG | ✅ Works | |
| Selection, brush/eraser, pen & Bézier paths, SVG | ⏳ Planned — Phase 2/3 | |
| Segmentation, contours, asset extraction, sprite sheets | ⏳ Planned — Phase 2 | |
| JSON manifests, batch export | ⏳ Planned — Phase 3 | |
| MCP server, CLI, local HTTP API | ⏳ Planned — Phase 4 | |

## Install

Requires Python 3.11+. Windows is the primary target; Linux and macOS are supported by the same code.

```bash
git clone https://github.com/Ridwan1711/raster-studio
cd raster-studio
python -m venv .venv
# Windows: .venv\Scripts\activate    Linux/macOS: source .venv/bin/activate
pip install -e ".[gui]"
raster-studio-gui                    # or: python -m raster_studio
```

Open files directly: `raster-studio-gui path/to/image.png project.raster`.

## Quick tour

1. **File → Open** (or drop) a reference image. It becomes a *locked reference layer*; the original stays untouched.
2. **File → Add Reference Overlay** (or Shift+drop) to put another image on top at 50 % opacity.
3. Move it with the **Move** tool (V), arrow keys (Shift = 10 px), or exact numbers in **Properties**. Try **Layer → Auto-Align to Layer…**.
4. Toggle **Onion Skin** (O) or **Compare (Difference)** (D) to check alignment: identical pixels turn black in Difference.
5. Hover to read exact pixel values in the **Pixel Inspector**; the **Sample** tool (I) pins a reading.
6. Group layers into components (head, hair, eyes…) with **Ctrl+G**, rename by double-clicking.
7. **Ctrl+S** saves a `.raster` project; **Ctrl+E** exports the composite PNG.

| Shortcut | Action |
|---|---|
| Space-drag / middle-drag / H | Pan |
| Wheel | Zoom at cursor (Shift+wheel pans horizontally) |
| Ctrl+0 / Ctrl+1 | Fit / 100 % |
| Ctrl+Z / Ctrl+Shift+Z or Ctrl+Y | Undo / redo |
| Ctrl+J, Ctrl+G, Ctrl+Shift+U | Duplicate, group, ungroup |
| Ctrl+] / Ctrl+[ | Raise / lower layer |
| Ctrl+R, Ctrl+;, Ctrl+' | Rulers, guides, grid |

## Development

```bash
pip install -e ".[dev]"
pytest                       # all tests (GUI tests run offscreen)
pytest -m "not slow"         # skip the 48-megapixel tests
```

On headless Linux set `QT_QPA_PLATFORM=offscreen` (the test suite does this automatically) and install the system Qt dependencies (`libegl1 libgl1 libxkbcommon0 libfontconfig1 libdbus-1-3`).

Read [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) before contributing, and see [CONTRIBUTING.md](CONTRIBUTING.md).

## Documentation

- [Architecture & Phase 0 audit](docs/ARCHITECTURE.md)
- [`.raster` project format](docs/PROJECT_FORMAT.md)
- [Roadmap](docs/ROADMAP.md)
- [Changelog](CHANGELOG.md) · [Security](SECURITY.md) · [Third-party licenses](THIRD_PARTY_LICENSES.md)

## License

Apache License 2.0 — see [LICENSE](LICENSE). Example images in `examples/` were generated for this project and are under the same license.
