"""Cloud-prior GSP-Phot avoids the foreground bias of ap_xp (Gaia Collaboration
2026, Sect. 6.1.1). Unscored crowded-field sources qualify by position if
Gaia lacks a counterpart or uses the same ID.

DR4 vari_rrlyrae traces the old surface in both Clouds. Other LMC stars
follow the disc traced by the red clump (Choi 2018). The SMC old ellipsoid
approximates the red clump (Tatton 2021).

The DR4 source ID seeds each draw because placement precedes registry IDs.
Licence: CC BY-NC 3.0 IGO, credit ESA/Gaia/DPAC.
"""

import json
import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path, PurePosixPath

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
from scipy.special import ndtri

from space_map_data.download.providers.stars import gaia_source
from space_map_data.download.providers.stars.gaia_magellanic import (
    CROWDED_PATH,
    MEMBER_GSPPHOT,
    MEMBERS_PATH,
    MIN_PROBABILITY,
    RR_PATH,
    SCORES,
    SOURCE_PATH,
    member_files,
    members_digest,
)
from space_map_data.extrasolar.galaxies import distance
from space_map_data.extrasolar.galaxies.distance import Candidate
from space_map_data.extrasolar.sources.distances import CLOUDS
from space_map_data.extrasolar.sources.gaia import (
    CROWDED_ORIGIN,
    DR4_DIR,
    GAIA_DR4,
    PSEUDOCOLOUR_ERROR,
    region_files,
    region_range,
)
from space_map_data.extrasolar.tables import CROSS_ID, MAGELLANIC_DEPTH
from space_map_data.galaxy import surfaces
from space_map_data.galaxy.surfaces import Surface
from space_map_data.utils.arrays import find_sorted, floats

logger = logging.getLogger(__name__)

# The `distance_method` of a depth from a surface.
SURFACE = "surface"
YOUNG, OLD = "young", "old"
LMC, SMC = "lmc", "smc"
# Cloud codes in the member rows, in this order.
CLOUD_NAMES = (LMC, SMC)
HOST_PC = {cloud.name.lower(): float(cloud.distance) for cloud in CLOUDS}
# Absolute G (no extinction) and BP − RP of the population rule.
BLUE = 0.35
YELLOW_G, YELLOW_BP_RP = -1.5, 0.9
RED_SUPERGIANT_G = -4.5
# Pass rows built at a time.
BATCH_ROWS = 1_000_000
# A draw past this many σ of the thickness is cut back to it.
MAX_SIGMA = 3.0
# Seeds of the two draws.
PICK_SEED, OFFSET_SEED = 0x9E3779B97F4A7C15, 0xD1B54A32D192ED03
# BP − RP at each pseudocolour (µm⁻¹): the median BP − RP of the 4.8 million
# DR4 members with both and G under 19. Linear between rows; outside them, the
# nearest end. The 16–84% spread is about ±0.12 mag, ±0.3 mag at 1.57–1.67
# (the gap between the blue main sequence and the red giants).
PSEUDOCOLOUR_BP_RP = (
    (1.21, 3.33),
    (1.25, 2.88),
    (1.29, 2.46),
    (1.33, 2.11),
    (1.37, 1.81),
    (1.41, 1.48),
    (1.45, 1.25),
    (1.49, 1.12),
    (1.53, 1.05),
    (1.55, 1.01),
    (1.57, 0.89),
    (1.59, 0.69),
    (1.61, 0.52),
    (1.63, 0.32),
    (1.65, 0.23),
    (1.69, 0.12),
    (1.73, 0.04),
    (1.77, -0.04),
    (1.81, -0.12),
    (1.85, -0.23),
)
# The Point source columns of the depth group.
DEPTH_COLUMNS = (
    "magellanic_cloud",
    "magellanic_population",
    "magellanic_floored",
    "magellanic_warp",
)
# The crowded-field columns of a `gaia_source` row, by `gaia_source` names.
CROWDED_COLUMNS = (
    "source_id",
    "ref_epoch",
    "ra",
    "ra_error",
    "dec",
    "dec_error",
    "parallax",
    "parallax_error",
    "pmra",
    "pmra_error",
    "pmdec",
    "pmdec_error",
    "astrometric_params",
    "astrometric_excess_noise",
    "visibility_periods_used",
    "ipd_gof_harmonic_amplitude",
    "nu_eff_used_in_astrometry",
    "pseudocolour",
    "phot_g_mean_flux_over_error",
    "phot_g_mean_mag",
)


def bp_rp_from_pseudocolour(
    pseudocolour: np.ndarray, error: np.ndarray | None = None
) -> tuple[np.ndarray, np.ndarray]:
    """BP − RP of a pseudocolour (PSEUDOCOLOUR_BP_RP), and its error from the
    pseudocolour's error by the slope there; NaN where unknown."""
    table = np.array(PSEUDOCOLOUR_BP_RP)
    value = np.asarray(pseudocolour, np.float64)
    colour = np.where(
        np.isfinite(value), np.interp(value, table[:, 0], table[:, 1]), np.nan
    )
    if error is None:
        return colour, np.full(value.shape, np.nan)
    slopes = np.diff(table[:, 1]) / np.diff(table[:, 0])
    at = np.clip(np.searchsorted(table[:, 0], value) - 1, 0, slopes.size - 1)
    return colour, np.abs(slopes[at]) * np.asarray(error, np.float64)


def population(
    cloud: np.ndarray,
    absolute_g: np.ndarray,
    bp_rp: np.ndarray,
    rr_lyrae: np.ndarray,
) -> np.ndarray:
    """YOUNG or OLD for each star of `cloud` (index into CLOUD_NAMES)."""
    young = np.isfinite(bp_rp) & (
        (bp_rp < BLUE)
        | ((absolute_g < YELLOW_G) & (bp_rp < YELLOW_BP_RP))
        | (absolute_g < RED_SUPERGIANT_G)
    )
    lmc = cloud == CLOUD_NAMES.index(LMC)
    old = rr_lyrae | (~lmc & ~young)
    return np.where(old, OLD, YOUNG)


def _mix(values: np.ndarray) -> np.ndarray:
    """splitmix64 of uint64 values."""
    with np.errstate(over="ignore"):
        z = values + np.uint64(0x9E3779B97F4A7C15)
        z = (z ^ (z >> np.uint64(30))) * np.uint64(0xBF58476D1CE4E5B9)
        z = (z ^ (z >> np.uint64(27))) * np.uint64(0x94D049BB133111EB)
        return z ^ (z >> np.uint64(31))


def uniform(ids: np.ndarray, seed: int) -> np.ndarray:
    """A uniform number in (0, 1) from each id, the same on every run."""
    bits = _mix(np.asarray(ids).astype(np.uint64) ^ np.uint64(seed))
    return ((bits >> np.uint64(11)).astype(np.float64) + 0.5) / 2.0**53


def draws(ids: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """For each id, a uniform number that picks a component, and a standard
    normal offset cut at MAX_SIGMA."""
    offset = np.clip(ndtri(uniform(ids, OFFSET_SEED)), -MAX_SIGMA, MAX_SIGMA)
    return uniform(ids, PICK_SEED), offset


@dataclass(frozen=True)
class Placed:
    """Distances in pc with their 1σ bounds, and what the depth rests on."""

    distance: np.ndarray
    lower: np.ndarray
    upper: np.ndarray
    floored: np.ndarray
    warp: np.ndarray


def place(
    found: dict[tuple[str, str], Surface],
    cloud: np.ndarray,
    kind: np.ndarray,
    ra: np.ndarray,
    dec: np.ndarray,
    ids: np.ndarray | None,
) -> Placed:
    """The depth of each star on the surface of its Cloud and population.
    With `ids`, each star is offset by its `draws`. Without, it sits at the
    centre of the component with the larger share."""
    n = ra.size
    out = Placed(
        *(np.full(n, np.nan) for _ in range(3)), np.zeros(n, bool), np.zeros(n)
    )
    for (name, kind_name), surface in found.items():
        at = np.flatnonzero((cloud == CLOUD_NAMES.index(name)) & (kind == kind_name))
        if not at.size:
            continue
        depth = surface.depth(ra[at], dec[at])
        rows = np.arange(at.size)
        if ids is None:
            pick, offset = np.full(at.size, 0.5), np.zeros(at.size)
        else:
            pick, offset = draws(ids[at])
        far = (pick >= depth.share[:, 0]).astype(int)
        sigma = depth.thickness[rows, far] * surfaces.PC_PER_KPC
        centre = depth.distance[rows, far] * surfaces.PC_PER_KPC
        out.distance[at] = centre + offset * sigma
        out.lower[at] = out.distance[at] - sigma
        out.upper[at] = out.distance[at] + sigma
        out.floored[at] = depth.floored[rows, far]
        out.warp[at] = depth.warp
    return out


def _cloud_codes(names: Iterable[str]) -> np.ndarray:
    return np.array([CLOUD_NAMES.index(n.lower()) for n in names], np.int8)


def _claims(ids: np.ndarray) -> pa.Array:
    """One claim of the Gaia DR4 source of each row."""
    values = pa.StructArray.from_arrays(
        [
            pa.array(np.full(ids.size, GAIA_DR4.catalogue), pa.string()),
            pa.array(np.full(ids.size, GAIA_DR4.release), pa.string()),
            pc.cast(pa.array(ids, pa.int64()), pa.string()),
        ],
        fields=list(CROSS_ID),
    )
    offsets = pa.array(np.arange(ids.size + 1, dtype=np.int32))
    return pa.ListArray.from_arrays(offsets, values, type=pa.list_(CROSS_ID))


def engine_rows(stars: pa.Table) -> pa.Table:
    """MAGELLANIC_CLOUDS pass rows of placed members (`Members.placed`): each
    claims its Gaia DR4 source."""
    ids = stars["source_id"].to_numpy()
    n = ids.size
    nan = pa.nulls(n, pa.float32())
    return pa.table(
        {
            "catalogue_id": pa.nulls(n, pa.string()),
            "mint": pa.array(np.zeros(n, bool)),
            "match_ra": stars["ra"],
            "match_dec": stars["dec"],
            "claims": _claims(ids),
            "distance": stars["distance"],
            "distance_lower": stars["distance_lower"],
            "distance_upper": stars["distance_upper"],
            "distance_lower_percentile": nan,
            "distance_upper_percentile": nan,
            "distance_method": pa.array(np.full(n, SURFACE), pa.string()),
            **{name: stars[name] for name in DEPTH_COLUMNS},
        }
    )


PLACED = pa.schema(
    [
        ("source_id", pa.int64()),
        ("ra", pa.float64()),
        ("dec", pa.float64()),
        ("distance", pa.float32()),
        ("distance_lower", pa.float32()),
        ("distance_upper", pa.float32()),
        ("magellanic_cloud", pa.string()),
        ("magellanic_population", pa.string()),
        ("magellanic_floored", pa.bool_()),
        ("magellanic_warp", pa.float32()),
    ]
)


@dataclass(frozen=True)
class Region:
    """The members of one DR4 region: their rows that the region's
    `gaia_source` file lacks, and the Cloud of each member, sorted by
    source_id."""

    rows: pa.Table
    ids: np.ndarray
    cloud: np.ndarray
    # The Cloud-prior GSP-Phot of the members, by `ap_xp` names.
    gspphot: pa.Table

    def holds(self, source_id: np.ndarray) -> np.ndarray:
        return find_sorted(self.ids, source_id) >= 0

    def cloud_of(self, source_id: np.ndarray) -> np.ndarray:
        return self.cloud[find_sorted(self.ids, source_id)]


def _crowded_rows(path: Path, scored: np.ndarray, columns: list[str]) -> pa.Table:
    """The member rows of a crowded-field file: no `gaia_source` row, or one
    under the row's own id that has no score. As `gaia_source` rows of
    `columns`, with `region_name` and PSEUDOCOLOUR_ERROR."""
    rows = pq.read_table(
        path,
        columns=[*CROWDED_COLUMNS, "region_name", PSEUDOCOLOUR_ERROR, "gaia_source_id"],
    )
    own = pc.equal(rows["gaia_source_id"], rows["source_id"]).fill_null(False)
    alone = pc.is_null(rows["gaia_source_id"])
    unscored = pa.array(find_sorted(scored, rows["source_id"].to_numpy()) < 0)
    rows = rows.filter(pc.or_(alone, pc.and_(own, unscored)))
    n = rows.num_rows
    out = {}
    for name in columns:
        if name in CROWDED_COLUMNS:
            out[name] = rows[name]
        elif name == "astrometry_origin":
            out[name] = pa.array(np.full(n, CROWDED_ORIGIN), pa.string())
        else:
            out[name] = None
    out["region_name"] = rows["region_name"]
    out[PSEUDOCOLOUR_ERROR] = rows[PSEUDOCOLOUR_ERROR]
    return pa.table({k: v for k, v in out.items() if v is not None})


@dataclass(frozen=True)
class Members:
    """The member downloads of the Clouds, by DR4 region, and their surfaces."""

    source: dict[str, Path]
    crowded: dict[str, Path]
    # The members files with the first and last source_id of each.
    members: list[tuple[int, int, Path]]
    found: dict[tuple[str, str], Surface] = field(repr=False)

    rr_ids: np.ndarray = field(repr=False)

    @classmethod
    def read(
        cls,
        directory: Path = DR4_DIR,
        load: Callable[[], dict[tuple[str, str], Surface]] = surfaces.load,
    ) -> Members:
        members = []
        for file in member_files(table_dir(directory, MEMBERS_PATH)):
            stats = pq.ParquetFile(file).metadata
            if not stats.num_rows:
                continue
            first = stats.row_group(0).column(0).statistics
            last = stats.row_group(stats.num_row_groups - 1).column(0).statistics
            members.append((int(first.min), int(last.max), file))
        rr_files = region_files(table_dir(directory, RR_PATH), "vari_rrlyrae")
        return cls(
            region_files(table_dir(directory, SOURCE_PATH), "gaia_source"),
            region_files(table_dir(directory, CROWDED_PATH), "crowded_field_source"),
            members,
            load(),
            np.sort(
                pq.read_table(list(rr_files.values()), columns=["source_id"])[
                    "source_id"
                ].to_numpy()
            ),
        )

    def _gspphot(self, low: int, high: int, ids: np.ndarray) -> pa.Table:
        parts = [
            pq.read_table(
                path,
                columns=["source_id", *MEMBER_GSPPHOT],
                filters=[("source_id", ">=", low), ("source_id", "<", high)],
            )
            for first, last, path in self.members
            if first < high and low <= last
        ]
        if not parts:
            return pa.table({"source_id": pa.array([], pa.int64())})
        rows = pa.concat_tables(parts)
        return rows.filter(pc.is_in(rows["source_id"], value_set=pa.array(ids)))

    def region(self, region: str, known: np.ndarray, columns: list[str]) -> Region:
        """The members of `region`. `known` holds the source_ids of the
        region's `gaia_source` file, `columns` its columns."""
        parts, clouds, ids = [], [], []
        path = self.source.get(region)
        scored = np.zeros(0, np.int64)
        if path is not None:
            rows = pq.read_table(path, columns=[*columns, *SCORES])
            lmc = floats(rows, SCORES[0]) > MIN_PROBABILITY
            smc = floats(rows, SCORES[1]) > MIN_PROBABILITY
            rows = rows.filter(pa.array(lmc | smc))
            code = np.where(lmc, 0, 1)[lmc | smc].astype(np.int8)
            scored = np.sort(rows["source_id"].to_numpy())
            ids.append(rows["source_id"].to_numpy())
            clouds.append(code)
            parts.append(rows.select(columns))
        path = self.crowded.get(region)
        if path is not None:
            rows = _crowded_rows(path, scored, columns)
            ids.append(rows["source_id"].to_numpy())
            clouds.append(_cloud_codes(rows["region_name"].to_pylist()))
            parts.append(rows.drop_columns(["region_name"]))
        if not parts:
            ids = pa.array([], pa.int64())
            return Region(
                pa.table({name: pa.nulls(0) for name in columns} | {"source_id": ids}),
                np.zeros(0, np.int64),
                np.zeros(0, np.int8),
                pa.table({"source_id": ids}),
            )
        all_ids = np.concatenate(ids)
        order = np.argsort(all_ids, kind="stable")
        rows = pa.concat_tables(parts, promote_options="permissive")
        rows = rows.filter(
            pa.array(find_sorted(np.sort(known), rows["source_id"].to_numpy()) < 0)
        )
        shift = gaia_source.PIXEL_SHIFT
        low, high = (value << shift for value in region_range(region))
        return Region(
            rows,
            all_ids[order],
            np.concatenate(clouds)[order],
            self._gspphot(low, high, scored),
        )

    def placed(self, stars: pa.Table, cloud: np.ndarray) -> pa.Table:
        """Surface distances for usable members."""
        g = floats(stars, "phot_g_mean_mag")
        bp_rp = floats(stars, "phot_bp_mean_mag") - floats(stars, "phot_rp_mean_mag")
        from_pseudocolour, _ = bp_rp_from_pseudocolour(floats(stars, "pseudocolour"))
        bp_rp = np.where(np.isfinite(bp_rp), bp_rp, from_pseudocolour)
        host = np.array([HOST_PC[CLOUD_NAMES[c]] for c in range(len(CLOUD_NAMES))])
        absolute = g - 5 * np.log10(host[cloud]) + 5
        ids = stars["source_id"].to_numpy()
        kind = population(cloud, absolute, bp_rp, find_sorted(self.rr_ids, ids) >= 0)
        ra, dec = floats(stars, "ra"), floats(stars, "dec")
        # DR4 positions are at the Gaia epoch; a crowded-field row's too.
        where = place(self.found, cloud, kind, ra, dec, ids)
        return pa.table(
            {
                "source_id": pa.array(ids, pa.int64()),
                "ra": pa.array(ra),
                "dec": pa.array(dec),
                "distance": pa.array(where.distance, pa.float32()),
                "distance_lower": pa.array(where.lower, pa.float32()),
                "distance_upper": pa.array(where.upper, pa.float32()),
                "magellanic_cloud": pa.array(np.array(CLOUD_NAMES)[cloud], pa.string()),
                "magellanic_population": pa.array(kind, pa.string()),
                "magellanic_floored": pa.array(where.floored),
                "magellanic_warp": pa.array(where.warp, pa.float32()),
            },
            schema=PLACED,
        )


def table_dir(directory: Path, path: str) -> Path:
    """The directory of a member table below the DR4 `directory`."""
    return directory / PurePosixPath(path).name


def check_downloads(directory: Path = DR4_DIR) -> None:
    """Fail when a member table is not fully downloaded, or was reduced from
    another members listing."""
    member_files(table_dir(directory, MEMBERS_PATH))
    digest = members_digest(table_dir(directory, MEMBERS_PATH))
    for path in (MEMBERS_PATH, SOURCE_PATH, CROWDED_PATH, RR_PATH):
        table = table_dir(directory, path)
        metadata_file = table / "metadata.json"
        metadata = (
            json.loads(metadata_file.read_text()) if metadata_file.exists() else {}
        )
        if metadata.get("complete") is not True:
            raise FileNotFoundError(f"{table}: no complete download")
        if path != MEMBERS_PATH and metadata.get("members_digest") != digest:
            raise FileNotFoundError(f"{table}: reduced from another members listing")


# The age (Myr) from which a star cluster of each Cloud is old: a globular
# cluster of the LMC's halo; in the SMC, a cluster as old as its red giants.
OLD_CLUSTER_MYR = {LMC: 10_000.0, SMC: 1_000.0}


class CloudHosts:
    """The galaxies of the Clouds by ID, and their surfaces, which load on
    first use: the depth of the star clusters and nebulae of the Clouds."""

    def __init__(
        self, ids: dict[int, str], load: Callable[[], dict[tuple[str, str], Surface]]
    ) -> None:
        self.ids = ids
        self.load = load
        self.found: dict[tuple[str, str], Surface] | None = None

    def codes(self, host: np.ndarray) -> np.ndarray:
        """The index in CLOUD_NAMES of each host's Cloud, -1 where none."""
        code = np.full(host.size, -1, np.int8)
        for at, name in self.ids.items():
            code[host == at] = CLOUD_NAMES.index(name)
        return code

    def cluster_population(self, host: np.ndarray, age_myr: np.ndarray) -> np.ndarray:
        """YOUNG or OLD for star clusters of `host`, by OLD_CLUSTER_MYR;
        YOUNG where the age is unknown or the host no Cloud."""
        code = self.codes(host)
        limit = np.array([OLD_CLUSTER_MYR[name] for name in CLOUD_NAMES])
        old = (code >= 0) & (age_myr >= limit[np.maximum(code, 0)])
        return np.where(old, OLD, YOUNG)

    def candidate(
        self,
        host: np.ndarray,
        ra: np.ndarray,
        dec: np.ndarray,
        kind: np.ndarray,
        details: dict[str, pa.Array] | None = None,
    ) -> Candidate:
        """The centre of the component with the larger share on the surface
        of each object's Cloud and population (`kind`), in Mpc, with its
        thickness as the error; NaN where `host` is no Cloud."""
        code = self.codes(host)
        if not (code >= 0).any():
            if details is not None:
                details.update(
                    {f.name: pa.nulls(host.size, f.type) for f in MAGELLANIC_DEPTH}
                )
            nan = np.full(host.size, np.nan)
            return Candidate(nan, nan.copy(), SURFACE)
        if self.found is None:
            self.found = self.load()
        where = place(self.found, code, kind, ra, dec, None)
        if details is not None:
            values = (np.array(CLOUD_NAMES)[code], kind, where.floored, where.warp)
            details.update(
                {
                    f.name: pa.array(v, f.type, mask=~np.isfinite(where.distance))
                    for f, v in zip(MAGELLANIC_DEPTH, values, strict=True)
                }
            )
        return Candidate(
            where.distance / distance.PC_PER_MPC,
            (where.upper - where.distance) / distance.PC_PER_MPC,
            SURFACE,
        )


compact_surfaces = cache(surfaces.load)


def compact_depth(cloud: str, ra: float, dec: float, kind: str) -> tuple[float, float]:
    """Centre and thickness in kpc for a compact system."""
    where = place(
        compact_surfaces(),
        _cloud_codes([cloud]),
        np.array([kind]),
        np.array([ra]),
        np.array([dec]),
        None,
    )
    return where.distance[0] / surfaces.PC_PER_KPC, (
        where.upper[0] - where.distance[0]
    ) / surfaces.PC_PER_KPC
