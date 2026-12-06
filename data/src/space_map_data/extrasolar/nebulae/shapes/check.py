"""Images that compare a fitted shape with its source, seen from Earth and from the side."""

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from scipy.ndimage import gaussian_filter

PIXELS = 360


def gaussian_image(
    centres: np.ndarray,
    covs: np.ndarray,
    weights: np.ndarray,
    half: float,
    axes: tuple[int, int],
) -> np.ndarray:
    """Light of the Gaussians summed along the third axis, per pixel, on a square of
    side 2 `half` pc. Row 0 is the top of axis 1, column 0 the left of axis 0.
    Gaussians outside the square are left out."""
    image = np.zeros((PIXELS, PIXELS))
    step = 2 * half / PIXELS
    grid = (np.arange(PIXELS) + 0.5) * step - half
    a, b = axes
    for mean, cov, w in zip(centres, covs, weights, strict=True):
        # A 0.7-pixel blur lets samples at pixel centres keep a narrow Gaussian's light.
        c2 = cov[np.ix_((a, b), (a, b))] + np.eye(2) * step * step / 2
        inv = np.linalg.inv(c2)
        reach = 4 * np.sqrt(np.diag(c2))
        lo = np.searchsorted(grid, mean[[a, b]] - reach)
        hi = np.searchsorted(grid, mean[[a, b]] + reach)
        if (hi <= lo).any():
            continue
        u = grid[lo[0] : hi[0]][:, None] - mean[a]
        v = grid[lo[1] : hi[1]][None, :] - mean[b]
        q = inv[0, 0] * u * u + 2 * inv[0, 1] * u * v + inv[1, 1] * v * v
        density = np.exp(-0.5 * q) / (2 * np.pi * np.sqrt(np.linalg.det(c2)))
        image[lo[0] : hi[0], lo[1] : hi[1]] += w * density * step * step
    return image.T[::-1]


def sample_image(
    points: np.ndarray,
    weights: np.ndarray,
    cell: np.ndarray,
    half: float,
    axes: tuple[int, int],
) -> np.ndarray:
    """Light of the samples per pixel, each blurred to the size of its cell."""
    a, b = axes
    image = np.histogram2d(
        points[:, a],
        points[:, b],
        bins=PIXELS,
        range=[[-half, half]] * 2,
        weights=weights,
    )[0]
    sigma = np.asarray(cell)[[a, b]] / np.sqrt(12) / (2 * half / PIXELS)
    return gaussian_filter(image, sigma).T[::-1] / weights.sum()


def similarity(one: np.ndarray, two: np.ndarray, blur_px: float = 2.0) -> float:
    """Correlation of two images after the same blur."""
    return float(
        np.corrcoef(
            gaussian_filter(one, blur_px).ravel(), gaussian_filter(two, blur_px).ravel()
        )[0, 1]
    )


def save_panels(path: Path, panels: list[tuple[str, np.ndarray]]) -> None:
    """One PNG of square panels side by side, each on an asinh stretch to its own
    99.9th percentile, with its label."""
    tiles = []
    for label, image in panels:
        top = np.percentile(image[image > 0], 99.9) if (image > 0).any() else 1.0
        scaled = np.arcsinh(image / top * 30) / np.arcsinh(30)
        tile = Image.fromarray((np.clip(scaled, 0, 1) * 255).astype(np.uint8)).convert(
            "RGB"
        )
        ImageDraw.Draw(tile).text((6, 4), label, fill=(255, 200, 0))
        tiles.append(tile)
    sheet = Image.new(
        "RGB", (PIXELS * len(tiles) + 4 * (len(tiles) - 1), PIXELS), (60, 60, 60)
    )
    for k, tile in enumerate(tiles):
        sheet.paste(tile, (k * (PIXELS + 4), 0))
    sheet.save(path)
