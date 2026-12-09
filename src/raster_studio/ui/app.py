"""GUI entry point: ``raster-studio-gui [files...]``."""

from __future__ import annotations

import logging
import sys

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from .. import APP_NAME, __version__
from ..logging_setup import configure_logging
from .main_window import MainWindow
from .theme import apply_dark_theme

log = logging.getLogger("raster_studio.ui")


def _excepthook(exc_type, exc, tb) -> None:
    log.critical("unhandled exception", exc_info=(exc_type, exc, tb))
    sys.__excepthook__(exc_type, exc, tb)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    configure_logging()
    sys.excepthook = _excepthook
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(__version__)
    app.setOrganizationName("RasterStudio")
    apply_dark_theme(app)
    win = MainWindow()
    win.show()
    for path in argv[1:]:
        win.open_path(path)
    log.info("started", extra={"data": {"version": __version__}})
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
