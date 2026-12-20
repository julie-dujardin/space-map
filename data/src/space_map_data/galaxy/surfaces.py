"""The depth of the Magellanic Clouds along each line of sight, fitted to OGLE
variable stars.

For a Cloud (`lmc`, `smc`), a population (`young`, `old`) and sky positions,
`Surface.depth` gives the distances of the population's stars as one Gaussian or
two. Young stars follow the classical Cepheids of Jacyszyn-Dobrzeniecka et al.
2016 (Acta Astron. 66, 149, table 3), old stars the RRab of Jacyszyn-Dobrzeniecka
et al. 2017 (Acta Astron. 67, 1, table 2). Each star in these tables has its own
distance and error. The median error is 1.4 kpc in the LMC and 1.8 kpc in the SMC.
For the Cepheids, most of it is the 0.02 mag zero point of the OGLE photometry in
I and V. The intrinsic width of the period-luminosity relation is not in it.

The fit of one Cloud and population (`fit`):
- A background. In the LMC it is the plane of the stars, by the method of
  Jacyszyn-Dobrzeniecka et al. 2016 (their eq. 21-23, 3σ clipping): the
  distance at the centre, the inclination and the line of nodes. In the SMC,
  which is not a disc, it is the median distance on every line of sight.
- On a sky grid, a cell of the NEIGHBOURS nearest stars at each node, with
  tricube weights (about 54 stars in effect). The stars' distances about the
  background have a mean, which follows the warps and gradients.
- About that mean, a larger cell (WIDTH_NEIGHBOURS, about 216 stars in effect)
  gives the shape of the distribution: a Gaussian of width s, where each star
  adds its own error in quadrature. Thus s is the thickness with the errors
  taken out. In the LMC disc the thickness is less than the errors, and a small
  cell cannot measure it. In the SMC, two such Gaussians replace the one where
  they fit much better (BIC) and their peaks stand apart (Ashman's D).
- The LMC's map about its plane is the warp of its disc.

A node whose cell is wider than REACH holds no fit. Its values continue those of
the fitted nodes as a harmonic function (a smooth fill with no new extremes).
`Depth.reach` is the radius of the cell at each position.

The fit keeps the zero point of each table (the Cepheids on Pietrzyński et al.
2013, the RR Lyrae on Braga et al. 2015). `adopt` turns it into the surface that
stars are placed on:
- Scale: distances and thicknesses are multiplied by one factor per surface, so
  that at the Cloud's centre the background (the LMC's plane, the SMC's median)
  lies at the distance the app gives the Cloud (`HOSTS`: LMC 49.59 kpc,
  Pietrzyński et al. 2019; SMC 62.44 kpc, Graczyk et al. 2020). The centre is
  the one the app pairs with that distance. The shape is kept, and so is the
  structure about the background at the centre.
- Warps: past the LMC Cepheids, the disc bends away from us in the south-west
  (Choi et al. 2018) and north-east (Saroon & Subramanian 2022). `WARPS` holds
  what the papers state; `Depth.warp` says where the depth is modelled from them.
- Layer: the LMC Cepheid cells do not resolve the disc's thickness, so the
  LMC disc takes the gas layer of LAYER, the same for its stars, light and dust.
- Floor: elsewhere, a thickness below FLOOR is not resolved by the fit and
  becomes FLOOR, an upper bound; `Depth.floored` says where.
"""

import json
import logging
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
from scipy import ndimage, sparse
from scipy.sparse.linalg import splu
from scipy.spatial import KDTree
from scipy.special import logsumexp

from space_map_data.constants.manifests.catalogues import load_catalogues
from space_map_data.dust.nest import smoothstep
from space_map_data.dust.sources import file_digest
from space_map_data.extrasolar.sources import distances
from space_map_data.utils.paths import DERIVED_DIR, SOURCES_CATALOGUES_DIR

logger = logging.getLogger(__name__)

ROOT = SOURCES_CATALOGUES_DIR / "galaxy-structure"
FILE = DERIVED_DIR / "galaxy" / "magellanic-surfaces.npz"


@dataclass(frozen=True)
class Cloud:
    """The centre of a Cloud's sky grid (RA, Dec in deg) and the half width of
    the grid (deg on the tangent plane). `tilted`: the background is a fitted
    plane. `mixture`: a line of sight can hold two components."""

    name: str
    centre: tuple[float, float]
    half_width: float
    tilted: bool
    mixture: bool


# The centres of Jacyszyn-Dobrzeniecka et al. 2016: van der Marel & Kallivayalil
# 2014 (LMC), Stanimirović et al. 2004 (SMC). The grids cover the cones of the
# Gaia DR4 members (15°, 10°).
CLOUDS = {
    "lmc": Cloud("lmc", (80.05, -69.30), 16.0, True, False),
    "smc": Cloud("smc", (16.25, -72.42), 11.0, False, True),
}
# The manifest entry of each population's table, and the column of its RA.
TABLES = {
    "young": ("jacyszyn-dobrzeniecka-2016", 7),
    "old": ("jacyszyn-dobrzeniecka-2017", 8),
}
SIZE = 256
NEIGHBOURS = 100
WIDTH_NEIGHBOURS = 400
# The widest cell (deg) that holds a fit.
REACH = 1.5
PLANE_CLIP = 3.0
# Stars this many σ off their cell's Gaussian are left out: blends, stars of
# the other Cloud or of the Bridge.
CLIP = 4.0
# Two components need a BIC better by MIN_BIC, Ashman's D over SEPARATION and a
# share of MIN_SHARE each.
MIN_BIC = 10.0
SEPARATION = 2.0
MIN_SHARE = 0.1
ITERATIONS = 60
# Cells fitted at once: the arrays are cells × neighbours × 2.
CHUNK = 2048
PC_PER_KPC = 1000.0
# The centre and distance (pc) that the app gives each Cloud.
HOSTS = {host.name.lower(): host for host in distances.CLOUDS}
# kpc. Thinner cells are not resolved: the error of a 216-star cell's variance
# is about 0.25 kpc².
FLOOR = 0.5


@dataclass(frozen=True)
class Warp:
    """A bend of the LMC disc away from us, normal to its plane. It starts at
    `onset` and reaches `amplitude` (kpc) at `end`: kpc in the plane from
    WARP_ORIGIN along the steepest distance gradient, positive toward the far
    side (south-west)."""

    onset: float
    end: float
    amplitude: float


# Choi et al. 2018 (ApJ 866, 90; Sect. 6.3, p. 19, Fig. 14): the south-western
# warp starts at about 5.5 kpc from the centre (~7° on the sky) and departs up to
# ~4 kpc from the plane, away from us. Saroon & Subramanian 2022 (A&A,
# 10.1051/0004-6361/202141435; Sect. 4, p. 4, Fig. 3): the north-eastern warp
# starts at ~5.0 kpc and departs ~1.2 kpc, away from us; the south-western one is
# seen to ~9.5 kpc, the north-eastern one to ~7.0 kpc, taken here as where each
# reaches its amplitude. Both measure along the axis perpendicular to the line of
# nodes, about their own planes (i 25.9°, 23.3°; nodes 149.2°, 160.4°); here the
# axis is the surface's own, so the bend stays normal to the plane it bends.
# Neither fits a profile: the smoothstep from onset to end is ours.
WARPS = (Warp(5.5, 9.5, 4.0), Warp(-5.0, -7.0, 1.2))
# The LMC's photometric centre (van der Marel 2001), the origin of both papers.
WARP_ORIGIN = (82.25, -69.5)
# deg. The warps fade in over this width from the fitted cells, which keep their fit.
BLEND = 1.0
# Halvings of the search for where a sight line meets the bent disc: 1e-11 kpc.
BISECTIONS = 40
# The red clump the warps were found in is the disc. The RRab are a thick
# spheroid (thickness 2.1 kpc), and where they reach the south-western warp they
# lie nearer than their plane, not farther.
WARPED = frozenset({("lmc", "young")})
# kpc, 1σ of a Gaussian along the plane's normal: the H I disc's scale height,
# ≈ 180 pc (Padoan et al. 2001, ApJ 555, L33; abstract and Sect. 3, p. 4: mean
# 176 pc, 130-280 pc over the disc), taken as its 1σ. The dust disc is 100-200
# pc thick (Block et al. 2010, ApJ 718, L1, Sect. 3). The Cepheid cells cannot
# stand in: their width over the errors (0.74 kpc, 0.033 mag at the median)
# could be the P-L relation's own width and field zero points, which the errors
# leave out, and it spreads from cell to cell as a 216-star cell's noise does.
LAYER = 0.18
LAYERED = frozenset({("lmc", "young")})


@dataclass(frozen=True)
class Stars:
    """Stars of one Cloud: RA and Dec (deg), distance and its error (kpc)."""

    ra: np.ndarray
    dec: np.ndarray
    distance: np.ndarray
    error: np.ndarray


@dataclass(frozen=True)
class Plane:
    """A plane through the point at `distance` (kpc) toward the grid centre.
    Inclination and line of nodes in deg; the nodes are a position angle east
    of north, and the near side lies at nodes − 90°."""

    distance: float
    inclination: float
    nodes: float

    def along(self, xi: np.ndarray, eta: np.ndarray, zeta: np.ndarray) -> np.ndarray:
        """The distance (kpc) to the plane along the directions with these
        cosines (`cosines`)."""
        near = np.radians(self.nodes - 90)
        tilt = np.tan(np.radians(self.inclination))
        return self.distance / (zeta + tilt * (np.sin(near) * xi + np.cos(near) * eta))


@dataclass(frozen=True)
class Depth:
    """The distances of a population's stars at sky positions: two Gaussian
    components (near, far), each with its share, distance and 1σ thickness
    (kpc), all (n, 2). Where a line of sight holds one component, the two are
    equal. `reach` (n,) is the radius (deg) of the cell at each position: past
    REACH the values are a fill, not a fit. `warp` (n,) is the share of the
    distance modelled from the papers of WARPS: 0 where none, 1 where only they
    speak. `floored` (n, 2): the thickness is FLOOR, an upper bound."""

    share: np.ndarray
    distance: np.ndarray
    thickness: np.ndarray
    reach: np.ndarray
    warp: np.ndarray
    floored: np.ndarray


@dataclass(frozen=True)
class Surface:
    """The depth of one Cloud and population on a square sky grid about the
    Cloud's centre. A node holds the near component's share, the distance and
    thickness of each component (kpc), the radius of its cell (deg), the share
    of the distance from the warps and whether each thickness is floored. Rows go
    north, columns east. `scale`: the factor from the table's zero point."""

    cloud: Cloud
    population: str
    plane: Plane
    share: np.ndarray
    distance: np.ndarray
    thickness: np.ndarray
    reach: np.ndarray
    warp: np.ndarray
    floored: np.ndarray
    scale: float

    def depth(self, ra: np.ndarray, dec: np.ndarray) -> Depth:
        """The depth at these positions (deg), interpolated on the grid.
        Positions past the grid take its edge."""
        xi, eta, _ = cosines(self.cloud, np.asarray(ra), np.asarray(dec))
        at = _grid_coordinates(self.cloud, self.share.shape[0], xi, eta)

        def sample(grid: np.ndarray) -> np.ndarray:
            return ndimage.map_coordinates(grid, at, order=1, mode="nearest")

        near = sample(self.share)
        thickness = np.stack([sample(g) for g in self.thickness], axis=-1)
        return Depth(
            np.stack((near, 1 - near), axis=-1),
            np.stack([sample(g) for g in self.distance], axis=-1),
            thickness,
            sample(self.reach),
            sample(self.warp),
            thickness == FLOOR,
        )


def cosines(
    cloud: Cloud, ra: np.ndarray, dec: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Direction cosines of positions (deg) at the Cloud's centre: east, north
    and along the line of sight to the centre."""
    a = np.radians(ra - cloud.centre[0])
    d, d0 = np.radians(dec), np.radians(cloud.centre[1])
    return (
        np.cos(d) * np.sin(a),
        np.sin(d) * np.cos(d0) - np.cos(d) * np.sin(d0) * np.cos(a),
        np.cos(d) * np.cos(d0) * np.cos(a) + np.sin(d) * np.sin(d0),
    )


def background(
    cloud: Cloud, plane: Plane, xi: np.ndarray, eta: np.ndarray, zeta: np.ndarray
) -> np.ndarray:
    """The background distance (kpc) along the directions with these cosines:
    the plane for a tilted Cloud, else `plane.distance` on every line of sight."""
    if cloud.tilted:
        return plane.along(xi, eta, zeta)
    return np.full(np.shape(zeta), plane.distance)


def _grid_axis(cloud: Cloud, size: int) -> np.ndarray:
    """The east (or north) direction cosine of each grid column (or row)."""
    half = cloud.half_width
    return np.radians(-half + (np.arange(size) + 0.5) * 2 * half / size)


def _grid_coordinates(
    cloud: Cloud, size: int, xi: np.ndarray, eta: np.ndarray
) -> np.ndarray:
    """Fractional (row, column) of direction cosines on the grid."""
    half = cloud.half_width
    return np.stack(
        [(np.degrees(v) + half) / (2 * half) * size - 0.5 for v in (eta, xi)]
    )


def _sexagesimal(text: str, scale: float) -> float:
    sign = -1.0 if text.startswith("-") else 1.0
    whole, minutes, seconds = (abs(float(v)) for v in text.split(":"))
    return sign * scale * (whole + minutes / 60 + seconds / 3600)


def read_stars(path: Path, ra_column: int, cloud: str) -> Stars:
    """The stars of `cloud` in an OGLE 3D-structure table. The first column is
    the Cloud (LMC, SMC, MBR); RA and Dec (sexagesimal) start at `ra_column`,
    and the distance and its error follow them."""
    rows = [
        line.split()
        for line in path.read_text().splitlines()
        if line.strip() and not line.startswith("#")
    ]
    rows = [row for row in rows if row[0] == cloud.upper()]
    return Stars(
        np.array([_sexagesimal(row[ra_column], 15.0) for row in rows]),
        np.array([_sexagesimal(row[ra_column + 1], 1.0) for row in rows]),
        np.array([float(row[ra_column + 2]) for row in rows]),
        np.array([float(row[ra_column + 3]) for row in rows]),
    )


def fit_plane(
    xi: np.ndarray,
    eta: np.ndarray,
    zeta: np.ndarray,
    distance: np.ndarray,
    error: np.ndarray,
) -> tuple[Plane, np.ndarray]:
    """The plane of least χ² in distance modulus, and the stars it keeps."""
    # 1/d is linear in (1/D, A/D, B/D), with (A, B) = tan i toward the near side.
    design = np.stack((zeta, xi, eta), axis=1)
    sigma = 5 / np.log(10) * error / distance
    keep = np.ones(len(distance), bool)
    solution, *_ = np.linalg.lstsq(design * distance[:, None], np.ones(len(distance)))
    for _ in range(50):
        for _ in range(5):
            inverse = design @ solution
            modulus = 5 * np.log10(distance * inverse)
            slope = 5 / np.log(10) * design / inverse[:, None]
            step, *_ = np.linalg.lstsq(
                slope[keep] / sigma[keep, None], -modulus[keep] / sigma[keep]
            )
            solution = solution + step
        modulus = 5 * np.log10(distance * (design @ solution))
        kept = np.abs(modulus) < PLANE_CLIP * modulus[keep].std()
        if (kept == keep).all():
            break
        keep = kept
    east, north = solution[1:] / solution[0]
    plane = Plane(
        float(1 / solution[0]),
        float(np.degrees(np.arctan(np.hypot(east, north)))),
        float((np.degrees(np.arctan2(east, north)) + 90) % 360),
    )
    return plane, keep


def _log_normal(offset: np.ndarray, variance: np.ndarray) -> np.ndarray:
    return -0.5 * (np.log(2 * np.pi * variance) + offset**2 / variance)


def _one(r: np.ndarray, v: np.ndarray, w: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Per row, the weighted most likely mean and intrinsic variance of `r`,
    where each value adds its error variance `v`. Fisher scoring."""
    total = w.sum(axis=1)
    mean = (w * r).sum(axis=1) / total
    s2 = (w * (r - mean[:, None]) ** 2).sum(axis=1) / total
    s2 = np.maximum(s2 - (w * v).sum(axis=1) / total, 0.0)
    for _ in range(ITERATIONS):
        t = s2[:, None] + v
        mean = (w * r / t).sum(axis=1) / (w / t).sum(axis=1)
        gradient = (w * ((r - mean[:, None]) ** 2 / t**2 - 1 / t)).sum(axis=1)
        s2 = np.maximum(s2 + gradient / (w / t**2).sum(axis=1), 0.0)
    return mean, s2


def _two(
    r: np.ndarray, v: np.ndarray, w: np.ndarray, mean: np.ndarray, s2: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Per row, a mixture of two Gaussians with errors deconvolved (Bovy et
    al. 2011, extreme deconvolution), started on either side of the one
    Gaussian (`mean`, `s2`). The shares, means and intrinsic variances (rows ×
    2) and the log likelihood."""
    spread = np.sqrt(s2 + (w * v).sum(axis=1) / w.sum(axis=1))
    means = np.stack((mean - spread, mean + spread), axis=1)
    variances = np.repeat(np.maximum(s2 / 4, 0.1)[:, None], 2, axis=1)
    shares = np.full_like(means, 0.5)
    rr, vv, ww = r[:, None, :], v[:, None, :], w[:, None, :]
    for _ in range(ITERATIONS * 2):
        t = variances[..., None] + vv
        log_p = np.log(shares)[..., None] + _log_normal(rr - means[..., None], t)
        q = ww * np.exp(log_p - logsumexp(log_p, axis=1, keepdims=True))
        gain = variances[..., None] / t
        b = means[..., None] + gain * (rr - means[..., None])
        total = np.maximum(q.sum(axis=2), 1e-12)
        shares = np.maximum(total / w.sum(axis=1)[:, None], 1e-9)
        means = (q * b).sum(axis=2) / total
        spread_b = (means[..., None] - b) ** 2 + variances[..., None] * (1 - gain)
        variances = (q * spread_b).sum(axis=2) / total
    t = variances[..., None] + vv
    log_p = np.log(shares)[..., None] + _log_normal(rr - means[..., None], t)
    return shares, means, variances, (w * logsumexp(log_p, axis=1)).sum(axis=1)


def _cells(
    r: np.ndarray, v: np.ndarray, w: np.ndarray, mixture: bool
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The fit of each cell (rows of `r`): near share, means and intrinsic
    variances of the two components (rows × 2)."""
    # Weights sum to the effective number of stars, which the BIC counts.
    w = w * (w.sum(axis=1) / (w**2).sum(axis=1))[:, None]
    for _ in range(3):
        mean, s2 = _one(r, v, w)
        w = np.where(np.abs(r - mean[:, None]) < CLIP * np.sqrt(s2[:, None] + v), w, 0)
    mean, s2 = _one(r, v, w)
    share = np.full(len(r), 0.5)
    means, variances = np.stack((mean, mean), 1), np.stack((s2, s2), 1)
    if not mixture:
        return share, means, variances
    shares, two_means, two_variances, log_two = _two(r, v, w, mean, s2)
    log_one = (w * _log_normal(r - mean[:, None], s2[:, None] + v)).sum(axis=1)
    count = w.sum(axis=1)
    error = (w * v).sum(axis=1) / count
    apart = np.abs(two_means[:, 1] - two_means[:, 0]) / np.sqrt(
        (two_variances.sum(axis=1) + 2 * error) / 2
    )
    two = (
        (2 * (log_two - log_one) - 3 * np.log(count) > MIN_BIC)
        & (apart > SEPARATION)
        & (shares.min(axis=1) > MIN_SHARE)
    )
    order = np.argsort(two_means, axis=1)
    pick = np.arange(len(r))[:, None]
    share = np.where(two, shares[pick, order][:, 0], share)
    means = np.where(two[:, None], two_means[pick, order], means)
    variances = np.where(two[:, None], two_variances[pick, order], variances)
    return share, means, variances


def _fit_cells(
    tree: KDTree,
    points: np.ndarray,
    values: np.ndarray,
    variance: np.ndarray,
    count: int,
    mixture: bool,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """`_cells` at each point, over its `count` nearest stars, tricube weighted."""
    count = min(count, len(values))
    share = np.empty(len(points))
    means, variances = np.empty((len(points), 2)), np.empty((len(points), 2))
    for start in range(0, len(points), CHUNK):
        part = slice(start, start + CHUNK)
        reach, index = tree.query(points[part], count)
        weight = (1 - (reach / np.maximum(reach[:, -1:], 1e-12)) ** 3) ** 3
        share[part], means[part], variances[part] = _cells(
            values[index], variance[index], weight, mixture
        )
    return share, means, variances


def _extend(grids: np.ndarray, known: np.ndarray) -> np.ndarray:
    """`grids` (fields × rows × columns) where each node outside `known` takes
    the harmonic function that meets the known nodes, with zero slope at the
    grid's edge."""
    if known.all():
        return grids
    number = np.full(known.shape, -1)
    number[~known] = np.arange((~known).sum())
    diagonal = np.zeros((~known).sum())
    pairs, source = [], np.zeros((len(diagonal), len(grids)))
    for axis in (0, 1):
        for step in (1, -1):
            here = [slice(None), slice(None)]
            there = [slice(None), slice(None)]
            here[axis] = slice(max(0, -step), known.shape[axis] - max(0, step))
            there[axis] = slice(max(0, step), known.shape[axis] - max(0, -step))
            a, b = number[tuple(here)], number[tuple(there)]
            open_ = a >= 0
            np.add.at(diagonal, a[open_], 1)
            linked = open_ & (b >= 0)
            pairs.append((a[linked], b[linked]))
            fixed = open_ & (b < 0)
            values = grids[(slice(None), *there)][:, fixed]
            np.add.at(source, a[fixed], values.T)
    i = np.concatenate([p[0] for p in pairs])
    j = np.concatenate([p[1] for p in pairs])
    n = len(diagonal)
    matrix = sparse.csc_matrix(
        (
            np.concatenate((diagonal, -np.ones(len(i)))),
            (np.concatenate((np.arange(n), i)), np.concatenate((np.arange(n), j))),
        ),
        shape=(n, n),
    )
    filled = grids.copy()
    filled[:, ~known] = splu(matrix).solve(source).T
    return filled


def fit(stars: Stars, cloud: Cloud, population: str, size: int = SIZE) -> Surface:
    """The background and the depth grid of one Cloud and population."""
    xi, eta, zeta = cosines(cloud, stars.ra, stars.dec)
    if cloud.tilted:
        plane, _ = fit_plane(xi, eta, zeta, stars.distance, stars.error)
    else:
        plane = Plane(float(np.median(stars.distance)), 0.0, 0.0)
    residual = stars.distance - background(cloud, plane, xi, eta, zeta)
    variance = stars.error**2
    axis = _grid_axis(cloud, size)
    north, east = (g.ravel() for g in np.meshgrid(axis, axis, indexing="ij"))
    nodes = np.c_[east, north]
    tree = KDTree(np.c_[xi, eta])
    reach = np.degrees(tree.query(nodes, min(NEIGHBOURS, len(residual)))[0][:, -1])
    known = reach <= REACH
    if not known.any():
        raise ValueError(f"{cloud.name} {population}: no cell within {REACH}°")
    _, small, _ = _fit_cells(tree, nodes[known], residual, variance, NEIGHBOURS, False)
    grid = np.zeros((1, size * size))
    grid[0, known] = small[:, 0]
    mean = _extend(grid.reshape(1, size, size), known.reshape(size, size))[0]
    at = _grid_coordinates(cloud, size, xi, eta)
    local = residual - ndimage.map_coordinates(mean, at, order=1, mode="nearest")
    share, means, variances = _fit_cells(
        tree, nodes[known], local, variance, WIDTH_NEIGHBOURS, cloud.mixture
    )
    means += small[:, :1]
    fields = np.zeros((5, size * size))
    fields[:, known] = np.vstack((share, means.T, np.sqrt(variances).T))
    fields = _extend(fields.reshape(5, size, size), known.reshape(size, size))
    base = background(cloud, plane, east, north, np.sqrt(1 - east**2 - north**2))
    return Surface(
        cloud,
        population,
        plane,
        fields[0],
        fields[1:3] + base.reshape(size, size),
        fields[3:5],
        reach.reshape(size, size),
        np.zeros((size, size)),
        np.zeros((2, size, size), bool),
        1.0,
    )


def _height(along: np.ndarray) -> np.ndarray:
    """The bend of WARPS (kpc, away from us) at these places in the plane."""
    return np.sum(
        [
            w.amplitude * smoothstep((along - w.onset) / (w.end - w.onset))
            for w in WARPS
        ],
        axis=0,
    )


def _sights(cloud: Cloud, size: int) -> np.ndarray:
    """The unit vector (east, north, along) of each node's line of sight."""
    axis = _grid_axis(cloud, size)
    north, east = np.meshgrid(axis, axis, indexing="ij")
    return np.stack((east, north, np.sqrt(1 - east**2 - north**2)), axis=-1)


def _normal(plane: Plane) -> np.ndarray:
    """The plane's unit normal, away from us, on the axes of `_sights`."""
    near = np.radians(plane.nodes - 90)
    tilt = np.tan(np.radians(plane.inclination))
    normal = np.array([tilt * np.sin(near), tilt * np.cos(near), 1.0])
    return normal / np.linalg.norm(normal)


def _warp(
    cloud: Cloud, plane: Plane, reach: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """Per node, the weight of WARPS (their ramp, faded in over BLEND from the
    fitted nodes) and the distance (kpc) of the plane bent by their full
    amplitude."""
    size = reach.shape[0]
    sight = _sights(cloud, size)
    on_plane = plane.along(*np.moveaxis(sight, -1, 0))
    origin = np.concatenate(cosines(cloud, *(np.array([v]) for v in WARP_ORIGIN)))
    origin *= plane.along(*origin)
    near = np.radians(plane.nodes - 90)
    normal = _normal(plane)
    # The sky direction of the far side, laid into the plane.
    far = np.array([-np.sin(near), -np.cos(near), 0.0])
    far -= (far @ normal) * normal
    far /= np.linalg.norm(far)
    crossing = (sight * on_plane[..., None] - origin) @ far
    # The papers measure the bend at a star's own place in the plane: a sight
    # line meets the bent disc where along = crossing + shift · height(along).
    # On the LMC grid it meets it once; a steeper bend could fold it, and the
    # search would then take one of the meetings.
    shift = (sight @ far) / (sight @ normal)
    span = shift * max(w.amplitude for w in WARPS)
    low = crossing + np.minimum(span, 0)
    high = crossing + np.maximum(span, 0)
    for _ in range(BISECTIONS):
        middle = (low + high) / 2
        short = middle - shift * _height(middle) < crossing
        low, high = np.where(short, middle, low), np.where(short, high, middle)
    along = (low + high) / 2
    ramps = [smoothstep((along - w.onset) / (w.end - w.onset)) for w in WARPS]
    amplitude = np.sum([w.amplitude * (r > 0) for w, r in zip(WARPS, ramps)], axis=0)
    gap = ndimage.distance_transform_edt(reach > REACH) * 2 * cloud.half_width / size
    weight = np.sum(ramps, axis=0) * smoothstep(gap / BLEND)
    return weight, on_plane + amplitude / (sight @ normal)


def adopt(surface: Surface) -> Surface:
    """`surface` scaled so that its background lies at its host's distance at
    the host's centre, bent by WARPS if WARPED, with the thickness of LAYER if
    LAYERED, else its own floored at FLOOR."""
    # Both host distances are a fitted geometry's value at the centre (a plane
    # through 20 binaries; linear trends through 15). The surface's own value
    # there holds its cell's structure: 1 kpc under the LMC Cepheid plane.
    host = HOSTS[surface.cloud.name]
    at = cosines(surface.cloud, np.array([host.ra]), np.array([host.dec]))
    at_host = background(surface.cloud, surface.plane, *at)[0]
    scale = host.distance / PC_PER_KPC / float(at_host)
    plane = replace(surface.plane, distance=surface.plane.distance * scale)
    distance = surface.distance * scale
    warp = np.zeros_like(surface.reach)
    if (surface.cloud.name, surface.population) in WARPED:
        # The papers give the bend from the plane, so the fill's offset from it
        # gives way as the bend grows.
        warp, bent = _warp(surface.cloud, plane, surface.reach)
        distance = (1 - warp) * distance + warp * bent
    thickness = surface.thickness * scale
    floored = thickness < FLOOR
    thickness = np.maximum(thickness, FLOOR)
    if (surface.cloud.name, surface.population) in LAYERED:
        # Along each sight line, as the fit's thickness is.
        mu = _sights(surface.cloud, surface.reach.shape[0]) @ _normal(plane)
        thickness = np.repeat((LAYER / mu)[None], len(thickness), axis=0)
        floored = np.zeros_like(floored)
    return replace(
        surface,
        plane=plane,
        distance=distance,
        thickness=thickness,
        warp=warp,
        floored=floored,
        scale=surface.scale * scale,
    )


def build(path: Path = FILE, root: Path = ROOT, size: int = SIZE) -> None:
    """Fit and adopt every Cloud and population from the tables under `root`;
    write them to `path` (one .npz: the grids, and a JSON `meta` of their
    frames, planes, scales, the adopted constants and the sources)."""
    catalogues = {c.key: c for c in load_catalogues("galaxy-structure")}
    surfaces, sources = [], {}
    for population, (key, ra_column) in TABLES.items():
        (remote,) = catalogues[key].urls
        table = root / key / remote.name
        sources[key] = {"file": remote.name, "sha256": file_digest(table)}
        for cloud in CLOUDS.values():
            stars = read_stars(table, ra_column, cloud.name)
            surface = adopt(fit(stars, cloud, population, size))
            fitted = surface.reach <= REACH
            logger.info(
                "%s %s: %d stars; background %.2f kpc, i %.1f°, nodes %.1f°, scale "
                "%.4f; %d of %d nodes fitted, %d with two components; median "
                "thickness %.2f kpc, %d nodes floored; %d nodes warped",
                cloud.name,
                population,
                len(stars.ra),
                surface.plane.distance,
                surface.plane.inclination,
                surface.plane.nodes,
                surface.scale,
                fitted.sum(),
                size * size,
                (surface.distance[1] > surface.distance[0])[fitted].sum(),
                np.median(surface.thickness[0][fitted]),
                surface.floored[0].sum(),
                (surface.warp > 0).sum(),
            )
            surfaces.append(surface)
    meta = {
        "surfaces": [
            {
                "cloud": vars(s.cloud),
                "population": s.population,
                "plane": vars(s.plane),
                "scale": s.scale,
            }
            for s in surfaces
        ],
        "neighbours": [NEIGHBOURS, WIDTH_NEIGHBOURS],
        "reach": REACH,
        "hosts": {
            name: {"ra": h.ra, "dec": h.dec, "distance_pc": h.distance}
            for name, h in HOSTS.items()
        },
        "floor": FLOOR,
        "layer": {"sigma_kpc": LAYER, "surfaces": sorted(LAYERED)},
        "warps": {
            "terms": [vars(w) for w in WARPS],
            "origin": WARP_ORIGIN,
            "blend": BLEND,
            "surfaces": sorted(WARPED),
        },
        "sources": sources,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    with part.open("wb") as handle:

        def grids(name: str) -> np.ndarray:
            return np.stack([getattr(s, name) for s in surfaces]).astype(np.float32)

        np.savez_compressed(
            handle,
            meta=np.array(json.dumps(meta)),
            share=grids("share"),
            distance=grids("distance"),
            thickness=grids("thickness"),
            reach=grids("reach"),
            warp=grids("warp"),
            floored=np.stack([s.floored for s in surfaces]),
        )
    part.replace(path)


def load(path: Path = FILE) -> dict[tuple[str, str], Surface]:
    """The surfaces that `build` wrote, by (cloud, population)."""
    with np.load(path) as data:
        meta = json.loads(str(data["meta"]))
        grids = [
            data[name]
            for name in ("share", "distance", "thickness", "reach", "warp", "floored")
        ]
    surfaces = {}
    for k, entry in enumerate(meta["surfaces"]):
        fields = entry["cloud"]
        cloud = Cloud(**(fields | {"centre": tuple(fields["centre"])}))
        surfaces[cloud.name, entry["population"]] = Surface(
            cloud,
            entry["population"],
            Plane(**entry["plane"]),
            *(g[k] for g in grids),
            entry["scale"],
        )
    return surfaces


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    build()
