"""Download the Gaia DR4 stars of the Magellanic Clouds.

Four providers, run in this order:
- `GaiaLmcSmcMembersDownloader`: the DR4 table `lmc_smc_members`. It gives a
  membership score per Cloud (`probability_lmc`, `probability_smc`) for each
  `gaia_source` star with G < 20.5 within 15 degrees of the LMC or 10 degrees
  of the SMC, and GSP-Phot redone with a Cloud distance prior. A row is a
  member when a score is above `MIN_PROBABILITY`, the clean sample of Gaia
  Collaboration 2026 (A&A, 10.1051/0004-6361/202662982). The table is only on
  ESA's CDN, as 25 Parquet files that are not split by region.
- `GaiaLmcSmcSourceDownloader`: the `gaia_source` rows of the members, with
  the columns and flags that `gaia_source` keeps for the positionable stars
  and the two scores. It reads only the regions that hold members.
- `GaiaLmcSmcRrlyraeDownloader`: RR Lyrae IDs in the member regions.
- `GaiaLmcSmcCrowdedFieldDownloader`: the LMC and SMC rows of
  `crowded_field_source` that are not spurious. These rows have astrometry, G
  and a pseudocolour, but no BP or RP. `gaia_source_id` names the
  `gaia_source` row that holds the same source, null when none does: the
  row's own source_id when `gaia_source` took it whole (`matched` false),
  else the source that `all_source_match` pairs it with (`matched` true).
  The rows are placed among the `gaia_source` rows of their region and of the
  regions around it, which `CrowdedMatchDownloader` writes first.

The providers that read the members record a digest of the members
listing. A change of the members makes them incomplete.

Writes, below sources/stars/gaia/gdr4/:
- lmc_smc_members/LmcSmcMembers-<n>.parquet          the members of one file
- lmc_smc_source/gaia_source_<region>.parquet        the members' gaia_source rows
- lmc_smc_crowded_field/crowded_field_source_<region>.parquet
- lmc_smc_crowded_field/match/gaia_source_<region>.parquet
  source_id, ra, dec and the paired cf_source_id of each gaia_source row
- in each: columns.json, metadata.json, and _files.json or _MD5SUM.txt

Licence: CC BY-NC 3.0 IGO, credit ESA/Gaia/DPAC.
https://www.cosmos.esa.int/web/gaia-users/license
"""

import hashlib
import json
import logging
from collections.abc import Callable, Collection
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import ClassVar

import httpx
import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.dataset as ds
from cdshealpix import nested
from scipy.spatial import KDTree

from space_map_data.constants.providers import PROVIDERS
from space_map_data.download.downloader import DownloadError
from space_map_data.download.providers.stars import gaia_bulk, gaia_source
from space_map_data.download.providers.stars.gaia_bulk import (
    BULK_URL,
    ChunkedTableDownloader,
    ChunkJob,
    Column,
    keep_all,
    kept_columns,
    read_chunk_record,
    write_chunk,
)
from space_map_data.download.providers.stars.gaia_dr4 import (
    RELEASE,
    SOURCE_ID_SHIFT,
    RegionJob,
    RegionTableDownloader,
    chunk_name,
    fetch_columns,
    fetch_file,
    read_parquet,
    read_upstream,
    source_id_range,
    upstream_columns,
    upstream_record,
)

logger = logging.getLogger(__name__)

MEMBERS_URL = f"{BULK_URL}/{RELEASE}/Performance_verification/LmcSmcMembers/"
SIZES_FILE = "_data_file_sizes.txt"
MEMBERS_PATH = f"{RELEASE}/lmc_smc_members"
SCORES = ("probability_lmc", "probability_smc")
# The clean samples of the DR4 paper.
MIN_PROBABILITY = 0.01
# The GSP-Phot values with the Cloud prior, under the names of `ap_xp`.
MEMBER_GSPPHOT = (
    *(
        f"{name}_gspphot{bound}"
        for name in (
            "teff",
            "radius",
            "logg",
            "mh",
            "distance",
            "azero",
            "ag",
            "ebpminrp",
        )
        for bound in ("", "_lower", "_upper")
    ),
    "libname_gspphot",
)
MEMBER_COLUMNS = ("source_id", *SCORES, *MEMBER_GSPPHOT)

CLOUDS = ("LMC", "SMC")
CROWDED_TABLE = "crowded_field_source"
RR_PATH = f"{RELEASE}/lmc_smc_rrlyrae"
SOURCE_PATH = f"{RELEASE}/lmc_smc_source"
CROWDED_PATH = f"{RELEASE}/lmc_smc_crowded_field"
CROWDED_COLUMNS = (
    "source_id",
    "region_name",
    "is_spurious",
    "matched",
    "astro_pipeline",
    "ref_epoch",
    "ra",
    "ra_error",
    "dec",
    "dec_error",
    "parallax",
    "parallax_error",
    "parallax_over_error",
    "pmra",
    "pmra_error",
    "pmdec",
    "pmdec_error",
    "astrometric_params",
    "astrometric_excess_noise",
    "astrometric_sigma5d_max",
    "visibility_periods_used",
    "ipd_gof_harmonic_amplitude",
    "nu_eff_used_in_astrometry",
    "pseudocolour",
    "pseudocolour_error",
    "phot_g_n_obs",
    "phot_g_mean_flux_over_error",
    "phot_g_mean_mag",
)
CROWDED_ADDED = (
    Column(
        "gaia_source_id",
        "int64",
        None,
        "The gaia_source row of the same source, null when there is none",
    ),
    Column(
        "nearest_gaia_source",
        "float32",
        "mas",
        "Distance to the nearest gaia_source row, both at their own reference epoch",
    ),
)
MAS_PER_RADIAN = 180 / np.pi * 3.6e6
# A source_id holds the HEALPix cell of the source at this depth.
SOURCE_ID_DEPTH = 12


@dataclass(frozen=True)
class MembersJob(ChunkJob):
    size: int = 0


def select_members(table: pa.Table, job: ChunkJob) -> tuple[pa.Table, dict]:
    """Keep the rows with a score above `MIN_PROBABILITY`."""
    lmc, smc = (pc.greater(table[name], MIN_PROBABILITY) for name in SCORES)
    return table.filter(pc.or_kleene(lmc, smc)), {
        "rows_lmc": pc.sum(lmc).as_py() or 0,
        "rows_smc": pc.sum(smc).as_py() or 0,
        "rows_both": pc.sum(pc.and_(lmc, smc)).as_py() or 0,
        "min_probability": MIN_PROBABILITY,
    }


def reduce_members(client: httpx.Client, job: MembersJob) -> dict[str, object]:
    """Write the members of one members file to `job.out`."""
    raw = fetch_file(client, job.url, job.md5, job.size)
    table = read_parquet(raw, job.columns, job.exclude)
    del raw
    kept, detail = job.select(table, job)
    stats: dict[str, object] = {
        "source": job.url,
        "md5": job.md5,
        "rows_in": table.num_rows,
        **detail,
        "rows_kept": kept.num_rows,
    }
    write_chunk(kept.sort_by("source_id"), stats, job.out)
    return stats


def run_members(job: MembersJob) -> dict[str, object]:
    """Worker entry point: reduce one members file."""
    with httpx.Client(
        headers={"User-Agent": job.user_agent}, follow_redirects=True
    ) as client:
        return reduce_members(client, job)


def listed_members(directory: Path) -> dict[str, str]:
    """The upstream MD5 of each members file of the last listing, by file name."""
    path = directory / gaia_bulk.MD5_FILE
    if not path.exists():
        return {}
    sums = gaia_bulk.parse_md5sums(path.read_text(), str(path))
    return {
        PurePosixPath(name).name: md5
        for name, md5 in sums.items()
        if name.endswith(".parquet")
    }


def member_files(directory: Path) -> list[Path]:
    """Only the current reductions supply Cloud-prior GSP-Phot."""
    listing = listed_members(directory)
    if not listing:
        raise FileNotFoundError(f"{directory}: missing or empty membership manifest")
    files = []
    for name, md5 in sorted(listing.items()):
        path = directory / name
        if not path.is_file() or read_chunk_record(path)[1].get("md5") != md5:
            raise FileNotFoundError(f"{path}: missing or stale reduction")
        files.append(path)
    return files


def members_digest(directory: Path) -> str:
    """A hash of the members listing in `directory`."""
    listing = json.dumps(listed_members(directory), sort_keys=True)
    return hashlib.sha256(listing.encode()).hexdigest()


class GaiaLmcSmcMembersDownloader(ChunkedTableDownloader):
    name = PROVIDERS.GAIA_LMC_SMC_MEMBERS
    table_path = MEMBERS_PATH
    columns = MEMBER_COLUMNS
    count_keys = ("rows_lmc", "rows_smc", "rows_both")
    select = staticmethod(select_members)

    def __init__(self, client: httpx.Client) -> None:
        super().__init__(client)
        self.table_url = MEMBERS_URL
        self.sizes: dict[str, int] = {}
        self.sums: dict[str, str] = {}

    def list_chunks(self) -> dict[str, str]:
        sums = gaia_bulk.fetch_md5sums(self.client, self.table_url, self.out_dir)
        sizes = gaia_bulk.fetch_note(self.client, self.table_url + SIZES_FILE)
        self.sizes = {
            name.removeprefix("./"): int(size)
            for name, size in (line.split() for line in sizes.decode().splitlines())
        }
        self.sums = {
            name.removeprefix("./"): md5
            for name, md5 in sums.items()
            if name.endswith(".parquet")
        }
        if missing := self.sums.keys() - self.sizes.keys():
            raise DownloadError(f"{SIZES_FILE} lacks {', '.join(sorted(missing))}")
        return self.sums

    def described_columns(self, chunk: str) -> list[Column]:
        header = fetch_columns(self.client, self.table_url + chunk)
        return kept_columns(header, self.columns, self.exclude)

    def chunk_path(self, chunk: str) -> Path:
        return self.out_dir / PurePosixPath(chunk).name

    def job(self, chunk: str, md5: str, user_agent: str) -> MembersJob:
        return MembersJob(
            url=self.table_url + chunk,
            md5=md5,
            out=self.chunk_path(chunk),
            user_agent=user_agent,
            select=type(self).select,
            columns=self.columns,
            exclude=self.exclude,
            size=self.sizes[chunk],
        )

    def worker(self) -> Callable[..., dict[str, object]]:
        return run_members

    def selection(self) -> dict[str, object]:
        return super().selection() | {"min_probability": MIN_PROBABILITY}

    def is_current(self, stats: dict) -> bool:
        return stats.get("min_probability") == MIN_PROBABILITY

    def is_complete(self, limit: int | None) -> bool:
        if not super().is_complete(limit):
            return False
        try:
            member_files(self.out_dir)
        except FileNotFoundError:
            return False
        return True

    def _written(self, chunks: list[str], names: list[str]) -> dict[str, dict]:
        # A file republished under its name gets a new MD5 in the listing.
        done = super()._written(chunks, names)
        for chunk in list(done):
            if done[chunk].get("md5") != self.sums[chunk]:
                logger.info("%s: the upstream file changed, reducing again", chunk)
                del done[chunk]
        return done


def members_dir() -> Path:
    return gaia_bulk.OUT_DIR / MEMBERS_PATH


def read_members(
    directory: Path, columns: tuple[str, ...], region: str | None = None
) -> pa.Table:
    """`columns` of the listed members files, of one region or of all."""
    where = None
    if region is not None:
        first, end = source_id_range(region)
        where = (pc.field("source_id") >= first) & (pc.field("source_id") < end)
    files = [directory / name for name in sorted(listed_members(directory))]
    dataset = ds.dataset(files, format="parquet")
    return dataset.to_table(
        columns=list(columns), filter=where
    ).replace_schema_metadata(None)


def regions_with(ids: np.ndarray, regions: Collection[str]) -> set[str]:
    """The `regions` that hold one of `ids`, which are sorted."""
    held = set()
    for region in regions:
        first, end = source_id_range(region)
        if np.searchsorted(ids, first) < np.searchsorted(ids, end):
            held.add(region)
    return held


def around(region: str, regions: Collection[str]) -> set[str]:
    """`region` and the `regions` that border it.

    `regions` are the regions of a table, which split the source_id range.
    """
    first, end = source_id_range(region)
    cells = np.arange(first >> SOURCE_ID_SHIFT, end >> SOURCE_ID_SHIFT, dtype=np.uint64)
    # Each cell is among its own neighbours. -1 marks a missing neighbour.
    touched = nested.neighbours(cells, SOURCE_ID_DEPTH).ravel()
    ids = np.unique(touched[touched >= 0]).astype(np.int64) << SOURCE_ID_SHIFT
    names = sorted(regions, key=lambda name: source_id_range(name)[0])
    firsts, ends = np.array([source_id_range(name) for name in names]).T
    index = np.searchsorted(firsts, ids, side="right") - 1
    inside = (index >= 0) & (ids < ends[np.maximum(index, 0)])
    return {names[i] for i in np.unique(index[inside])}


class MemberRegionsDownloader(RegionTableDownloader):
    """Reduce one DR4 table, in the regions that hold a member only.

    The members must be downloaded first. The table is complete only while
    the members listing is the one it was reduced with.
    """

    def __init__(self, client: httpx.Client) -> None:
        super().__init__(client)
        self.member_ids = np.array([], np.int64)
        self.members_digest = ""

    def list_chunks(self) -> dict[str, str]:
        if not GaiaLmcSmcMembersDownloader(self.client).is_complete(None):
            raise DownloadError(
                f"{PROVIDERS.GAIA_LMC_SMC_MEMBERS} is not complete: run it first"
            )
        self.members_digest = members_digest(members_dir())
        ids = read_members(members_dir(), ("source_id",))["source_id"]
        self.member_ids = np.sort(ids.to_numpy())
        return super().list_chunks()

    def kept_regions(self, regions: Collection[str]) -> set[str]:
        held = regions_with(self.member_ids, regions)
        logger.info(
            "%s: %d of %d regions hold members", self.name, len(held), len(regions)
        )
        return held

    def listing_record(self) -> dict[str, object]:
        return super().listing_record() | {"members_listed": len(self.member_ids)}

    def selection(self) -> dict[str, object]:
        return super().selection() | {"min_probability": MIN_PROBABILITY}

    def is_complete(self, limit: int | None) -> bool:
        if not super().is_complete(limit):
            return False
        recorded = json.loads(self.metadata_file.read_text()).get("members_digest")
        return recorded == members_digest(members_dir())

    def _save_metadata(
        self,
        url: str,
        record_count: int,
        *,
        complete: bool | None = None,
        **extra: object,
    ) -> None:
        super()._save_metadata(
            url,
            record_count,
            complete=complete,
            members_digest=self.members_digest,
            **extra,
        )


def keep_members(table: pa.Table, job: ChunkJob) -> tuple[pa.Table, dict]:
    """Keep the rows of the members, with their scores."""
    assert isinstance(job, RegionJob) and job.companion is not None
    members = read_members(job.companion, ("source_id", *SCORES), job.region)
    kept = table.join(members, "source_id", join_type="inner")
    return kept, {
        "members": members.num_rows,
        "members_without_row": members.num_rows - kept.num_rows,
        "min_probability": MIN_PROBABILITY,
        "members_digest": members_digest(job.companion),
    }


class GaiaLmcSmcRrlyraeDownloader(MemberRegionsDownloader):
    name = PROVIDERS.GAIA_LMC_SMC_RRLYRAE
    table_path = f"{RELEASE}/vari_rrlyrae"
    out_path = RR_PATH
    columns = ("source_id",)
    select = staticmethod(keep_all)


class GaiaLmcSmcSourceDownloader(MemberRegionsDownloader):
    name = PROVIDERS.GAIA_LMC_SMC_SOURCE
    table_path = gaia_source.TABLE_PATH
    out_path = SOURCE_PATH
    columns = gaia_source.BASES[gaia_source.BASE_TABLE].columns
    joins = gaia_source.BASES[gaia_source.BASE_TABLE].joins
    count_keys = ("members", "members_without_row")
    select = staticmethod(keep_members)

    def companion(self, chunk: str) -> Path | None:
        return members_dir()

    def is_current(self, stats: dict) -> bool:
        return (
            stats.get("min_probability") == MIN_PROBABILITY
            and stats.get("members_digest") == self.members_digest
        )

    def described_columns(self, chunk: str) -> list[Column]:
        described = json.loads((members_dir() / "columns.json").read_text())
        scores = [Column(**c) for c in described if c["name"] in SCORES]
        return super().described_columns(chunk) + scores


class CrowdedMatchDownloader(MemberRegionsDownloader):
    """The gaia_source rows that the crowded-field rows are placed among.

    Each row keeps its position and the crowded-field source that
    all_source_match pairs with it. It covers the member regions with
    crowded-field rows and the regions that border them: a crowded-field row
    near a region border can have its gaia_source row across the border.
    """

    name = f"{PROVIDERS.GAIA_LMC_SMC_CROWDED_FIELD}/match"
    table_path = gaia_source.TABLE_PATH
    out_path = f"{CROWDED_PATH}/match"
    columns = ("source_id", "ra", "dec")
    joins: ClassVar[dict[str, tuple[str, ...]]] = {
        "all_source_match": ("source_id", "cf_source_id"),
    }
    select = staticmethod(keep_all)

    def kept_regions(self, regions: Collection[str]) -> set[str]:
        crowded = super().kept_regions(self._table_regions(CROWDED_TABLE))
        return set().union(*(around(region, regions) for region in crowded))


def match_upstream(path: Path) -> dict[str, object]:
    """The upstream files of a match file, from its record."""
    record = read_chunk_record(path)[1]
    return {key: record[key] for key in ("upstream_source", "md5", "size", "joins")}


def match_path(directory: Path, region: str) -> Path:
    return directory / chunk_name(gaia_source.BASE_TABLE, region)


def select_cloud_rows(table: pa.Table, job: ChunkJob) -> tuple[pa.Table, dict]:
    """Keep the rows of the Clouds that are not spurious."""
    cloud = pc.is_in(table["region_name"], value_set=pa.array(CLOUDS))
    spurious = pc.fill_null(table["is_spurious"], False)
    return table.filter(pc.and_(cloud, pc.invert(spurious))), {
        "rows_spurious": pc.sum(pc.and_(cloud, spurious)).as_py() or 0,
    }


def _unit_vectors(table: pa.Table) -> np.ndarray:
    ra, dec = (np.radians(table[name].to_numpy()) for name in ("ra", "dec"))
    return np.column_stack(
        [np.cos(dec) * np.cos(ra), np.cos(dec) * np.sin(ra), np.sin(dec)]
    )


def place_in_gaia_source(
    rows: pa.Table, stars: pa.Table
) -> tuple[pa.Table, dict[str, int]]:
    """Add the `CROWDED_ADDED` columns to crowded-field rows.

    `stars` holds the source_id, ra, dec and paired cf_source_id of the
    gaia_source rows around the crowded-field rows.
    """
    ids = rows["source_id"].combine_chunks()
    own = pc.is_in(ids, value_set=stars["source_id"].combine_chunks())
    pairs = stars.select(["source_id", "cf_source_id"]).filter(
        pc.is_valid(stars["cf_source_id"])
    )
    pairs = pairs.sort_by([("cf_source_id", "ascending"), ("source_id", "ascending")])
    cf_ids = pairs["cf_source_id"].to_numpy()
    first = np.unique(cf_ids, return_index=True)[1]
    paired = pairs.take(pa.array(first))
    at = pc.index_in(ids, value_set=paired["cf_source_id"])
    linked = paired["source_id"].combine_chunks().take(at)
    gaia_source_id = pc.if_else(own, ids, linked)
    nearest = np.full(rows.num_rows, np.nan, np.float32)
    if stars.num_rows and rows.num_rows:
        chord, _ = KDTree(_unit_vectors(stars)).query(_unit_vectors(rows))
        nearest[:] = 2 * np.arcsin(chord / 2) * MAS_PER_RADIAN
    placed = rows.append_column("gaia_source_id", gaia_source_id).append_column(
        "nearest_gaia_source", pa.array(nearest, pa.float32())
    )
    counts: dict[str, int] = {}
    for cloud in CLOUDS:
        of = pc.equal(rows["region_name"], cloud)
        new = pc.and_(of, pc.is_null(gaia_source_id))
        counts[f"rows_{cloud.lower()}"] = pc.sum(of).as_py() or 0
        counts[f"rows_{cloud.lower()}_own_id"] = pc.sum(pc.and_(of, own)).as_py() or 0
        counts[f"rows_{cloud.lower()}_not_in_gaia_source"] = pc.sum(new).as_py() or 0
    return placed, counts


@dataclass(frozen=True)
class CrowdedJob(RegionJob):
    # The regions whose match files the rows are placed among, its own included.
    around: tuple[str, ...] = ()


def reduce_crowded(client: httpx.Client, job: CrowdedJob) -> dict[str, object]:
    """Write the Cloud rows of one region with their gaia_source row."""
    assert job.companion is not None
    table = read_upstream(client, job.upstream, job.region, job.columns, job.exclude)
    kept, detail = job.select(table, job)
    paths = {region: match_path(job.companion, region) for region in job.around}
    stars = ds.dataset(list(paths.values()), format="parquet").to_table()
    kept, counts = place_in_gaia_source(kept, stars)
    stats: dict[str, object] = {
        "source": [f.url for f in job.upstream.files],
        **upstream_record(job),
        "match": {region: match_upstream(path) for region, path in paths.items()},
        "rows_in": table.num_rows,
        **detail,
        **counts,
        "rows_kept": kept.num_rows,
    }
    write_chunk(kept.sort_by("source_id"), stats, job.out)
    return stats


def run_crowded(job: CrowdedJob) -> dict[str, object]:
    """Worker entry point: reduce one region of crowded_field_source."""
    with httpx.Client(
        headers={"User-Agent": job.user_agent}, follow_redirects=True
    ) as client:
        return reduce_crowded(client, job)


class GaiaLmcSmcCrowdedFieldDownloader(MemberRegionsDownloader):
    name = PROVIDERS.GAIA_LMC_SMC_CROWDED_FIELD
    table_path = f"{RELEASE}/{CROWDED_TABLE}"
    out_path = CROWDED_PATH
    columns = CROWDED_COLUMNS
    count_keys = tuple(
        f"rows_{cloud.lower()}{kind}"
        for cloud in CLOUDS
        for kind in ("", "_own_id", "_not_in_gaia_source")
    ) + ("rows_spurious",)
    select = staticmethod(select_cloud_rows)

    def __init__(self, client: httpx.Client) -> None:
        super().__init__(client)
        self.matcher = CrowdedMatchDownloader(client)
        # The regions whose match files each chunk reads.
        self.around: dict[str, tuple[str, ...]] = {}
        # The upstream files of each match file on disk, by region.
        self.match_upstream: dict[str, dict[str, object]] = {}

    def list_chunks(self) -> dict[str, str]:
        sums = super().list_chunks()
        stars = list(self._table_regions(gaia_source.BASE_TABLE))
        self.around = {
            chunk: tuple(sorted(around(region, stars)))
            for chunk, region in self.region.items()
        }
        paths = {
            region: match_path(self.matcher.out_dir, region)
            for regions in self.around.values()
            for region in regions
        }
        self.match_upstream = {
            region: match_upstream(path)
            for region, path in paths.items()
            if path.exists()
        }
        return sums

    def companion(self, chunk: str) -> Path | None:
        return self.matcher.out_dir

    def waits(self, chunk: str) -> bool:
        return super().waits(chunk) or any(
            region not in self.match_upstream for region in self.around[chunk]
        )

    def job(self, chunk: str, md5: str, user_agent: str) -> CrowdedJob:
        region_job = super().job(chunk, md5, user_agent)
        return CrowdedJob(**vars(region_job), around=self.around[chunk])

    def worker(self) -> Callable[..., dict[str, object]]:
        return run_crowded

    def described_columns(self, chunk: str) -> list[Column]:
        upstream = self.files[chunk].files[0]
        header = upstream_columns(self.client, upstream)
        return kept_columns(header, self.columns, self.exclude) + list(CROWDED_ADDED)

    def download(self, limit: int | None = None, **kwargs: object) -> None:
        self.matcher.download()
        super().download(limit, **kwargs)

    def _written(self, chunks: list[str], names: list[str]) -> dict[str, dict]:
        done = super()._written(chunks, names)
        for chunk in list(done):
            current = {r: self.match_upstream.get(r) for r in self.around[chunk]}
            if done[chunk].get("match") != current:
                logger.info("%s: its match files changed, reducing again", chunk)
                del done[chunk]
        return done
