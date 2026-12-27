"""Where what stands up lies in a picture, or its shadow on the ground.

A top lies ``lean`` metres east and north of its foot for each metre of its
height. ``solid`` has the heights of the buildings on the cells of a box, and
``owner`` the index of the building on each cell, or -1.
"""

from collections.abc import Iterator

import cv2
import numpy as np
from scipy import ndimage

from ..grid import Box

# Metres from which something on an outline is a building.
LEAST_M = 2
# Light added to all, so that black is not noise.
_FLOOR = 0.02


def log_light(light: np.ndarray) -> np.ndarray:
    """The log of a light of 0..255."""
    return np.log(light / 255 + _FLOOR)


def lying(
    solid: np.ndarray, owner: np.ndarray, lean: np.ndarray, box: Box
) -> np.ndarray:
    """Cells to the east and to the south that each roof lies from its place."""
    cells = lean / (box.metres * box.shrink, -box.metres)
    return (cells[np.maximum(owner, 0)] * solid[..., None]).astype(np.float32)


def righted(
    picture: np.ndarray, lying: np.ndarray, border: int = cv2.BORDER_REPLICATE
) -> np.ndarray:
    """``picture`` with what lies ``lying`` pixels away put back."""
    rows, columns = np.indices(lying.shape[:2], np.float32)
    return cv2.remap(
        picture,
        columns + lying[..., 0],
        rows + lying[..., 1],
        cv2.INTER_LINEAR,
        borderMode=border,
    )


def _parts(
    solid: np.ndarray, owner: np.ndarray
) -> Iterator[tuple[int, tuple[slice, slice], np.ndarray]]:
    """Each building with a height: its index, its window and its heights."""
    for number, window in enumerate(ndimage.find_objects(owner + 1)):
        if window is None:
            continue
        heights = np.where(owner[window] == number, solid[window], 0)
        if heights.any():
            yield number, window, heights


def covered(
    solid: np.ndarray,
    owner: np.ndarray,
    lean: np.ndarray,
    box: Box,
    ground: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """The greatest height that lies on each cell, where each building lies
    ``lean`` metres east and north for each metre of its height, and the index
    of that building, or -1. ``ground`` has the metres over the sea of ground that
    is not level: a height is then that over the cell on which it lies."""
    rows, columns = solid.shape
    out = np.zeros(solid.shape, np.float32)
    whose = np.full(solid.shape, -1, np.int32)
    for number, (down, across), heights in _parts(solid, owner):
        x, y = lean[number] / (box.metres * box.shrink, -box.metres)
        # Less than a cell of ground for each step, so that nothing is left out.
        step = min(1, 0.75 / max(np.hypot(x, y), 0.01))
        foot, most = 0.0, heights.max()
        if ground is not None:
            foot = float(ground[down, across][heights > 0].mean())
            most += max(foot - float(ground.min()), 0)
        for height in np.arange(step, most + step, step):
            top, left = down.start + round(y * height), across.start + round(x * height)
            y0, x0 = max(top, 0), max(left, 0)
            y1 = min(top + heights.shape[0], rows)
            x1 = min(left + heights.shape[1], columns)
            if y0 >= y1 or x0 >= x1:
                continue
            least = height
            if ground is not None:
                least = np.maximum(height + ground[y0:y1, x0:x1] - foot, step)
            there = heights[y0 - top : y1 - top, x0 - left : x1 - left] >= least
            part = out[y0:y1, x0:x1]
            there &= part < height
            part[there] = height
            whose[y0:y1, x0:x1][there] = number
    return cv2.morphologyEx(out, cv2.MORPH_CLOSE, np.ones((3, 3))), whose


def is_free(
    cover: np.ndarray,
    solid: np.ndarray,
    owner: np.ndarray,
    lean: np.ndarray,
    box: Box,
    margin: int,
) -> np.ndarray:
    """Whether the way from each cell, ground or roof, is free. ``cover`` is the
    height that `covered` gives for ``lean``. Ground must be ``margin`` cells
    wide around it."""
    rows, columns = np.indices(solid.shape, np.float32)
    east, south = np.moveaxis(lying(solid, owner, lean, box), -1, 0)

    def at(values: np.ndarray) -> np.ndarray:
        return cv2.remap(values, columns + east, rows + south, cv2.INTER_NEAREST)

    near = cv2.dilate(cover, np.ones((margin, margin)))
    return np.where(solid > LEAST_M, at(cover) <= solid + 2, at(near) < 1.5)
