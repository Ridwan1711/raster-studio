"""Build examples/two_characters.raster from the example images (headless).

Run: python examples/make_example_project.py
"""

from pathlib import Path

from raster_studio.core import actions
from raster_studio.core.commands import GroupLayers
from raster_studio.core.document import Guide
from raster_studio.core.project import save_project

here = Path(__file__).parent
doc = actions.document_from_image(here / "two_characters.png")
ring = actions.add_image_layer(doc, here / "ring_sprite.png", opacity=0.5, role="reference", name="ref: ring", center=True)
left = actions.add_empty_layer(doc, "left character")
right = actions.add_empty_layer(doc, "right character")
doc.execute(GroupLayers([left.id, right.id], name="characters"))
doc.guides = [Guide("v", 320), Guide("h", 200)]
out = save_project(doc, here / "two_characters.raster")
print(f"wrote {out}")
