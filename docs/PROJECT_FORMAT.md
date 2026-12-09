# `.raster` project format — schema version 1

A `.raster` file is a ZIP archive. Readers must reject files whose `schema_version` is newer than they support.

```
project.json                     # manifest (UTF-8 JSON)
sources/<source_id>.<ext>        # original files, byte-for-byte (stored, not recompressed)
layers/<layer_id>.png            # raster layer pixels, 8-bit RGBA PNG
masks/<layer_id>.png             # layer masks, 8-bit grayscale PNG
```

## `project.json`

```json
{
  "format": "raster-studio-project",
  "schema_version": 1,
  "app_version": "0.1.0",
  "document": {
    "name": "two_characters",
    "width": 640,
    "height": 400,
    "guides": [{"orientation": "h", "position": 180.0}],
    "metadata": {}
  },
  "sources": [
    {
      "id": "src_1a2b3c4d5e6f7a8b",
      "file": "sources/src_1a2b3c4d5e6f7a8b.png",
      "filename": "two_characters.png",
      "path": "C:\\Users\\me\\refs\\two_characters.png",
      "format": "PNG", "mode": "RGBA", "width": 640, "height": 400,
      "sha256": "…", "byte_size": 12345,
      "has_icc_profile": false, "exif_orientation": null, "frame_count": 1,
      "warnings": []
    }
  ],
  "layers": [
    {
      "id": "lyr_…", "name": "two_characters", "kind": "raster",
      "visible": true, "opacity": 1.0, "locked": true,
      "width": 640, "height": 400,
      "blend_mode": "normal",
      "transform": {"x": 0, "y": 0, "scale_x": 1, "scale_y": 1, "rotation": 0},
      "mask_enabled": true, "mask": null,
      "source_id": "src_1a2b3c4d5e6f7a8b", "source_rect": [0, 0, 640, 400],
      "role": "reference",
      "pixels": {"source": "src_1a2b3c4d5e6f7a8b"}
    },
    {
      "id": "lyr_…", "name": "Head", "kind": "group",
      "visible": true, "opacity": 1.0, "locked": false, "expanded": true,
      "children": []
    }
  ]
}
```

### Rules

- `layers` and every `children` list are ordered **bottom to top**.
- `pixels` is either `{"source": <source id>}` — the layer's pixels are exactly that source decoded (8-bit RGBA, first frame) — or `{"file": "layers/<id>.png"}`.
- `sha256` of each source is verified on load; a mismatch is an error.
- Archive member names must start with their expected folder and may not contain `..` or be absolute; anything else is rejected.
- `blend_mode`: `normal | multiply | screen | overlay | darken | lighten | difference`.
- `role`: `content | reference`.
- Opacity is `0..1`. Transform fields are finite; scales are non-zero.
- `path` of a source is informational only (where it was imported from). The embedded bytes are authoritative.

### Writing

Writers produce a temporary `<name>.raster.saving` and atomically replace the target, so a crash or full disk never damages an existing project.

### Versioning

Additive, optional fields may be added without a version bump; readers ignore unknown keys. Any change that alters meaning or removes fields bumps `schema_version`, and the loader gains a migration from the previous version. A JSON Schema file will be published with Phase 3 (manifest work).
