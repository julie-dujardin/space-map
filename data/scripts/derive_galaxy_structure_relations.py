"""Derive the structure relations by broad type of the level-1 galaxy sprite.

Each relation is a median with its 16th and 84th percentiles. The catalogues
are the VizieR tables that the manifest `galaxy-structure` downloads:

- Disc thickness: h / z0 of the edge-on discs of Bizyaev et al. 2014 (ApJ
  787, 24; J/ApJ/787/24 table 4), r band, by the catalogue's own type (SA,
  SB, SC, SD, IR). `extrasolar/galaxies/structure.py` takes these.
- Bulge: the 3.6 µm decompositions of Salo et al. 2015 (ApJS 219, 4;
  J/ApJS/219/4 table 7), in the models of the highest quality flag (5), by
  the mean T of Buta et al. 2015 (ApJS 217, 32; J/ApJS/217/32), matched by
  name. Each galaxy's B/T, n and Re / h are those that the ingest reads
  (`galaxies/sources/salo.py`). B/T counts every model, n and Re / h the
  models with a bulge and a disc, where the export takes both
  (`structure.fitted_index`, a radius over 0). `structure.py` takes all three.

The broad types are those of `extrasolar/galaxies/brightness.py`: E T ≤ −4,
S0 −3 to 0, Sab 1 and 2, Sbc 3 and 4, Scd 5 to 7, Im 8 to 10.

A one-off script. Run it from `data/`:

    uv run python -I scripts/derive_galaxy_structure_relations.py \
        <downloads>/sources/catalogues/galaxy-structure
"""

import argparse
import re
from pathlib import Path

import numpy as np

from space_map_data.extrasolar.galaxies.sources.salo import fits, vizier_rows
from space_map_data.extrasolar.galaxies.structure import fitted_index

BROAD_T = {
    "E": (-9, -4),
    "S0": (-3, 0),
    "Sab": (1, 2),
    "Sbc": (3, 4),
    "Scd": (5, 7),
    "Im": (8, 10),
}
SALO_QUALITY = 5


def number(text: str) -> float:
    try:
        return float(text)
    except ValueError:
        return np.nan


def plain_name(name: str) -> str:
    """A galaxy name with no spaces and no leading zeros: `NGC0024` and `NGC 24`
    are `NGC24`."""
    return re.sub(r"\d+", lambda m: str(int(m.group())), name.replace(" ", ""))


def stats(values: np.ndarray) -> str:
    values = values[np.isfinite(values)]
    if not values.size:
        return "n      0"
    low, median, high = np.percentile(values, [16, 50, 84])
    return f"n {values.size:6d}  median {median:6.3f}  p16 {low:6.3f}  p84 {high:6.3f}"


def broad(t: np.ndarray) -> dict[str, np.ndarray]:
    """A mask of the rows of each broad type, T rounded half up."""
    whole = np.floor(t + 0.5)
    return {name: (whole >= lo) & (whole <= hi) for name, (lo, hi) in BROAD_T.items()}


def bizyaev(root: Path) -> None:
    print("# Bizyaev 2014 table 4, r band: h / z0 (z0 the sech² height), by its type")
    rows = [
        r
        for r in vizier_rows(
            root / "bizyaev-2014/table4.tsv", ["Band", "h", "z0", "Type"]
        )
        if r[0] == "r"
    ]
    kind = np.array([r[3] for r in rows])
    ratio = np.array([number(r[1]) / number(r[2]) for r in rows])
    for name, pick in {
        "SA": kind == "SA",
        "SB": kind == "SB",
        "SC+SD": (kind == "SC") | (kind == "SD"),
        "IR": kind == "IR",
        "all": np.ones(kind.size, bool),
    }.items():
        print(f"{name:6s} h/z0  {stats(ratio[pick])}")


def salo(root: Path) -> None:
    print(f"\n# Salo 2015 table 7, 3.6 µm, Q = {SALO_QUALITY}: bulge x Buta 2015 T")
    types = {
        plain_name(r[0]): number(r[1])
        for r in vizier_rows(root / "buta-2015/cvrhs.tsv", ["Name", "<T>"])
    }
    found = {
        plain_name(name): fit
        for name, fit in fits(root / "salo-2015/table7.tsv").items()
        if fit.quality == SALO_QUALITY
    }
    shaped = [k for k, f in found.items() if fitted_index(f.index) and f.ratio > 0]
    names = [k for k in shaped if k in types]
    print(f"bulge and disc: {len(shaped)}, with a Buta type: {len(names)}")
    t = np.array([types[k] for k in names])
    n = np.array([found[k].index for k in names])
    size = np.array([found[k].ratio for k in names])
    for name, pick in broad(t).items():
        print(f"{name:4s} n      {stats(n[pick])}")
        print(f"{name:4s} Re/h   {stats(size[pick])}")
    print(f"all  n      {stats(n)}")
    print(f"all  Re/h   {stats(size)}")
    typed = [k for k in found if k in types]
    print(f"\nB/T, every model: {len(found)}, with a Buta type: {len(typed)}")
    t = np.array([types[k] for k in typed])
    share = np.array([found[k].share for k in typed])
    for name, pick in [*broad(t).items(), ("all", np.ones(t.size, bool))]:
        none = np.mean(share[pick] == 0)
        print(f"{name:4s} B/T    {stats(share[pick])}  no bulge {none:.2f}")
    alone = [
        k
        for k, f in found.items()
        if np.isfinite(f.index) and np.isnan(f.ratio) and k in types
    ]
    t = np.array([types[k] for k in alone])
    n = np.array([found[k].index for k in alone])
    for name, pick in broad(t).items():
        if pick.any():
            print(f"{name:4s} n, a bulge with no disc  {stats(n[pick])}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("root", type=Path, help="the galaxy-structure download")
    root = parser.parse_args().root
    bizyaev(root)
    salo(root)


if __name__ == "__main__":
    main()
