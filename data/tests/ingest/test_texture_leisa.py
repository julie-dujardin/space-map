import numpy as np
from astropy.io import fits

from space_map_data.ingest.providers.textures.alignment import (
    cell_points,
    sphere_points,
)
from space_map_data.ingest.providers.textures.leisa import band_depth

BAND, CONTINUUM = [1.95, 2.05], [1.75, 1.85]
FILTER_DEG = 2


def _scan(path, nadir, sun, depth, size=120):
    """The files of a scan of a sphere from 20 radii away. ``depth`` gives the
    band depth at a latitude and longitude."""
    toward = sphere_points(*np.array(nadir))
    east = np.cross([0, 0, 1], toward)
    east /= np.linalg.norm(east)
    # The disc is 45 pixels in radius. Rows go up, to the north.
    v, u = (np.indices((size, size)) - (size - 1) / 2) / 45 / 20
    ray = u[..., None] * east + v[..., None] * np.cross(toward, east) - toward
    ray /= np.linalg.norm(ray, axis=-1, keepdims=True)
    along = -20 * (ray @ toward)
    gap = along**2 - 399
    seen = gap > 0
    ground = 20 * toward + (along - np.sqrt(np.maximum(gap, 0)))[..., None] * ray
    lats = np.degrees(np.arcsin(np.clip(ground[..., 2], -1, 1)))
    lons = np.degrees(np.arctan2(ground[..., 1], ground[..., 0])) % 360
    cosine = ground @ sphere_points(*np.array(sun))
    angles = [
        np.degrees(np.arccos(np.clip(c, -1, 1)))
        for c in (-(ground * ray).sum(axis=-1), cosine)
    ]
    planes = np.where(seen, [0 * lats, *angles, lats, lons], -999)
    light = np.where(seen, np.maximum(cosine, 0), 0) * 0.5
    um = np.r_[np.linspace(2.05, 1.95, 8), np.linspace(1.85, 1.75, 8)]
    cube = np.array([light * (1 - (w > 1.9) * depth(lats, lons)) for w in um])
    # A cosmic ray in one channel, on the ground under the spacecraft.
    cube[2, size // 2, size // 2] = 2.5
    files = [path / f"{len(list(path.iterdir()))}-{name}.fit" for name in "cwg"]
    waves = np.broadcast_to(um[:, None, None], cube.shape)
    for file, data in zip(files, (cube, waves, planes), strict=True):
        fits.writeto(file, data.astype(">f4"))
    return files


def test_puts_the_band_depth_where_the_scan_saw_it(tmp_path):
    """The step at 60° W stays at its longitude, and north stays up. The night
    side and the side away from the spacecraft have no value."""

    def depth(lats, lons):
        return np.where(lons > 300, 0.6, 0.4) + np.where(lats > 20, 0.1, 0)

    nadir, sun = (10, 300), (0, 280)
    scan = _scan(tmp_path, nadir, sun, depth)
    found = band_depth([scan], (36, 72), BAND, CONTINUUM, FILTER_DEG, [0.01])
    known = np.isfinite(found)
    lowest = np.min(
        [cell_points((36, 72)) @ sphere_points(*p) for p in np.array([nadir, sun])],
        axis=0,
    )
    assert not known[lowest < np.cos(np.radians(75))].any()
    # Seen from 20 radii, the ground is up to 3° steeper than from far away.
    assert known[lowest > np.cos(np.radians(71))].all()
    values = {
        (-7.5, -87.5): 0.4,
        (-7.5, -32.5): 0.6,
        (42.5, -87.5): 0.5,
        (42.5, -32.5): 0.7,
        # The ground under the cosmic ray.
        (12.5, -52.5): 0.6,
    }
    for (lat, lon), value in values.items():
        cell = found[int((90 - lat) // 5), int((lon + 180) // 5)]
        assert abs(cell - value) < 0.01, (lat, lon)


def test_averages_the_scans_by_their_noise(tmp_path):
    scans = [
        _scan(tmp_path, (0, 0), (0, 0), lambda lats, lons, d=d: d + 0 * lats)
        for d in (0.4, 0.6)
    ]
    found = band_depth(scans, (18, 36), BAND, CONTINUUM, FILTER_DEG, [0.01, 0.02])
    assert np.allclose(found[9, 18], (4 * 0.4 + 0.6) / 5, atol=1e-3)
