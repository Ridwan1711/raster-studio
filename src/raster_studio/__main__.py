"""``python -m raster_studio`` launches the GUI; ``python -m raster_studio.cli`` is the CLI."""

from .ui.app import main

raise SystemExit(main())
