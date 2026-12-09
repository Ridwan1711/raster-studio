"""Automatic alignment of one raster layer onto another (feature matching).

Uses ORB keypoints + RANSAC to estimate a similarity transform (uniform
scale, rotation, translation). It is an *assist*: the result is reported
with inlier statistics, applied as a normal undoable transform, and can be
corrected by hand. Flat-colour artwork with few corners may not have enough
features; in that case :class:`AlignmentError` explains why instead of
returning a guess.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import numpy as np

from .errors import RasterStudioError
from .layers import RasterLayer, Transform


class AlignmentError(RasterStudioError):
    pass


@dataclass(frozen=True)
class AlignmentResult:
    transform: Transform
    matches: int
    inliers: int
    rms_error_px: float

    def to_dict(self) -> dict:
        return {
            "transform": self.transform.to_dict(),
            "matches": self.matches,
            "inliers": self.inliers,
            "rms_error_px": self.rms_error_px,
        }


def _gray(pixels: np.ndarray) -> np.ndarray:
    rgb = pixels[..., :3].astype(np.float32)
    a = pixels[..., 3:4].astype(np.float32) / 255.0
    # composite on mid grey so transparent areas do not create false edges
    flat = rgb * a + 128.0 * (1.0 - a)
    return cv2.cvtColor(flat.astype(np.uint8), cv2.COLOR_RGB2GRAY)


def transform_from_matrix(m: np.ndarray, width: int, height: int) -> Transform:
    """Decompose a similarity matrix (layer px -> canvas px) into a Transform."""
    a = m[:2, :2]
    det = float(np.linalg.det(a))
    if det <= 0:
        raise AlignmentError("Estimated transform mirrors the image; refusing to apply it")
    s = math.sqrt(det)
    theta = math.degrees(math.atan2(a[1, 0], a[0, 0]))
    c = np.array([width / 2.0, height / 2.0])
    xy = m[:2, 2] + a @ c - c
    return Transform(x=float(xy[0]), y=float(xy[1]), scale_x=s, scale_y=s, rotation=theta)


def estimate_alignment(
    reference: RasterLayer,
    moving: RasterLayer,
    *,
    max_features: int = 4000,
    min_inliers: int = 12,
) -> AlignmentResult:
    """Return the Transform for ``moving`` that overlays it on ``reference``."""
    orb = cv2.ORB_create(nfeatures=max_features)
    g_ref, g_mov = _gray(reference.pixels), _gray(moving.pixels)
    k1, d1 = orb.detectAndCompute(g_mov, None)
    k2, d2 = orb.detectAndCompute(g_ref, None)
    if d1 is None or d2 is None or len(k1) < min_inliers or len(k2) < min_inliers:
        raise AlignmentError(
            "Not enough distinctive features to align automatically "
            f"(found {0 if d1 is None else len(k1)} / {0 if d2 is None else len(k2)}). Align manually."
        )
    matcher = cv2.BFMatcher(cv2.NORM_HAMMING)
    pairs = matcher.knnMatch(d1, d2, k=2)
    good = [p[0] for p in pairs if len(p) == 2 and p[0].distance < 0.75 * p[1].distance]
    if len(good) < min_inliers:
        raise AlignmentError(f"Only {len(good)} reliable feature matches; align manually.")
    src = np.float32([k1[m.queryIdx].pt for m in good])
    dst = np.float32([k2[m.trainIdx].pt for m in good])
    m, mask = cv2.estimateAffinePartial2D(src, dst, method=cv2.RANSAC, ransacReprojThreshold=3.0)
    if m is None or mask is None:
        raise AlignmentError("Could not estimate a consistent transform; align manually.")
    inl = mask.ravel().astype(bool)
    n_in = int(inl.sum())
    if n_in < min_inliers:
        raise AlignmentError(f"Only {n_in} consistent matches; align manually.")
    # cv2 works in pixel-center coords; ours are continuous with pixel (i,j)
    # covering [i, i+1). Convert: p_ours = p_cv + 0.5.
    m3 = np.vstack([m, [0, 0, 1]])
    half = np.array([[1, 0, 0.5], [0, 1, 0.5], [0, 0, 1]])
    unhalf = np.array([[1, 0, -0.5], [0, 1, -0.5], [0, 0, 1]])
    m_ours = half @ m3 @ unhalf  # moving layer px -> reference layer px
    proj = (np.hstack([src[inl], np.ones((n_in, 1), np.float32)]) @ m3.T)[:, :2]
    rms = float(np.sqrt(np.mean(np.sum((proj - dst[inl]) ** 2, axis=1))))
    ref_m = reference.transform.matrix(reference.width, reference.height)
    total = ref_m @ m_ours
    t = transform_from_matrix(total, moving.width, moving.height)
    return AlignmentResult(transform=t, matches=len(good), inliers=n_in, rms_error_px=rms)
