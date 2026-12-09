"""Shared, reproducible fixtures. All images are generated deterministically."""

from __future__ import annotations

import os

import numpy as np
import pytest
from PIL import Image

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def make_pattern(w: int = 64, h: int = 48, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    arr = rng.integers(0, 256, size=(h, w, 4), dtype=np.uint8)
    arr[..., 3] = 255
    return arr


def make_alpha_pattern(w: int = 32, h: int = 32) -> np.ndarray:
    """Every alpha value 0..255 with varied colors, including fully transparent pixels."""
    arr = np.zeros((h, w, 4), np.uint8)
    idx = np.arange(h * w).reshape(h, w)
    arr[..., 0] = (idx * 7) % 256
    arr[..., 1] = (idx * 13) % 256
    arr[..., 2] = (idx * 29) % 256
    arr[..., 3] = idx % 256
    arr[arr[..., 3] == 0, :3] = 0
    return arr


@pytest.fixture
def pattern() -> np.ndarray:
    return make_pattern()


@pytest.fixture
def png_path(tmp_path, pattern):
    p = tmp_path / "pattern.png"
    Image.fromarray(pattern, "RGBA").save(p)
    return p


@pytest.fixture
def alpha_png_path(tmp_path):
    p = tmp_path / "alpha.png"
    Image.fromarray(make_alpha_pattern(), "RGBA").save(p)
    return p
