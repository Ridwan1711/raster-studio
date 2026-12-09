"""Structured (JSON lines) logging to a per-user log file plus readable stderr."""

from __future__ import annotations

import json
import logging
import os
import sys
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        data = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)) + f".{int(record.msecs):03d}Z",
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        extra = getattr(record, "data", None)
        if isinstance(extra, dict):
            data.update(extra)
        if record.exc_info:
            data["exc"] = self.formatException(record.exc_info)
        return json.dumps(data, default=str)


def log_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        return base / "RasterStudio" / "logs"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Logs" / "RasterStudio"
    return Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state")) / "raster-studio" / "logs"


def configure_logging(level: str | int | None = None, *, to_file: bool = True) -> None:
    level = level or os.environ.get("RASTER_STUDIO_LOG_LEVEL", "INFO")
    root = logging.getLogger("raster_studio")
    root.setLevel(level)
    if root.handlers:
        return
    console = logging.StreamHandler()
    console.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
    console.setLevel(logging.WARNING)
    root.addHandler(console)
    if to_file:
        try:
            d = log_dir()
            d.mkdir(parents=True, exist_ok=True)
            fh = RotatingFileHandler(d / "raster-studio.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
            fh.setFormatter(JsonFormatter())
            root.addHandler(fh)
        except OSError:
            root.warning("File logging unavailable; continuing with console logging only")
