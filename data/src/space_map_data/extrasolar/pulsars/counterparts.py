"""The object of the run that a pulsar is, found by position.

A pulsar whose SIMBAD object has a Gaia id needs no search: that link wins.
Another pulsar looks around its position at the Gaia epoch, carried there by
its timing proper motion, within N_SIGMA of the combined errors:
1. a row of the SIMBAD pass of a neutron-star type with no Gaia row is the
   pulsar itself, under another SIMBAD object than its name's (RX J0720.4-3125
   for PSR J0720-3125). The pulsar claims its oid. A row that the names of a
   pulsar give it is that pulsar's, as in a globular cluster;
2. else, for a pulsar with a timing proper motion, a Gaia row is its
   counterpart. The pulsar claims its DR4 id.
Two candidates of a step mean none, and step 2 is then not tried. A candidate
that two pulsars find is neither's. Only a
pulsar with an error of at most MAX_ERROR searches. Gaia holds so many stars
in the plane and in globular clusters that a circle of 1″ there often holds a
chance one, so step 2 also needs the Gaia stars around the pulsar to put
fewer than MAX_CHANCE chance stars in its circle. A pulsar without a proper
motion can have moved by more than its error since its epoch.
"""

import logging
from collections import Counter
from typing import Protocol

import numpy as np
import pyarrow as pa
from scipy.spatial import KDTree

from space_map_data.constants.stars.families import OTYPE_FAMILIES, PARENTS
from space_map_data.extrasolar import sky
from space_map_data.extrasolar.sources.gaia import GAIA_DR4
from space_map_data.extrasolar.sources.simbad import SIMBAD

logger = logging.getLogger(__name__)

N_SIGMA = 3.0
# Arcsec.
MAX_ERROR = 1.0
# Arcsec, the floor of a candidate's error: the tie of a timing position to
# Gaia's frame. Gaia's own errors are below it.
MIN_ERROR = 0.02
# The expected count of chance Gaia stars in a pulsar's circle.
MAX_CHANCE = 0.01
# Arcsec, the largest SIMBAD error that the search reaches.
MAX_CANDIDATE_ERROR = 5.0
NEUTRON_STAR = "neutron-star"

type Claim = tuple[str, str, str]


class Objects(Protocol):
    """What the search reads of an `IngestRun`."""

    def objects(self, region: int) -> pa.Table: ...

    def pass_rows(
        self, keys: np.ndarray, columns: list[str]
    ) -> dict[str, pa.Table]: ...


def _families(family: str) -> set[str]:
    found = {family}
    for parent in PARENTS.get(family, ()):
        found |= _families(parent)
    return found


# The SIMBAD types of a neutron star, from the family rules.
NEUTRON_STAR_OTYPES = frozenset(
    otype
    for otype, families in OTYPE_FAMILIES.items()
    if any(NEUTRON_STAR in _families(family) for family in families)
)


def _unit(ra: np.ndarray, dec: np.ndarray) -> np.ndarray:
    ra, dec = np.radians(ra), np.radians(dec)
    return np.column_stack(
        [np.cos(dec) * np.cos(ra), np.cos(dec) * np.sin(ra), np.sin(dec)]
    )


def _chord(arcsec: np.ndarray) -> np.ndarray:
    return 2 * np.sin(np.radians(arcsec / 3600) / 2)


def _nearby(
    run: Objects, ra: np.ndarray, dec: np.ndarray, radius: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The objects within `radius` (arcsec) of each position: row, key and
    separation in arcsec of each pair."""
    regions = sky.region_of(sky.cells(ra, dec))
    rows_of: dict[int, list[int]] = {}
    for row, region in enumerate(regions.tolist()):
        for near in (region, *sky.neighbour_regions(region)):
            rows_of.setdefault(near, []).append(row)
    found_rows, found_keys, found_sep = [], [], []
    for region in sorted(rows_of):
        objects = run.objects(region)
        if not objects.num_rows:
            continue
        points = _unit(objects["ra"].to_numpy(), objects["dec"].to_numpy())
        rows = np.array(rows_of[region])
        here = _unit(ra[rows], dec[rows])
        hits = KDTree(points).query_ball_point(here, _chord(radius[rows]))
        keys = objects["key"].to_numpy()
        for row, at, hit in zip(rows, here, hits):
            if not hit:
                continue
            hit = np.asarray(hit)
            cosine = np.clip(points[hit] @ at, -1, 1)
            found_rows.append(np.full(hit.size, row))
            found_keys.append(keys[hit])
            found_sep.append(np.degrees(np.arccos(cosine)) * 3600)
    if not found_rows:
        empty = np.zeros(0, np.int64)
        return empty, empty, np.zeros(0)
    return (
        np.concatenate(found_rows),
        np.concatenate(found_keys),
        np.concatenate(found_sep),
    )


def _first(table: pa.Table | None, columns: list[str]) -> dict[int, tuple]:
    """The values of `columns` of the first row of each key."""
    if table is None:
        return {}
    found: dict[int, tuple] = {}
    values = [table[name].to_pylist() for name in columns]
    for key, *row in zip(table["key"].to_pylist(), *values):
        found.setdefault(key, tuple(row))
    return found


def counterparts(
    run: Objects,
    ra: np.ndarray,
    dec: np.ndarray,
    error: np.ndarray,
    known: np.ndarray,
    moving: np.ndarray,
    named: frozenset[str],
) -> list[Claim | None]:
    """The claim of the object that each pulsar is or shows as, or None.
    Positions at the Gaia epoch in deg, errors in arcsec (NaN: no search).
    A `known` pulsar has its SIMBAD row already, so it skips step 1; only a
    `moving` one, with a proper motion, tries step 2. `named` holds the oids
    that the names of the pulsars give them, which step 1 skips."""
    claims: list[Claim | None] = [None] * ra.size
    searched = np.flatnonzero(np.isfinite(error) & (error <= MAX_ERROR))
    if not searched.size:
        return claims
    radius = N_SIGMA * np.hypot(error[searched], MAX_CANDIDATE_ERROR)
    rows, keys, separation = _nearby(run, ra[searched], dec[searched], radius)
    rows = searched[rows]
    found = run.pass_rows(np.unique(keys), ["simbad_otype", "match_error"])
    gaia = _first(found.get(GAIA_DR4.name), ["catalogue_id"])
    simbad = _first(
        found.get(SIMBAD.name), ["catalogue_id", "simbad_otype", "match_error"]
    )
    by_row: dict[int, list[tuple[int, float]]] = {}
    for row, key, sep in zip(rows.tolist(), keys.tolist(), separation.tolist()):
        by_row.setdefault(row, []).append((key, sep))
    radius_of = dict(zip(searched.tolist(), radius.tolist()))
    steps = {
        "neutron star": 0,
        "gaia": 0,
        "two candidates": 0,
        "crowded": 0,
        "found by two pulsars": 0,
    }
    for row, near in by_row.items():
        own = error[row]
        reach = N_SIGMA * np.hypot(own, MIN_ERROR)
        stars = [
            key
            for key, sep in near
            if not known[row]
            and key in simbad
            and key not in gaia
            and simbad[key][1] in NEUTRON_STAR_OTYPES
            and simbad[key][0] not in named
            and sep <= N_SIGMA * np.hypot(own, max(simbad[key][2] or 0, MIN_ERROR))
        ]
        if not stars and moving[row]:
            around = sum(key in gaia for key, _ in near)
            if around * (reach / radius_of[row]) ** 2 > MAX_CHANCE:
                steps["crowded"] += 1
                continue
            stars = [key for key, sep in near if key in gaia and sep <= reach]
            catalogue = GAIA_DR4
            ids = {key: gaia[key][0] for key in stars}
        else:
            catalogue = SIMBAD
            ids = {key: simbad[key][0] for key in stars}
        if len(stars) > 1:
            steps["two candidates"] += 1
        elif stars:
            steps["gaia" if catalogue is GAIA_DR4 else "neutron star"] += 1
            claims[row] = (catalogue.catalogue, catalogue.release, ids[stars[0]])
    finders = Counter(claim for claim in claims if claim is not None)
    for row, claim in enumerate(claims):
        if claim is not None and finders[claim] > 1:
            steps["neutron star" if claim[0] == SIMBAD.catalogue else "gaia"] -= 1
            steps["found by two pulsars"] += 1
            claims[row] = None
    logger.info(
        "pulsars: %d of %d searched by position; found %s",
        searched.size,
        ra.size,
        steps,
    )
    return claims
