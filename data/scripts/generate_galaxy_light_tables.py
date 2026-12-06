"""Generate the galaxy colour and K-correction tables from measured spectra.

The spectra are the 129 galaxy SEDs of the Brown et al. 2014 atlas (ApJS 212,
18), as the manifest `galaxy-structure` downloads them (`brown-2014`). Each SED
is redshifted (f_λ / (1 + z) at λ (1 + z)), so a magnitude at z less the one at
z = 0 is the K-correction of Hogg et al. 2002. The bands are SDSS g and r (AB),
Bessell V and WISE W1 (Vega: AB − Vega 2.699 for W1, Jarrett et al. 2011, and
−0.02 for V, Blanton & Roweis 2007). The filter curves are those of the SVO
filter profile service (`SLOAN_SDSS.g.dat`, `SLOAN_SDSS.r.dat`,
`Generic_Bessell.V.dat`, `WISE_WISE.W1.dat`, from
https://svo2.cab.inta-csic.es/theory/fps/getdata.php?format=ascii&id=<id>). The
eye colour is the CIE 1931 2° observer, and the colour temperature is McCamy's
CCT of its chromaticity.

At each redshift of a grid, a robust local linear fit over the atlas (a
Gaussian kernel of 0.1 mag in g − r, then Tukey weights on the residuals)
gives each quantity on a grid of g − r. The fit is local because past
z ≈ 0.5 the blue end turns bluer while the red end reddens. Past the atlas's
span of rest g − r (2nd to 98th percentile) a quantity keeps its edge value.
The rest g − r over the observed one keeps its edge value past the 2nd to
98th percentile of the observed g − r at that z, stays in the rest span and
never falls as the observed g − r grows. Emits:

- `constants/galaxies/galaxy_light.json`, for the export
  (`extrasolar/galaxies/appearance.py`): at each `z`, K_g and K_W1 on the rest
  g − r grid `gr` ([first, last, count]), the rest g − r on the observed
  g − r grid `observed_gr`, and `observed_span`, the least and greatest
  observed g − r of the atlas. `typical_rest_gr` is the atlas's median.
- `frontend/src/lib/scene/starfield/galaxy-light.json`, for the client
  (`galaxy-light.ts`): the light of a galaxy seen from a camera at comoving
  distance `dc_mpc` ([first, last, count]; redshift `z`), on a grid of rest
  g − r (`gr`). `inv_cct` is 1e4 / CCT and `k_v` is K_V, row by row of
  distance. At z = 0 `inv_cct` is the fit of `extrasolar/galaxies/appearance.py`.
  `typical_rest_gr` is the export's.

A one-off generator. Run it from `data/` with colour-science beside the
project:

    uv run --with colour-science python scripts/generate_galaxy_light_tables.py \
        --seds <downloads>/sources/catalogues/galaxy-structure/brown-2014 \
        --filters <dir of the four filter files>
"""

import argparse
import glob
import json
from pathlib import Path

import colour  # ty: ignore[unresolved-import]  # beside the project: uv run --with colour-science
import numpy as np
from astropy.io import fits

from space_map_data.extrasolar.galaxies import cosmology
from space_map_data.extrasolar.galaxies.appearance import cct_of_rest_colour

REPO = Path(__file__).resolve().parents[2]
EXPORT_JSON = REPO / "data/src/space_map_data/constants/galaxies/galaxy_light.json"
CLIENT_JSON = REPO / "frontend/src/lib/scene/starfield/galaxy-light.json"
# Å/s.
C = 2.99792458e18
AB_MINUS_VEGA = {"V": -0.02, "W1": 2.699}
BANDS = {
    "g": "SLOAN_SDSS.g",
    "r": "SLOAN_SDSS.r",
    "V": "Generic_Bessell.V",
    "W1": "WISE_WISE.W1",
}
# The redshifts of the fits. Past 1.5 the bands leave the atlas's ultraviolet.
Z_STEP = 0.025
Z_MAX = 1.5
# Mag of g − r.
BANDWIDTH = 0.1
# The export grids: rest and observed g − r.
REST_STEP = 0.025
OBSERVED_GR = (-0.4, 2.2, 53)
# The client grid.
GR_LO, GR_HI, GR_STEPS = -0.1, 1.0, 45
DC_STEPS = 64


def _filters(directory: Path) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    curves = {}
    for band, name in BANDS.items():
        data = np.loadtxt(directory / f"{name}.dat")
        curves[band] = (data[:, 0], data[:, 1])
    return curves


def _magnitude(wl, flux, curve, band: str) -> float:
    """Photon-counting AB magnitude of f_λ, less AB − Vega for a Vega band."""
    tw, tr = curve
    f = np.interp(tw, wl, flux, left=np.nan, right=np.nan)
    if np.isnan(f).any():
        return np.nan
    fnu = f * tw**2 / C
    ab = (
        -2.5 * np.log10(np.trapezoid(fnu * tr / tw, tw) / np.trapezoid(tr / tw, tw))
        - 48.6
    )
    return ab - AB_MINUS_VEGA.get(band, 0.0)


def _cct(wl, flux) -> float:
    cmfs = colour.MSDS_CMFS["CIE 1931 2 Degree Standard Observer"]
    f = np.interp(cmfs.wavelengths * 10.0, wl, flux, left=np.nan, right=np.nan)
    if np.isnan(f).any():
        return np.nan
    xyz = np.array(
        [np.trapezoid(f * cmfs.values[:, k], cmfs.wavelengths) for k in range(3)]
    )
    return float(colour.xy_to_CCT(xyz[:2] / xyz.sum(), method="McCamy 1992"))


def _measure(seds, curves, zs) -> dict[str, np.ndarray]:
    """Each quantity, shape (templates, redshifts)."""
    out = {key: np.full((len(seds), len(zs)), np.nan) for key in (*BANDS, "cct")}
    for i, (wl, flux) in enumerate(seds):
        for j, z in enumerate(zs):
            w, f = wl * (1 + z), flux / (1 + z)
            for band, curve in curves.items():
                out[band][i, j] = _magnitude(w, f, curve, band)
            out["cct"][i, j] = _cct(w, f)
    return out


def _smooth(x: np.ndarray, y: np.ndarray, grid: np.ndarray) -> np.ndarray:
    """A robust local linear fit of y on x at each grid point."""
    keep = np.isfinite(x) & np.isfinite(y)
    x, y = x[keep], y[keep]
    robust = np.ones(len(x))
    for _ in range(3):
        fitted = _local_linear(x, y, robust, x)
        residual = y - fitted
        scale = 6 * np.median(np.abs(residual))
        if scale == 0:
            break
        robust = np.clip(1 - (residual / scale) ** 2, 0, None) ** 2
    return _local_linear(x, y, robust, grid)


def _local_linear(x, y, robust, at) -> np.ndarray:
    out = np.empty(len(at))
    for i, x0 in enumerate(at):
        w = robust * np.exp(-0.5 * ((x - x0) / BANDWIDTH) ** 2)
        mx = np.sum(w * x) / np.sum(w)
        my = np.sum(w * y) / np.sum(w)
        slope = np.sum(w * (x - mx) * (y - my)) / np.sum(w * (x - mx) ** 2)
        out[i] = my + slope * (x0 - mx)
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--seds", type=Path, required=True)
    parser.add_argument("--filters", type=Path, required=True)
    args = parser.parse_args()

    seds = []
    for path in sorted(glob.glob(str(args.seds / "*_spec.fits"))):
        data = fits.open(path)[1].data
        seds.append(
            (np.array(data["WAVELENGTH"], float), np.array(data["FLUX"], float))
        )
    zs = np.round(np.arange(0.0, Z_MAX + Z_STEP / 2, Z_STEP), 6)
    m = _measure(seds, _filters(args.filters), zs)
    rest = m["g"][:, 0] - m["r"][:, 0]
    lo, hi = np.round(np.nanpercentile(rest, [2, 98]) / REST_STEP) * REST_STEP
    rest_grid = np.linspace(lo, hi, round((hi - lo) / REST_STEP) + 1)
    observed_grid = np.linspace(*OBSERVED_GR)

    def over_rest(values: np.ndarray) -> np.ndarray:
        return np.array(
            [_smooth(rest, values[:, j], rest_grid) for j in range(len(zs))]
        )

    observed = m["g"] - m["r"]

    def rest_of_observed(j: int) -> np.ndarray:
        held = np.clip(observed_grid, *np.nanpercentile(observed[:, j], [2, 98]))
        values = np.clip(_smooth(observed[:, j], rest, held), lo, hi)
        return np.maximum.accumulate(values)

    tables = {
        "k_g": over_rest(m["g"] - m["g"][:, :1]),
        "k_w1": over_rest(m["W1"] - m["W1"][:, :1]),
        "rest_gr": np.array([rest_of_observed(j) for j in range(len(zs))]),
    }
    typical = round(float(np.nanmedian(rest)), 3)
    EXPORT_JSON.write_text(
        json.dumps(
            {
                "templates": len(seds),
                "typical_rest_gr": typical,
                "z": zs.tolist(),
                "gr": [float(lo), float(hi), len(rest_grid)],
                "observed_gr": list(OBSERVED_GR),
                "observed_span": np.round(
                    [np.nanmin(observed, axis=0), np.nanmax(observed, axis=0)], 4
                ).T.tolist(),
                **{key: np.round(value, 4).tolist() for key, value in tables.items()},
            },
            indent=1,
        )
        + "\n"
    )

    shift = over_rest(1e4 / m["cct"] - 1e4 / m["cct"][:, :1])
    k_v = over_rest(m["V"] - m["V"][:, :1])
    gr = np.linspace(GR_LO, GR_HI, GR_STEPS)
    dc = np.linspace(0.0, float(cosmology.comoving(Z_MAX)), DC_STEPS)
    z = np.minimum(cosmology.redshift_of_comoving(dc), Z_MAX)
    # Bilinear on the z grid and the rest grid, the edge value past the atlas.
    j = np.minimum((z / Z_STEP).astype(int), len(zs) - 2)
    t = ((z - zs[j]) / Z_STEP)[:, None]

    def at(table: np.ndarray) -> np.ndarray:
        rows = (1 - t) * table[j] + t * table[j + 1]
        return np.array([np.interp(gr, rest_grid, row) for row in rows])

    inv_cct = 1e4 / cct_of_rest_colour(gr)[None, :] + at(shift)
    CLIENT_JSON.write_text(
        json.dumps(
            {
                "typical_rest_gr": typical,
                "gr": [GR_LO, GR_HI, GR_STEPS],
                "dc_mpc": [0.0, round(float(dc[-1]), 3), DC_STEPS],
                "z": np.round(z, 5).tolist(),
                "inv_cct": np.round(inv_cct, 5).ravel().tolist(),
                "k_v": np.round(at(k_v), 4).ravel().tolist(),
            }
        )
        + "\n"
    )
    print(f"{len(seds)} templates, rest g − r {lo:.2f} to {hi:.2f}")


if __name__ == "__main__":
    main()
