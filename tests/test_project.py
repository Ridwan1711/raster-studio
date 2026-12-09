import json
import zipfile

import numpy as np
import pytest

from raster_studio.core import actions
from raster_studio.core.commands import GroupLayers, ReplacePixels, SetLayerProperty, SetMask
from raster_studio.core.compositor import composite
from raster_studio.core.document import Guide
from raster_studio.core.errors import ProjectFormatError
from raster_studio.core.layers import BlendMode, RasterLayer, Transform
from raster_studio.core.project import load_project, save_project

from conftest import make_alpha_pattern


def build(png_path, alpha_png_path):
    doc = actions.document_from_image(png_path)
    overlay = actions.add_image_layer(doc, alpha_png_path, opacity=0.4, role="reference")
    doc.execute(SetLayerProperty(overlay.id, "transform", Transform(3.5, -2, 1.5, 0.75, 12)))
    doc.execute(SetLayerProperty(overlay.id, "blend_mode", BlendMode.DIFFERENCE))
    edited = actions.add_empty_layer(doc, "paint")
    px = np.array(edited.pixels)
    px[5:10, 5:10] = (1, 2, 3, 200)
    doc.execute(ReplacePixels(edited.id, px))
    mask = np.full((doc.height, doc.width), 200, np.uint8)
    doc.execute(SetMask(edited.id, mask))
    doc.execute(GroupLayers([overlay.id, edited.id], name="Head"))
    doc.guides = [Guide("h", 10.5), Guide("v", 20)]
    doc.metadata["note"] = "hello"
    return doc


def tree(doc):
    out = []
    for layer, parent in doc.walk():
        row = (layer.id, layer.name, layer.kind, parent.id, layer.visible, layer.opacity, layer.locked)
        if isinstance(layer, RasterLayer):
            row += (layer.blend_mode, layer.transform, layer.source_id, layer.role, layer.mask is not None)
        out.append(row)
    return out


def test_roundtrip_preserves_structure_and_pixels(tmp_path, png_path, alpha_png_path):
    doc = build(png_path, alpha_png_path)
    p = save_project(doc, tmp_path / "proj.raster")
    assert not doc.dirty
    back = load_project(p)
    assert (back.width, back.height, back.name) == (doc.width, doc.height, doc.name)
    assert tree(back) == tree(doc)
    assert back.guides == doc.guides and back.metadata == {"note": "hello"}
    for a, b in zip(doc.raster_layers(), back.raster_layers()):
        assert np.array_equal(a.pixels, b.pixels)
        if a.mask is not None:
            assert np.array_equal(a.mask, b.mask)
    assert np.array_equal(composite(doc), composite(back))


def test_original_bytes_recoverable_and_not_duplicated(tmp_path, png_path, alpha_png_path):
    doc = build(png_path, alpha_png_path)
    p = save_project(doc, tmp_path / "proj.raster")
    with zipfile.ZipFile(p) as zf:
        names = zf.namelist()
        manifest = json.loads(zf.read("project.json"))
        src_files = [n for n in names if n.startswith("sources/")]
        assert len(src_files) == 2
        assert png_path.read_bytes() in [zf.read(n) for n in src_files]
        # unedited layers reference their source instead of a duplicate PNG
        layer_pngs = [n for n in names if n.startswith("layers/")]
        assert len(layer_pngs) == 1
    assert manifest["schema_version"] == 1
    back = load_project(p)
    assert png_path.read_bytes() in [s.data for s in back.sources.values()]


def test_sources_survive_layer_deletion(tmp_path, png_path, alpha_png_path):
    doc = build(png_path, alpha_png_path)
    n = len(doc.sources)
    from raster_studio.core.commands import RemoveLayer
    group = doc.find_by_name("Head")[0]
    doc.execute(RemoveLayer(group.id))
    back = load_project(save_project(doc, tmp_path / "p.raster"))
    assert len(back.sources) == n


def test_suffix_added(tmp_path, png_path):
    doc = actions.document_from_image(png_path)
    assert save_project(doc, tmp_path / "noext").suffix == ".raster"


def _rewrite(p, fn):
    with zipfile.ZipFile(p) as zf:
        items = {n: zf.read(n) for n in zf.namelist()}
    manifest = json.loads(items["project.json"])
    fn(manifest, items)
    items["project.json"] = json.dumps(manifest).encode()
    with zipfile.ZipFile(p, "w") as zf:
        for n, d in items.items():
            zf.writestr(n, d)


def test_rejects_future_version(tmp_path, png_path):
    p = save_project(actions.document_from_image(png_path), tmp_path / "p.raster")
    _rewrite(p, lambda m, i: m.update(schema_version=99))
    with pytest.raises(ProjectFormatError, match="version"):
        load_project(p)


def test_rejects_path_traversal(tmp_path, png_path, alpha_png_path):
    p = save_project(build(png_path, alpha_png_path), tmp_path / "p.raster")

    def evil(m, items):
        m["sources"][0]["file"] = "../../etc/passwd"
    _rewrite(p, evil)
    with pytest.raises(ProjectFormatError, match="suspicious"):
        load_project(p)


def test_detects_corrupted_source(tmp_path, png_path):
    p = save_project(actions.document_from_image(png_path), tmp_path / "p.raster")

    def corrupt(m, items):
        name = m["sources"][0]["file"]
        from PIL import Image
        import io
        buf = io.BytesIO()
        Image.new("RGB", (64, 48)).save(buf, format="PNG")
        items[name] = buf.getvalue()
    _rewrite(p, corrupt)
    with pytest.raises(ProjectFormatError, match="checksum"):
        load_project(p)


def test_not_a_zip(tmp_path):
    p = tmp_path / "x.raster"
    p.write_text("hello")
    with pytest.raises(ProjectFormatError):
        load_project(p)


def test_failed_save_keeps_existing_file(tmp_path, png_path, monkeypatch):
    doc = actions.document_from_image(png_path)
    p = save_project(doc, tmp_path / "p.raster")
    before = p.read_bytes()
    import raster_studio.core.project as proj
    monkeypatch.setattr(proj, "encode_png", lambda a: (_ for _ in ()).throw(RuntimeError("disk full")))
    actions.add_empty_layer(doc, "x")
    with pytest.raises(RuntimeError):
        save_project(doc, p)
    assert p.read_bytes() == before
    assert not (tmp_path / "p.raster.saving").exists()
