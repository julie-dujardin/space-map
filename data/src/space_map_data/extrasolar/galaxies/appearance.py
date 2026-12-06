"""The rest-frame colour and V of a galaxy, and its eye colour.

The catalogues give the observed g and r (AB) and W1 (Vega). A galaxy far
away is seen redshifted, so the export K-corrects them to rest frame at the
redshift of the adopted distance. A client reddens and dims each galaxy again
by its redshift from the camera.

- Below z = 0.2 the rest g − r is the observed one less K_g − K_r of
  Chilingarian, Melchior & Zolotukhin 2010 (MNRAS 405, 1409; the polynomials
  of their `calc_kcor.py`, in z and the observed g − r).
- From z = 0.3 it comes from the 129 SEDs of the Brown et al. 2014 atlas: a
  table over z and the observed g − r (rms 0.13 to 0.16 mag, against a spread
  of 0.29). Between z = 0.2 and 0.3 it is a linear mix of the two, so it does
  not jump.
- An observed g − r outside the atlas's at that z, or a rest g − r outside
  the atlas's rest span, is unknown. Inside the atlas's rest span the
  polynomials hold; past it they grow without bound.
- K_W1, and K_g from z = 0.3, are tables over z and the rest g − r from the
  same SEDs, in `constants/galaxies/galaxy_light.json`
  (`scripts/generate_galaxy_light_tables.py`). K_g mixes as the rest g − r
  does. Past z = 1.5 the tables keep their last row.
- V comes from the galaxy's own K-corrected g and r, V = g + 0.045 −
  0.629 (g − r) (rms 0.03 mag over the atlas), else from W1 by the rest
  colour, V − W1 = 2.46 + 1.44 (g − r) (robust rms 0.38 mag).
- The eye colour of a rest g − r is a black body at its correlated colour
  temperature: 1e4 / CCT = 1.03014 + 1.23031 x + 0.12141 x² for
  −0.1 ≤ x ≤ 1.0 (55 K robust scatter over 139 SEDs of the Brown and
  Kinney-Calzetti atlases).

Evidence: space-map-cache/galaxies-3d/reports/appearance.md.
"""

import json
from functools import cache
from importlib.resources import files

import numpy as np
from numpy.typing import ArrayLike

# Chilingarian et al. 2010: K = Σ c[i][j] z^i (g − r)^j for SDSS g and r.
K_G_CHILINGARIAN = (
    (0, 0, 0, 0),
    (-2.45204, 4.10188, 10.5258, -13.5889),
    (56.7969, -140.913, 144.572, 57.2155),
    (-466.949, 222.789, -917.46, -78.0591),
    (2906.77, 1500.8, 1689.97, 30.889),
    (-10453.7, -4419.56, -1011.01, 0),
    (17568, 3236.68, 0, 0),
    (-10820.7, 0, 0, 0),
)
K_R_CHILINGARIAN = (
    (0, 0, 0, 0),
    (1.83285, -2.71446, 4.97336, -3.66864),
    (-19.7595, 10.5033, 18.8196, 6.07785),
    (33.6059, -120.713, -49.299, 0),
    (144.371, 216.453, 0, 0),
    (-295.39, 0, 0, 0),
)
# The redshifts where the atlas tables take over from the polynomials.
ATLAS_BLEND_Z = (0.2, 0.3)
# V − W1 (Vega) = a + b (g − r)_rest, and V = g + c + d (g − r)_rest.
V_W1 = (2.46, 1.44)
V_G = (0.045, -0.629)
# 1e4 / CCT in the rest g − r, and the span the fit holds.
INV_CCT = (1.03014, 1.23031, 0.12141)
CCT_GR_RANGE = (-0.1, 1.0)


@cache
def _table() -> dict:
    path = files("space_map_data.constants.galaxies").joinpath("galaxy_light.json")
    table = json.loads(path.read_text(encoding="UTF-8"))
    return {
        key: np.asarray(value, float) if isinstance(value, list) else value
        for key, value in table.items()
    }


def _polynomial(table: tuple, z: np.ndarray, colour: np.ndarray) -> np.ndarray:
    c = np.asarray(table)
    zp = z[..., None] ** np.arange(c.shape[0])
    cp = colour[..., None] ** np.arange(c.shape[1])
    return np.einsum("...i,ij,...j->...", zp, c, cp)


def _grid(name: str, z: ArrayLike, x: ArrayLike, axis: str) -> np.ndarray:
    """A table at (z, x): linear in both, the edge value past either span, NaN
    where z or x is NaN."""
    t = _table()
    z, x = np.asarray(z, float), np.asarray(x, float)
    zs, values = t["z"], t[name]
    first, last, count = t[axis]
    count = int(count)
    known = np.isfinite(z) & np.isfinite(x)
    zi = np.interp(np.where(known, z, 0.0), zs, np.arange(len(zs)))
    xi = np.clip(
        (np.where(known, x, first) - first) / (last - first) * (count - 1), 0, count - 1
    )
    z0 = np.minimum(zi.astype(int), len(zs) - 2)
    x0 = np.minimum(xi.astype(int), count - 2)
    tz, tx = zi - z0, xi - x0
    value = (1 - tz) * ((1 - tx) * values[z0, x0] + tx * values[z0, x0 + 1]) + tz * (
        (1 - tx) * values[z0 + 1, x0] + tx * values[z0 + 1, x0 + 1]
    )
    return np.where(known, value, np.nan)


def _atlas_share(z: np.ndarray) -> np.ndarray:
    """The weight of the atlas tables against the Chilingarian polynomials."""
    first, last = ATLAS_BLEND_Z
    return np.clip((z - first) / (last - first), 0.0, 1.0)


def _chilingarian(table: tuple, z: np.ndarray, observed: np.ndarray) -> np.ndarray:
    """A polynomial at z, held at the blend's end, where it has no weight."""
    return _polynomial(table, np.minimum(z, ATLAS_BLEND_Z[1]), observed)


def rest_colour(observed: ArrayLike, z: ArrayLike) -> np.ndarray:
    """The rest g − r of an observed g − r at redshift z; NaN outside the
    atlas's observed g − r at z or its rest span."""
    observed, z = np.broadcast_arrays(np.asarray(observed, float), np.asarray(z, float))
    t = _table()
    low = np.interp(z, t["z"], t["observed_span"][:, 0])
    high = np.interp(z, t["z"], t["observed_span"][:, 1])
    observed = np.where((observed >= low) & (observed <= high), observed, np.nan)
    shift = _chilingarian(K_G_CHILINGARIAN, z, observed) - _chilingarian(
        K_R_CHILINGARIAN, z, observed
    )
    share = _atlas_share(z)
    rest = (1 - share) * (observed - shift) + share * _grid(
        "rest_gr", z, observed, "observed_gr"
    )
    first, last, _ = t["gr"]
    return np.where((rest >= first) & (rest <= last), rest, np.nan)


def k_g(rest: ArrayLike, observed: ArrayLike, z: ArrayLike) -> np.ndarray:
    """K_g of a galaxy of this rest and observed g − r at redshift z."""
    rest, observed, z = np.broadcast_arrays(
        np.asarray(rest, float), np.asarray(observed, float), np.asarray(z, float)
    )
    share = _atlas_share(z)
    return (1 - share) * _chilingarian(K_G_CHILINGARIAN, z, observed) + share * _grid(
        "k_g", z, rest, "gr"
    )


def k_w1(rest: ArrayLike, z: ArrayLike) -> np.ndarray:
    """K_W1 of a galaxy of this rest g − r at redshift z."""
    return _grid("k_w1", z, rest, "gr")


def typical_rest_colour() -> float:
    """The median rest g − r of the atlas: the colour of a galaxy with none."""
    return float(_table()["typical_rest_gr"])


def v_from_w1(w1: ArrayLike, rest: ArrayLike) -> np.ndarray:
    """Rest-frame V of a rest-frame W1."""
    return np.asarray(w1, float) + V_W1[0] + V_W1[1] * np.asarray(rest, float)


def v_from_g(g: ArrayLike, rest: ArrayLike) -> np.ndarray:
    """Rest-frame V of a rest-frame g."""
    return np.asarray(g, float) + V_G[0] + V_G[1] * np.asarray(rest, float)


def cct_of_rest_colour(rest: ArrayLike) -> np.ndarray:
    """Correlated colour temperature (K) of a rest g − r, its span's edge outside it."""
    x = np.clip(np.asarray(rest, float), *CCT_GR_RANGE)
    return 1e4 / (INV_CCT[0] + INV_CCT[1] * x + INV_CCT[2] * x**2)
