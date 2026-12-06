"""Fit 3D Gaussians to a source's geometry.

A source gives weighted samples: voxels or points with their light in each band,
or points spread evenly over a surface. Each sample stands for a box-shaped cell.

The fit splits the samples top-down by their light summed over the bands. It always
splits the group with the largest light times variance along its longest axis, at
its mean, across that axis, until the budget is reached. Each final group becomes
one Gaussian with the group's weighted mean, its weighted covariance plus the
variance of one cell, and its share of the light in each band. Bright, large groups
get the most Gaussians, so filaments and shells keep their form where the light is.

For a smooth source (a surface or a model), the fit also widens each Gaussian across
the cut faces its group fills. The weighted covariance gives a uniform group of
width L the variance L^2/12, so two neighbours fill only about 45% of their shared
face, and a cut through the whole nebula shows as a dark line. Voxel data keeps the
plain covariance, because there the widening blurs fine structure.
"""

import heapq
import logging

import numpy as np

logger = logging.getLogger(__name__)

# Variance factor along the normal of a cut face that a group fills on both sides.
# At 2.5 the light on a shared face is about 0.93 of the light at the centres.
FACE_WIDENING = 2.5


def _widening(
    points: np.ndarray,
    light: np.ndarray,
    cov: np.ndarray,
    faces: tuple,
    cell: np.ndarray,
) -> np.ndarray:
    """Covariance to add to a group across its cut faces. Each face is (normal into
    the group, offset). A face adds half of the extra variance in proportion to how
    densely the group's light fills it, against a uniform spread of the group."""
    extra = np.zeros((3, 3))
    for normal, offset in faces:
        var = normal @ cov @ normal
        if var <= 0:
            continue
        sigma = np.sqrt(var)
        slab = max(np.sqrt(normal**2 @ cell**2), sigma / 4)
        near = light[points @ normal - offset < slab].sum() / slab
        filled = min(1.0, near * sigma * np.sqrt(12) / light.sum())
        extra += (FACE_WIDENING - 1) / 2 * filled * var * np.outer(normal, normal)
    return extra


def fit_gaussians(
    points: np.ndarray,
    weights: np.ndarray,
    cell: np.ndarray,
    budget: int,
    smooth: bool = False,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return the centres (k x 3), covariances (k x 3 x 3) and shares (k x B) of at
    most `budget` Gaussians. `weights` is N x B, the light of each sample in each
    band in one unit. Each band's shares sum to 1, or are 0 where the band has no
    light. `cell` is the side of one sample's cell along each axis. `smooth` widens
    the Gaussians across the cut faces their groups fill."""
    light = weights.sum(axis=1)
    keep = light > 0
    if not keep.any():
        raise ValueError("no samples with light")
    if not keep.all():
        logger.debug("%d samples without light left out", (~keep).sum())
    points = points[keep].astype(np.float64)
    weights, light = weights[keep].astype(np.float64), light[keep].astype(np.float64)
    totals = weights.sum(axis=0)
    cell = np.asarray(cell, dtype=np.float64)

    def group(idx: np.ndarray) -> tuple[float, np.ndarray, np.ndarray, np.ndarray]:
        w, p = light[idx], points[idx]
        mass = w.sum()
        mean = w @ p / mass
        d = p - mean
        cov = (d * w[:, None]).T @ d / mass
        values, vectors = np.linalg.eigh(cov)
        priority = mass * values[-1] if values[-1] > 0 else -1.0
        return priority, mean, cov, vectors[:, -1]

    def entry(idx: np.ndarray, serial: int, faces: tuple) -> tuple:
        priority, mean, _, axis = group(idx)
        # The serial breaks ties, so the heap never compares arrays.
        return -priority, serial, idx, faces, mean, axis

    heap = [entry(np.arange(len(points)), 0, ())]
    serial, done = 1, []
    while heap and len(heap) + len(done) < budget:
        neg, _, idx, faces, mean, axis = heapq.heappop(heap)
        if neg >= 0:
            done.append((idx, faces))
            continue
        offset = axis @ mean
        side = points[idx] @ axis > offset
        if side.all() or not side.any():
            done.append((idx, faces))
            continue
        for part, sign in ((idx[side], 1.0), (idx[~side], -1.0)):
            face = (sign * axis, sign * offset)
            heapq.heappush(heap, entry(part, serial, (*faces, face)))
            serial += 1
    groups = done + [e[2:4] for e in heap]
    centres = np.empty((len(groups), 3))
    covs = np.empty((len(groups), 3, 3))
    shares = np.zeros((len(groups), weights.shape[1]))
    lit = totals > 0
    for k, (idx, faces) in enumerate(groups):
        _, centres[k], covs[k], _ = group(idx)
        if smooth:
            covs[k] += _widening(points[idx], light[idx], covs[k], faces, cell)
        shares[k, lit] = weights[idx][:, lit].sum(axis=0) / totals[lit]
    covs += np.diag(cell**2 / 12.0)
    return centres, covs, shares


def sample_surface(
    vertices: np.ndarray, triangles: np.ndarray, count: int, seed: int = 0
) -> tuple[np.ndarray, float]:
    """Spread `count` points evenly by area over a triangle mesh. Return them and
    their mean spacing."""
    a, b, c = (vertices[triangles[:, k]] for k in range(3))
    area = 0.5 * np.linalg.norm(np.cross(b - a, c - a), axis=1)
    if not area.sum() > 0:
        raise ValueError("the mesh has no area")
    rng = np.random.default_rng(seed)
    tri = rng.choice(len(area), size=count, p=area / area.sum())
    u, v = rng.random(count), rng.random(count)
    flip = u + v > 1
    u[flip], v[flip] = 1 - u[flip], 1 - v[flip]
    points = a[tri] + u[:, None] * (b - a)[tri] + v[:, None] * (c - a)[tri]
    return points, float(np.sqrt(area.sum() / count))
