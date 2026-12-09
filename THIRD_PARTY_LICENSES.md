# Third-party dependencies

Raster Studio is Apache-2.0. It depends on the following packages, installed from PyPI (none are vendored or bundled in this repository):

| Package | Used for | License |
|---|---|---|
| [NumPy](https://numpy.org) | Pixel arrays and maths | BSD-3-Clause |
| [Pillow](https://python-pillow.org) | Image decoding/encoding | MIT-CMU (HPND) |
| [OpenCV](https://opencv.org) (`opencv-python-headless`) | Resampling, feature matching | Apache-2.0 |
| [PySide6 / Qt for Python](https://www.qt.io/qt-for-python) (optional `gui` extra) | Desktop UI | LGPL-3.0 (used unmodified as a dynamically linked library) |
| [pytest](https://pytest.org), [pytest-qt](https://github.com/pytest-dev/pytest-qt) (dev) | Tests | MIT |

Planned optional extras: [`mcp`](https://github.com/modelcontextprotocol/python-sdk) (MIT) for the MCP server.

If you distribute frozen binaries (e.g. PyInstaller), you must comply with the LGPL for Qt/PySide6 (allow relinking, ship the license text and a link to the source) and include the notices of all packages above.

No proprietary assets are included. Images in `examples/` were generated programmatically for this project.
