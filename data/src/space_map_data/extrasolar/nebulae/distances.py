"""The links and the adopted distance of each nebula, set at the commit.

The galaxy tree resolves the ends of each link to IDs (`Links`). A nebula
takes the first link whose target the registry holds. Central stars come in
rank order and the first decides, so a star that the registry lacks gives
no link; one that its nebula disproves (`disproved`) is passed over. A nebula's
candidates are its own distance (the Extended `distance` group), the
distance of its central or illuminating star, and the adopted distance of
its host galaxy where it is not the galaxy of the Sun. The star's distance
is the trigonometric one of its Point source row, read one region at a
time: the parallax or orbit parallax that places it (`placement.py`). A star
that a group, its host or a flagged parallax places gives none. The
candidate of the best rank wins (`distance.adopt`: the star is GEOMETRIC, a
distance marked low accuracy BROAD at best), then the smallest relative
error; the star wins a tie, as it comes first in the spec's order.
The host's distance counts only where the nebula has neither of its own, as
for a star cluster. A part with neither takes the adopted distance of its
whole, with its mark.

`adopted_source` and `adopted_reference` name what gave the adopted
distance: the catalogue and paper of the nebula's own, the catalogue of the
star's astrometry (GAIA_ORBITS for an orbit parallax) with no paper, or the
whole's. A host's distance has neither: the host galaxy credits its own.
"""

import logging
from typing import NamedTuple

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
from astropy import units as u

from space_map_data.extrasolar.galaxies import distance
from space_map_data.extrasolar.galaxies.distance import Candidate
from space_map_data.extrasolar.ids import cell_of
from space_map_data.extrasolar.placement import (
    COLUMNS,
    ERROR_COLUMNS,
    ORBIT_PARALLAX_COLUMNS,
    distance_error,
    placement,
    star_distance,
    with_orbit_parallax,
)
from space_map_data.extrasolar.registry import Registry, ingest_name
from space_map_data.extrasolar.sky import region_of
from space_map_data.extrasolar.store import region_file
from space_map_data.extrasolar.systems.nodes import GAIA_ORBITS
from space_map_data.extrasolar.tables import BINARY_ORBIT, POINT_SOURCE
from space_map_data.utils.arrays import floats, map_sorted

logger = logging.getLogger(__name__)

CENTRAL_STAR, PULSAR, ILLUMINATING_STAR, IONISING_CLUSTER = (
    "central_star",
    "pulsar",
    "illuminating_star",
    "ionising_cluster",
)
LINK_COLUMNS = (CENTRAL_STAR, PULSAR, ILLUMINATING_STAR, IONISING_CLUSTER)
EXTENDED_COLUMNS = (
    "id",
    "major_axis",
    "minor_axis",
    "distance",
    "distance_error",
    "distance_method",
    "distance_low_accuracy",
    "distance_source",
    "distance_reference",
)
STAR = "star"
WHOLE = "whole"
# pc. A planetary nebula's radius reaches 2.5–3 pc at its latest stages
# (Deng et al. 2026 §5.1, after Frew & Parker 2010 and Parker 2022).
MAX_PLANETARY_RADIUS = 3.0
# A statistical distance scatters by 28% (Frew et al. 2016 §6), and most dust
# distances err by under 20% (Deng et al. 2026 §5.1), so a nebula at under
# half its star's distance is not at the star.
DISPROVING_RATIO = 2.0


class Links(NamedTuple):
    """The IDs that a source names in an Extended link column: PARENTS rows
    from the nebula (`child`) to the object it links (`parent`)."""

    column: str
    name: str
    links: pa.Table


def star_candidates(
    registry: Registry, ingest: int, stars: np.ndarray
) -> tuple[Candidate, pa.Array]:
    """The trigonometric distance of each star ID in `stars` (0 for none)
    from its Point source row, in Mpc, and the catalogue of its astrometry."""
    found = np.full(stars.size, np.nan)
    error = np.full(stars.size, np.nan)
    source = np.full(stars.size, None, object)
    wanted = np.unique(stars[stars > 0])
    directory = registry.tables_dir / POINT_SOURCE.slug / ingest_name(ingest)
    orbit_directory = registry.tables_dir / BINARY_ORBIT.slug / ingest_name(ingest)
    regions = region_of(cell_of(wanted))
    for region in np.unique(regions).tolist():
        path = region_file(directory, region)
        if not path.exists():
            continue
        here = pa.array(wanted[regions == region])
        rows = pq.read_table(path, columns=["id", *COLUMNS, *ERROR_COLUMNS])
        rows = rows.filter(pc.is_in(rows["id"], here))
        if not rows.num_rows:
            continue
        orbit_path = region_file(orbit_directory, region)
        orbits = None
        if orbit_path.exists():
            orbits = pq.read_table(orbit_path, columns=list(ORBIT_PARALLAX_COLUMNS))
            orbits = orbits.filter(pc.is_in(orbits["id"], here))
        rows = with_orbit_parallax(rows, orbits)
        where = placement(rows)
        d, orbit = star_distance(rows, where)
        d[~(where.by_parallax | (orbit & ~where.by_suspect))] = np.nan
        ids = rows["id"].to_numpy()
        order = np.argsort(ids)
        at = np.isin(stars, ids)
        found[at] = map_sorted(ids[order], d[order], stars[at], np.nan)
        relative = distance_error(rows, where)[order]
        error[at] = found[at] * map_sorted(ids[order], relative, stars[at], np.nan)
        astrometry = rows["astrometry_source"].to_numpy(zero_copy_only=False)
        given = np.where(orbit, GAIA_ORBITS, astrometry)[order]
        index = np.searchsorted(ids[order], stars[at])
        source[at] = given[index]
    source[~np.isfinite(found)] = None
    return (
        Candidate(found / distance.PC_PER_MPC, error / distance.PC_PER_MPC, STAR),
        pa.array(source, pa.string()),
    )


def disproved(
    star: np.ndarray,
    star_error: np.ndarray,
    own: np.ndarray,
    own_error: np.ndarray,
    major: np.ndarray,
    minor: np.ndarray,
) -> np.ndarray:
    """Whether each central star cannot be its planetary nebula's, by the
    star's distance and the nebula's own, each with its 1σ error, in pc, and
    the nebula's axes in arcsec: at the star's distance the nebula's mean
    radius (the major axis's where no minor is given) passes
    MAX_PLANETARY_RADIUS, and the own distance's 1σ upper bound is under
    1 / DISPROVING_RATIO of the star's 1σ lower bound. Only a distance with
    an error above 0 and under its value counts. Size alone is no proof:
    where the own distance agrees with the star, the nebula's size is in
    doubt, not the star. The nebula's size at its own distance is not asked:
    Deng et al. 2026 §5.3.2 reject the star of Fr 2-36, whose radius at their
    distance is 3.0 pc. A value missing proves nothing."""
    mean = (major + np.where(np.isnan(minor), major, minor)) / 4
    radius = (mean * u.arcsec).to_value(u.rad) * star
    with np.errstate(invalid="ignore"):
        sound = (0 < star_error) & (star_error < star) & (0 < own_error)
        sound &= own_error < own
        nearer = (own + own_error) * DISPROVING_RATIO < star - star_error
        return (radius > MAX_PLANETARY_RADIUS) & sound & nearer


def _taken(candidates: list[Candidate], values: list[pa.Array]) -> pa.Array:
    """The value of the candidate that `distance.adopt` takes, per row."""
    return distance.adopt(
        [
            c._replace(
                method=v,
                rank=distance.method_ranks(c.method, len(v))
                if c.rank is None
                else c.rank,
            )
            for c, v in zip(candidates, values, strict=True)
        ]
    ).method


def columns(
    registry: Registry,
    ingest: int,
    rows: pa.Table,
    links: dict[str, tuple[np.ndarray, np.ndarray]],
    host: np.ndarray,
    galaxy_ids: np.ndarray,
    galaxies: distance.Adopted,
    home: int,
) -> tuple[pa.Table, distance.Adopted]:
    """The computed columns of the Extended rows (`EXTENDED_COLUMNS`):
    `links` gives the nebula and the linked ID of each link by column, in
    rank order, and `host` the parent ID of each row (0 for none): a galaxy,
    or the whole of a part."""
    ids = rows["id"].to_numpy()
    out: dict[str, pa.Array] = {"id": rows["id"].combine_chunks()}
    none = (np.zeros(0, np.int64),) * 2
    targets = np.concatenate(
        [links.get(c, none)[1] for c in (CENTRAL_STAR, ILLUMINATING_STAR)]
    )
    known = np.unique(targets[targets > 0])
    found, found_source = star_candidates(registry, ingest, known)
    low = rows["distance_low_accuracy"].fill_null(False).to_numpy(zero_copy_only=False)
    own = Candidate(
        floats(rows, "distance") / distance.PC_PER_MPC,
        floats(rows, "distance_error") / distance.PC_PER_MPC,
        rows["distance_method"],
        distance.method_ranks(rows["distance_method"], ids.size, low),
    )
    order = np.argsort(ids)
    linked = {}
    for column in LINK_COLUMNS:
        nebula, target = links.get(column, none)
        kept = nebula > 0
        if column == CENTRAL_STAR:
            wrong = disproved(
                *(
                    map_sorted(known, values, target, np.nan) * distance.PC_PER_MPC
                    for values in (found.distance, found.error)
                ),
                *(
                    map_sorted(ids[order], values[order], nebula, np.nan)
                    for values in (
                        floats(rows, "distance"),
                        floats(rows, "distance_error"),
                        floats(rows, "major_axis"),
                        floats(rows, "minor_axis"),
                    )
                ),
            )
            logger.info(
                "central stars: %d links disproved by their nebulae: %s",
                wrong.sum(),
                nebula[wrong].tolist(),
            )
            kept &= ~wrong
        else:
            kept &= target > 0
        unique, first = np.unique(nebula[kept], return_index=True)
        linked[column] = map_sorted(unique, target[kept][first], ids, 0)
        out[column] = pa.array(linked[column], pa.int64(), mask=linked[column] == 0)
    stars = np.where(
        linked[CENTRAL_STAR] > 0, linked[CENTRAL_STAR], linked[ILLUMINATING_STAR]
    )
    star = Candidate(
        map_sorted(known, found.distance, stars, np.nan),
        map_sorted(known, found.error, stars, np.nan),
        STAR,
    )
    star_source = pa.array(
        map_sorted(
            known,
            found_source.to_numpy(zero_copy_only=False),
            stars,
            np.full(stars.size, None, object),
        ),
        pa.string(),
    )
    order = np.argsort(galaxy_ids)
    at = (
        map_sorted(galaxy_ids[order], order, host, -1)
        if galaxy_ids.size
        else host * 0 - 1
    )
    at = np.where(
        (host != home) & np.isnan(own.distance) & np.isnan(star.distance), at, -1
    )
    pick = np.maximum(at, 0)
    has = at >= 0

    def taken(values: np.ndarray) -> np.ndarray:
        return (
            np.where(has, values[pick], np.nan)
            if values.size
            else np.full(at.size, np.nan)
        )

    hosted = Candidate(taken(galaxies.distance), taken(galaxies.error), distance.HOST)
    first = [star, own, hosted]
    adopted = distance.adopt(first)
    none = pa.nulls(ids.size, pa.string())
    source = _taken(first, [star_source, _strings(rows, "distance_source"), none])
    reference = _taken(first, [none, _strings(rows, "distance_reference"), none])
    from_own = np.isfinite(adopted.distance) & (adopted.distance == own.distance)
    from_own &= ~(adopted.distance == star.distance)
    low = np.where(from_own, low, False)
    order = np.argsort(ids)
    whole = map_sorted(ids[order], order, host, -1) if ids.size else host * 0 - 1
    part = (whole >= 0) & ~np.isfinite(adopted.distance)
    whole = np.maximum(whole, 0)
    second = [
        Candidate(*adopted),
        Candidate(
            np.where(part, adopted.distance[whole], np.nan),
            np.where(part, adopted.error[whole], np.nan),
            WHOLE,
        ),
    ]
    adopted = distance.adopt(second)
    of_whole = pa.array(whole, pa.int64())
    source = _taken(second, [source, pc.take(source, of_whole)])
    reference = _taken(second, [reference, pc.take(reference, of_whole)])
    low = np.where(part, low[whole], low)
    known = np.isfinite(adopted.distance)
    out |= adopted.columns()
    del out["light_travel_time"]
    out["adopted_low_accuracy"] = pa.array(low, pa.bool_(), mask=~known)
    out["adopted_source"] = source
    out["adopted_reference"] = reference
    return pa.table(out), adopted


def _strings(rows: pa.Table, name: str) -> pa.Array:
    return rows[name].combine_chunks().cast(pa.string())
