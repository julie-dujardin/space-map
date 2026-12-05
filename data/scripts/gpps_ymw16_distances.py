# /// script
# requires-python = ">=3.14,<3.15"
# dependencies = ["pygedm==3.3.0", "scipy", "setuptools<81"]
# ///
"""YMW16 DM distances of the FAST GPPS pulsars, for the star ingest.

pygedm stays out of the data package: it links libf2c and imports
pkg_resources (setuptools < 81). Run this in the fedora-toolbox-42 container,
which has f2c and f2c-devel, from the repo root:

    toolbox run -c fedora-toolbox-42 uv run --script data/scripts/gpps_ymw16_distances.py

It reads the GPPS page of the fast-gpps download and writes
`catalogues.GPPS_YMW16_FILE`: each pulsar's survey number, J name, DM, YMW16
distance in kpc (Galactic mode, as ATNF's DIST_DM) and the pygedm version. It first checks the
model against ATNF's DIST_DM of Galactic pulsars, and writes nothing when too
few agree. Some differ: DIST_DM is the YMW16 paper's (ref ymw17), from the
DMs of 2017.
"""

import csv
import sys
from importlib.metadata import version
from pathlib import Path

import astropy.units as u
from astropy.coordinates import SkyCoord
from scipy import integrate

# pygedm's YT2020 halo model, which it imports, calls `simps` (gone in scipy 1.14).
integrate.simps = lambda y, x: integrate.simpson(y, x=x)  # ty: ignore[unresolved-attribute]  # the shim adds it

import pygedm  # ty: ignore[unresolved-import]  # in the script's own venv

# The package's readers, from its source tree: its venv has no pygedm.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from space_map_data.extrasolar.pulsars import atnf, catalogues

TOLERANCE = 0.01
MIN_AGREEING = 0.9
# Every n-th ATNF pulsar with a position, a DM and a DIST_DM.
CHECK_EVERY = 20


def ymw16_kpc(ra: float, dec: float, dm: float) -> float:
    galactic = SkyCoord(ra * u.deg, dec * u.deg).galactic
    distance, _ = pygedm.dm_to_dist(galactic.l.deg, galactic.b.deg, dm, method="ymw16")
    return float(distance.to_value(u.kpc))


def check_atnf() -> None:
    """Fail when the model differs from ATNF's DIST_DM."""
    checked = [
        p
        for p in atnf.read_pulsars()
        if all(p.text(k) is not None for k in ("RAJ", "DECJ"))
        and all(p.number(k) is not None for k in ("DM", "DIST_DM"))
        and not any(a.startswith("EXGAL:") for a in p.associations)
    ][::CHECK_EVERY]
    off = []
    for pulsar in checked:
        found = ymw16_kpc(
            15 * atnf.sexagesimal(pulsar.text("RAJ") or ""),
            atnf.sexagesimal(pulsar.text("DECJ") or ""),
            pulsar.number("DM") or 0.0,
        )
        given = pulsar.number("DIST_DM") or 0.0
        if abs(found - given) > TOLERANCE * given:
            off.append(f"{pulsar.psrj} {found:.3f}/{given:.3f}")
    agreeing = len(checked) - len(off)
    print(
        f"ATNF check: {agreeing} of {len(checked)} Galactic pulsars within"
        f" {TOLERANCE:.0%} of DIST_DM; the others (kpc, ours/ATNF): {off}"
    )
    if agreeing < MIN_AGREEING * len(checked):
        sys.exit("YMW16 differs from ATNF's DIST_DM")


def main() -> None:
    check_atnf()
    pulsars = [p for p in catalogues.read_gpps() if p.dm is not None]
    out = catalogues.GPPS_YMW16_FILE
    out.parent.mkdir(parents=True, exist_ok=True)
    release = version("pygedm")
    with out.open("w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(catalogues.GPPS_YMW16_COLUMNS)
        for p in pulsars:
            assert p.dm is not None
            row = [p.number, p.name, p.dm, ymw16_kpc(p.ra, p.dec, p.dm), release]
            writer.writerow(row)
    print(f"{out}: {len(pulsars)} GPPS pulsars, pygedm {release}")


if __name__ == "__main__":
    main()
