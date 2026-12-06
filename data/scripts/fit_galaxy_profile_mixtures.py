"""Fit the Gaussian mixtures of the galaxy sprite's Sérsic profiles.

The sprite (`frontend/src/lib/scene/starfield/galaxy-sprite.ts`) draws each
profile as a sum of circular 2D Gaussians a_k N(0, v_k I), of unit half-light
radius and unit light. The fit is least squares on 2π r² I(r), the light per
log radius, over a log grid of r, with the weights summing to 1. It prints the
weights, the variances and the largest error of the enclosed light L(< r).

- The disc: an exponential (n = 1), DISC_COMPONENTS Gaussians of its own.
- The bulges: the Sérsic n of BULGE_N, BULGE_COMPONENTS Gaussians whose
  variances all the n share. The shader sums one set of Gaussians, with the
  weights of a bulge's n interpolated linearly in log n between two of
  BULGE_N. The script also prints the error of the interpolated weights
  half way between.

A one-off script. Run it from `data/`:

    uv run python -I scripts/fit_galaxy_profile_mixtures.py
"""

import numpy as np
from scipy.optimize import least_squares
from scipy.special import gamma, gammainc, gammaincinv

RADII = np.geomspace(1e-3, 12, 600)
DISC_COMPONENTS = 4
BULGE_COMPONENTS = 6
# Bulge Sérsic n: BULGE_STEPS per factor of 2 from 0.5, where the profile is
# one Gaussian.
BULGE_STEPS = 2
BULGE_N = tuple(0.5 * 2 ** (k / BULGE_STEPS) for k in range(9))
SEEDS = 40


def sersic(n: float) -> tuple[np.ndarray, np.ndarray]:
    """The surface brightness and the enclosed light of a Sérsic profile of
    unit half-light radius and unit light, on RADII."""
    b = gammaincinv(2 * n, 0.5)
    total = 2 * np.pi * n * gamma(2 * n) / b ** (2 * n)
    return np.exp(-b * RADII ** (1 / n)) / total, gammainc(2 * n, b * RADII ** (1 / n))


def profile(weights: np.ndarray, variances: np.ndarray) -> np.ndarray:
    return (
        weights
        / (2 * np.pi * variances)
        * np.exp(-(RADII[:, None] ** 2) / (2 * variances))
    ).sum(1)


def enclosed(weights: np.ndarray, variances: np.ndarray) -> np.ndarray:
    return (weights * (1 - np.exp(-(RADII[:, None] ** 2) / (2 * variances)))).sum(1)


def softmax(p: np.ndarray) -> np.ndarray:
    w = np.exp(p - p.max())
    return w / w.sum()


def fit(ns: tuple[float, ...], k: int) -> tuple[np.ndarray, np.ndarray]:
    """Weights (one row per n) and the shared variances of `k` Gaussians."""
    targets = [sersic(n)[0] for n in ns]

    def unpack(p: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        variances = np.exp(p[:k])
        weights = np.array(
            [softmax(p[k + j * k : k + (j + 1) * k]) for j in range(len(ns))]
        )
        return weights, variances

    def residual(p: np.ndarray) -> np.ndarray:
        weights, variances = unpack(p)
        return np.concatenate(
            [
                (profile(w, variances) - target) * RADII**2 * 2 * np.pi
                for w, target in zip(weights, targets, strict=True)
            ]
        )

    best = None
    for seed in range(SEEDS):
        rng = np.random.default_rng(seed)
        start = np.concatenate(
            [
                np.log(np.geomspace(1e-3, 30, k)) + rng.normal(0, 0.3, k),
                rng.normal(0, 1, k * len(ns)),
            ]
        )
        result = least_squares(residual, start, max_nfev=20000)
        if best is None or result.cost < best.cost:
            best = result
    assert best is not None
    weights, variances = unpack(best.x)
    order = np.argsort(variances)
    return weights[:, order], variances[order]


def report(name: str, ns: tuple[float, ...], k: int) -> None:
    weights, variances = fit(ns, k)
    print(f"{name}, {k} Gaussians")
    print("  variances", np.array2string(variances, precision=7, separator=", "))
    for n, w in zip(ns, weights, strict=True):
        error = np.abs(enclosed(w, variances) - sersic(n)[1]).max()
        print(
            f"  n {n:4.2f}: max |dL(<r)| {error:.4f}  weights",
            np.array2string(w, precision=6, separator=", "),
        )
    for j in range(len(ns) - 1):
        n = np.sqrt(ns[j] * ns[j + 1])
        w = (weights[j] + weights[j + 1]) / 2
        error = np.abs(enclosed(w, variances) - sersic(n)[1]).max()
        print(f"  n {n:4.2f}, interpolated: max |dL(<r)| {error:.4f}")


def main() -> None:
    report("disc", (1.0,), DISC_COMPONENTS)
    report("bulges", BULGE_N, BULGE_COMPONENTS)


if __name__ == "__main__":
    main()
