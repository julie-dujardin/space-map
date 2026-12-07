"""The void galaxies of DESIVAST, the void catalogues of the DESI DR1 Bright
Galaxy Survey, as a galaxy source.

Rincon et al. 2025 (ApJ 982, 38) find the voids of a volume-limited sample of
the bright galaxies of DESI DR1 (M_r < −20, z < 0.24), in the north (NGC) and
south (SGC) galactic caps, with four algorithms. Only the VoidFinder voids
are read, as each V2 algorithm (REVOLVER, VIDE, ZOBOV) puts about half of the
sample or more in voids. A VoidFinder void is a union of empty spheres, its
HOLES. A galaxy of the sample inside the volume of the void search (GALZONE
of a V2 file, the same rows in each, OUT 0) gives `in_void`: true where a
hole holds it, else false.

The positions are comoving, in Mpc/h, on ICRS axes. A row's id is its DESI
TARGETID, so it claims that DESI row. Where the DESI index leaves that row
out, the row matches within RADIUS of its position at a redshift within
MAX_DZ (`centres.py`). Its redshift comes from its comoving distance: the
catalogue's flat ΛCDM has the Ωm of `cosmology.py`, 0.315.

Licence: CC BY 4.0, the licence of the DESI data (`galaxies` manifest).
"""

import logging
from itertools import chain
from pathlib import Path

import numpy as np
from scipy.spatial import KDTree

from space_map_data.constants.galaxies.cosmology import H0
from space_map_data.extrasolar.galaxies.cosmology import redshift_of_comoving
from space_map_data.extrasolar.galaxies.sources import centres, desi
from space_map_data.extrasolar.galaxies.sources.centres import Centres, Listed, Values
from space_map_data.extrasolar.galaxies.sources.surveys import FitsTable
from space_map_data.extrasolar.tables import DESIVAST
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

logger = logging.getLogger(__name__)

DIRECTORY = SOURCES_CATALOGUES_DIR / "galaxies" / "desivast"
CAPS = ("NGC", "SGC")
HOLES = "DESIVAST_BGS_VOLLIM_VoidFinder_{}.fits"
# The smallest V2 file of each cap. Its GALZONE lists the sample.
GALAXIES = "DESIVAST_BGS_VOLLIM_V2_ZOBOV_{}.fits"
# arcsec.
RADIUS = 1.5
MAX_DZ = 0.001


def in_holes(xyz: np.ndarray, holes: np.ndarray, radii: np.ndarray) -> np.ndarray:
    """Whether a sphere of `holes` and `radii` holds each point of `xyz`."""
    inside = np.zeros(len(xyz), bool)
    found = KDTree(xyz).query_ball_point(holes, radii)
    inside[np.fromiter(chain.from_iterable(found), np.int64)] = True
    return inside


def read(directory: Path = DIRECTORY) -> Listed:
    targets, xyz, voids = [], [], []
    for cap in CAPS:
        galaxies = FitsTable.open(directory / GALAXIES.format(cap), "GALZONE")
        holes = FitsTable.open(directory / HOLES.format(cap), "HOLES")
        every = slice(None)
        points = np.stack([galaxies.read(c, every) for c in "XYZ"], 1)
        inside = in_holes(
            points,
            np.stack([holes.read(c, every) for c in "XYZ"], 1),
            holes.read("RADIUS", every),
        )
        known = galaxies.read("OUT", every) == 0
        targets.append(galaxies.read("TARGET", every)[known])
        xyz.append(points[known])
        voids.append(inside[known])
        logger.info(
            "DESIVAST %s: of %d galaxies, %d outside the void search; %d of the"
            " rest in %d VoidFinder holes",
            cap,
            len(galaxies),
            int((~known).sum()),
            int(inside[known].sum()),
            len(holes),
        )
    found = np.concatenate(targets)
    x, y, z = np.concatenate(xyz).T
    # Mpc/h to the Mpc of H0.
    distance = np.sqrt(x**2 + y**2 + z**2) * 100 / H0
    return Listed(
        ids=found.astype(str).tolist(),
        ra=np.degrees(np.arctan2(y, x)) % 360,
        dec=np.degrees(np.arctan2(z, np.hypot(x, y))),
        values={"in_void": np.concatenate(voids)},
        z=redshift_of_comoving(distance),
        claim=(desi.SOURCE.catalogue, desi.SOURCE.release),
    )


def catalogue(found: Centres, directory: Path = DIRECTORY) -> Values:
    return Values(
        centres.source(DESIVAST), lambda: read(directory), found, RADIUS, MAX_DZ
    )
