"""Cylindrical equirectangular alignment to the renderer's convention."""

import numpy as np
from PIL import Image

DEFAULT_ALIGNMENT = {"west_positive": False, "lon_at_left_deg": -180.0}


def entry_alignment(entry: dict) -> dict:
    """Extract cylindrical-alignment fields from a yaml entry.

    Defaults match the renderer's expected convention (no flip, prime
    meridian at the image centre) so untagged entries are no-ops.
    """
    return {
        "west_positive": bool(entry.get("west_positive", False)),
        "lon_at_left_deg": float(entry.get("lon_at_left_deg", -180.0)),
    }


def align_cylindrical(
    img: Image.Image, *, west_positive: bool, lon_at_left_deg: float
) -> Image.Image:
    """Transform a cylindrical equirectangular image to the renderer's convention.

    The renderer (frontend/src/lib/math/orientation.ts) expects u=0 at
    longitude -180°, u=0.5 at 0° (prime meridian), and longitude increasing
    east with u.

    Two corrections applied in order:
      1. ``west_positive``: horizontally mirror W+ IAU sources (Jovian /
         Saturnian satellites, gas giants under System III) so the result is
         east-positive.
      2. ``lon_at_left_deg``: east-positive longitude at the source's left
         edge *after* any flip. The image is circularly shifted so this lands
         at -180°. Default -180° → no shift.
    """
    if west_positive:
        img = img.transpose(Image.Transpose.FLIP_LEFT_RIGHT)

    w, h = img.size
    shift_px = round((lon_at_left_deg + 180.0) / 360.0 * w) % w
    if shift_px == 0:
        return img

    left = img.crop((0, 0, w - shift_px, h))
    right = img.crop((w - shift_px, 0, w, h))
    out = Image.new(img.mode, (w, h))
    out.paste(right, (0, 0))
    out.paste(left, (shift_px, 0))
    return out


def sphere_points(lats: np.ndarray, lons: np.ndarray) -> np.ndarray:
    """Points of the unit sphere at latitudes and longitudes in degrees."""
    lat, lon = np.radians(lats), np.radians(lons)
    return np.stack(
        [np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)], axis=-1
    )


def cell_points(shape: tuple[int, int]) -> np.ndarray:
    """The centre of each cell of a map of the globe in the renderer's
    convention, on the unit sphere."""
    rows, columns = shape
    lons, lats = np.meshgrid(
        (np.arange(columns) + 0.5) * 360 / columns - 180,
        90 - (np.arange(rows) + 0.5) * 180 / rows,
    )
    return sphere_points(lats, lons)
