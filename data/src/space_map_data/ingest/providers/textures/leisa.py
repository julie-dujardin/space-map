"""Draws the strength of an absorption from the cubes of New Horizons LEISA."""

from pathlib import Path

import numpy as np
from astropy.io import fits
from scipy.ndimage import distance_transform_edt, gaussian_filter, map_coordinates

from .alignment import cell_points, sphere_points

# Scattered light disturbs the channels from here on.
_CHANNELS = 197

# Ground is drawn while the Sun and the spacecraft are at most this far from
# overhead, in degrees. A scan fades out over the last ones, and at its edges.
_MAX_ANGLE = 75
_FADE = 5

# The same for the ground that the statistics of a scan are taken from.
_CORE_ANGLE = 70

# Robust sigmas from the median of a pixel at which a channel is a cosmic ray
# or a bad pixel.
_CLIP = 3.5

# Sigmas in the full width at half maximum of a Gaussian.
_FWHM = 2.3548


class _Scan:
    """A cube with its wavelengths and the place on the body of each pixel."""

    def __init__(self, cube: Path, wavelengths: Path, geometry: Path) -> None:
        self._cube = fits.getdata(cube)[:_CHANNELS]
        _, emission, incidence, lats, lons = fits.getdata(geometry).astype(float)
        self._disc = (np.abs(lats) <= 90) & (emission >= 0) & (emission < 90)
        self._core = self._disc & (emission < _CORE_ANGLE) & (incidence < _CORE_ANGLE)
        self._radius = np.sqrt(self._disc.sum() / np.pi)
        self._um = np.array(
            [np.nanmedian(w[self._core]) for w in fits.getdata(wavelengths)[:_CHANNELS]]
        )
        self._cos_emission = np.where(self._disc, np.cos(np.radians(emission)), 0)
        places = sphere_points(lats, lons)
        self._nadir = places.reshape(-1, 3)[np.argmax(self._cos_emission)]
        self._sun = np.linalg.lstsq(
            places[self._disc], np.cos(np.radians(incidence[self._disc]))
        )[0]
        # The projection of the camera that fits the places best. The limb is
        # left out: a pixel there holds a wide strip of ground.
        rows, columns = np.nonzero(self._disc & (emission < 80))
        ground = np.c_[places[rows, columns], np.ones(len(rows))]
        none = np.zeros_like(ground)
        x, y = columns[:, None] / len(lats) - 0.5, rows[:, None] / len(lats) - 0.5
        system = np.r_[
            np.c_[ground, none, -x * ground], np.c_[none, ground, -y * ground]
        ]
        self._camera = np.linalg.svd(system.T @ system)[2][-1].reshape(3, 4)

    def _brightness(self, window: list[float], filter_deg: float) -> np.ndarray:
        """The mean of the channels between two wavelengths, smoothed. Each
        channel is first brought to one level over the disc, so that a pixel
        that lacks some has the same mean."""
        low, high = window
        found = self._cube[(self._um >= low) & (self._um <= high)].astype(np.float32)
        found[(found < -1) | (found > 3) | (found == 0)] = np.nan
        levels = np.array([np.nanmedian(channel[self._core]) for channel in found])
        found *= (levels.mean() / levels)[:, None, None]
        half = len(found) / 2
        enough = np.isfinite(found).sum(axis=0) >= half
        pixels = found[:, enough]
        off = np.abs(pixels - np.nanmedian(pixels, axis=0))
        noise = 1.4826 * np.nanmedian(off, axis=0)
        noise = np.maximum(noise, np.nanmedian(noise[self._core[enough]]) / 2)
        pixels[off > _CLIP * noise] = np.nan
        mean = np.full(enough.shape, np.nan)
        mean[enough] = np.where(
            np.isfinite(pixels).sum(axis=0) >= half, np.nanmean(pixels, axis=0), np.nan
        )
        known = np.isfinite(mean)
        sigma = np.radians(filter_deg) * self._radius / _FWHM
        share = gaussian_filter(known.astype(float), sigma)
        total = gaussian_filter(np.where(known, mean, 0.0), sigma)
        return np.where(known & (share > 0.5), total / np.maximum(share, 1e-6), np.nan)

    def depth(
        self,
        shape: tuple[int, int],
        band_um: list[float],
        continuum_um: list[float],
        filter_deg: float,
    ) -> tuple[np.ndarray, np.ndarray]:
        """The depth of a band on a map of ``shape``, and the weight that each
        cell of it has for its light and its place in the scan."""
        cells = cell_points(shape)
        x, y, scale = np.moveaxis(
            cells @ self._camera[:, :3].T + self._camera[:, 3], -1, 0
        )
        pixels = (np.stack([y, x]) / scale + 0.5) * len(self._disc)
        facing = cells @ self._nadir > np.cos(np.radians(89))

        def on_map(picture: np.ndarray) -> np.ndarray:
            known = np.isfinite(picture)
            total = map_coordinates(np.where(known, picture, 0), pixels, order=1)
            share = map_coordinates(known.astype(float), pixels, order=1)
            return np.where(
                facing & (share > 0.99), total / np.maximum(share, 1e-6), np.nan
            )

        light = on_map(self._brightness(continuum_um, filter_deg))
        depth = 1 - on_map(self._brightness(band_um, filter_deg)) / light
        cosines = np.minimum(
            cells @ (self._sun / np.linalg.norm(self._sun)), on_map(self._cos_emission)
        )
        margin = _MAX_ANGLE - np.degrees(np.arccos(np.clip(cosines, 0, 1)))
        known = np.isfinite(depth) & (margin >= 0) & (light > 0.02)
        inside = distance_transform_edt(known) * 360 / shape[1]
        fade = np.clip(margin / _FADE, 0.02, 1) * np.clip(inside / _FADE, 0.02, 1)
        weight = fade * (light / np.nanmedian(light[known])) ** 2
        return np.where(known, depth, 0), np.where(known, weight, 0)


def band_depth(
    scans: list[list[Path]],
    shape: tuple[int, int],
    band_um: list[float],
    continuum_um: list[float],
    filter_deg: float,
    noise: list[float],
) -> np.ndarray:
    """The share of the light of a continuum that is missing in an absorption
    band, on a map of the globe from 180° W: NaN where no scan saw sunlit
    ground. ``scans`` have a cube, its wavelengths and its geometry each. They
    are blurred to ``filter_deg`` on the ground, and averaged by the ``noise``
    of each and by its light."""
    total, weights = np.zeros((2, *shape))
    for files, sigma in zip(scans, noise, strict=True):
        depth, weight = _Scan(*files).depth(shape, band_um, continuum_um, filter_deg)
        total += depth * weight / sigma**2
        weights += weight / sigma**2
    return np.divide(total, weights, np.full(shape, np.nan), where=weights > 0)
