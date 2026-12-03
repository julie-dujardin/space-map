"""Download the positionable stars of Gaia DR4.

A star is positionable when its parallax is more than 5 times the parallax
error. DR4 has two main tables to take them from:
- `gaia_source` (2.0 billion sources) has the sources with good astrometry
  and good photometry. Its values are the best of all DPAC modules, so it
  also holds sources from the source-environment and crowded-field pipelines.
- `all_source_astrometry` (2.79 billion sources) has every source of the
  main source list, with flags in place of a quality cut. Its photometry,
  radial velocities and flags are in other tables of the same regions.

`BASE_TABLE` picks one. Each base also takes columns from other tables of
the same region (`BASES`). The flags (`all_source_flags`) are joined to both.
The positions are at J2017.5 (`ref_epoch`).

The gaia_source rows of `NSS_ORIGINS_WITHOUT_PARALLAX` with no parallax are
kept too. They are not positionable until their astrometry is filled in.
So are the rows whose probable DR3 match in the region's `dr3_neighbourhood`
file is a positionable DR3 star (`gaia_dr3_source`): only such a star can hold
one of our IDs, and a certain match lets that ID survive a weak DR4 parallax.
A region waits for its neighbourhood file, and the run needs `gaia_dr3_source`
complete.

`KeptStarsDownloader` is the base of the providers that keep the rows of
another DR4 table for the stars kept here.

Writes, below sources/stars/gaia/gdr4/:
- <base>/<base>_<region>.parquet   the kept rows of one region
- <base>/columns.json     type, unit and description of each column
- <base>/_files.json      the written files, with the size and MD5 of their
                          upstream
- <base>/metadata.json
- the notes of the release (*.txt), at their path below it

Licence: CC BY-NC 3.0 IGO, credit ESA/Gaia/DPAC.
https://www.cosmos.esa.int/web/gaia-users/license
"""

import hashlib
import json
import logging
from collections import defaultdict
from collections.abc import Container
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import reduce
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from space_map_data.constants.providers import PROVIDERS
from space_map_data.download.downloader import DownloadError
from space_map_data.download.providers.stars import (
    gaia_bulk,
    gaia_dr3,
    gaia_dr3_neighbourhood,
)
from space_map_data.download.providers.stars.gaia_bulk import (
    MIN_PARALLAX_OVER_ERROR,
    ChunkJob,
)
from space_map_data.download.providers.stars.gaia_dr3_source import (
    GaiaDr3SourceDownloader,
)
from space_map_data.download.providers.stars.gaia_dr4 import (
    RELEASE,
    RegionTableDownloader,
    by_region,
    fetch_release_notes,
    region_of,
)

logger = logging.getLogger(__name__)

ASTROMETRY = (
    "source_id",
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
    # Enough to apply a published astrometric quality filter later.
    "unreliable_astrometry",
    "ruwe",
    "astrometric_params",
    "astrometric_excess_noise",
    "astrometric_sigma5d_max",
    "visibility_periods_used",
    "ipd_frac_multi_peak",
    "ipd_gof_harmonic_amplitude",
    "blended",
    # The parallax zero-point correction, and its inputs.
    "tentative_parallax_bias",
    "nu_eff_used_in_astrometry",
    "pseudocolour",
)
PHOTOMETRY = (
    "phot_g_mean_mag",
    "phot_bp_mean_mag",
    "phot_rp_mean_mag",
    "phot_g_mean_flux_over_error",
    "phot_bp_mean_flux_over_error",
    "phot_rp_mean_flux_over_error",
)
SPECTROSCOPY = (
    "rv_nb_transits",
    "rv_expected_sig_to_noise",
    "has_systemic_rv",
    "vbroad",
    "vbroad_error",
    "grvs_mag",
    "grvs_mag_error",
)
FLAGS = (
    "source_id",
    "non_single_star",
    "in_qso_candidates",
    "in_galaxy_candidates",
    "has_xp",
    "has_rvs",
    "has_epoch_photometry",
    "has_epoch_rv",
)

# The `*_origin` columns name the table that gave each group of values.
GAIA_SOURCE_COLUMNS = (
    *ASTROMETRY,
    "astrometry_origin",
    *PHOTOMETRY,
    "unreliable_g_photometry",
    "g_photometry_origin",
    "colour_origin",
    "radial_velocity",
    "radial_velocity_error",
    "radial_velocity_origin",
    *SPECTROSCOPY,
    "vbroad_origin",
    "phot_variable_flag",
    "classprob_dsc_combmod_quasar",
    "classprob_dsc_combmod_galaxy",
    "classprob_dsc_combmod_star",
    # One module's values per star. The other GSP-Phot columns are in ap_xp.
    "ap_origin",
    "teff",
    "logg",
    "mh",
    "distance_gspphot",
    "extinction_origin",
    "ag",
    "ebpminrp",
)
ALL_SOURCE_ASTROMETRY_COLUMNS = (
    *ASTROMETRY,
    "in_gaia_source",
    "quality_flag",
    "spurious_class",
    "astro_pipeline",
    "duplicated_source",
)


@dataclass(frozen=True)
class Base:
    columns: tuple[str, ...]
    joins: dict[str, tuple[str, ...]]


BASES = {
    "gaia_source": Base(GAIA_SOURCE_COLUMNS, {"all_source_flags": FLAGS}),
    "all_source_astrometry": Base(
        ALL_SOURCE_ASTROMETRY_COLUMNS,
        {
            "all_source_photometry": ("source_id", *PHOTOMETRY, "unreliable_g"),
            "all_source_rvs": (
                "source_id",
                "radial_velocity_sys",
                "radial_velocity_sys_error",
                "radial_velocity_single",
                "radial_velocity_single_error",
                *SPECTROSCOPY,
            ),
            "all_source_flags": FLAGS,
        },
    ),
}
# gaia_source: its rows passed DPAC's astrometric and photometric cuts.
BASE_TABLE = "gaia_source"
TABLE_PATH = f"{RELEASE}/{BASE_TABLE}"


# A DR4 known issue leaves about 3.5 million gaia_source rows of these
# astrometry origins without parallax and proper motion. The values are in the
# named NSS tables, so the rows stay for a later fill.
NSS_ORIGINS_WITHOUT_PARALLAX = ("nss_acceleration_astro", "nss_two_body_orbit")
# Which DR4 rows below the cut stay for their DR3 match.
DR3_MATCHES = "probable, positionable in gaia_dr3_source"


def dr3_chunks() -> tuple[np.ndarray, list[Path]]:
    """The DR3 positionable chunks, sorted, and the first level-8 pixel of each."""
    directory = gaia_bulk.OUT_DIR / gaia_dr3.TABLE_PATH
    chunks = sorted(
        (gaia_dr3.pixel_range(path.name)[0], path)
        for path in directory.glob(f"{gaia_dr3.CHUNK_PREFIX}*.parquet")
    )
    return np.array([first for first, _ in chunks], np.int64), [p for _, p in chunks]


def dr3_matched(pairs: Path) -> pa.Array:
    """The DR4 sources of a region whose probable DR3 match is positionable in DR3.

    Only the DR3 chunks that hold the matched ids are read, so a worker holds
    a few of them, not all 192 million DR3 ids. "Certain" also needs the DR3
    id to have no other probable match anywhere in the table, which one region
    cannot tell; the ingest checks that, so this keeps a superset.
    """
    probable = pq.read_table(
        pairs,
        columns=["source_id", "dr3_source_id"],
        filters=pc.field("probable_match"),
    )
    dr3_ids = probable["dr3_source_id"].combine_chunks()
    starts, chunks = dr3_chunks()
    pixels = np.unique(dr3_ids.to_numpy() >> gaia_dr3.PIXEL_SHIFT)
    held = np.unique(np.searchsorted(starts, pixels, side="right") - 1)
    positionable = [pa.array([], pa.int64())] + [
        pq.read_table(chunks[i], columns=["source_id"])["source_id"].combine_chunks()
        for i in held[held >= 0]
    ]
    keep = pc.is_in(dr3_ids, value_set=pa.concat_arrays(positionable))
    return probable["source_id"].filter(keep).combine_chunks()


def select_positionable(
    table: pa.Table, job: ChunkJob
) -> tuple[pa.Table, dict[str, object]]:
    """Keep the positionable rows, and the NSS rows that lack a parallax."""
    keep = pc.field("parallax_over_error") > MIN_PARALLAX_OVER_ERROR
    nss_hole = pc.scalar(False)
    if "astrometry_origin" in table.column_names:
        nss_hole = pc.field("parallax").is_null() & pc.field("astrometry_origin").isin(
            NSS_ORIGINS_WITHOUT_PARALLAX
        )
    matched = pc.scalar(False)
    if job.companion is not None:
        matched = pc.field("source_id").isin(dr3_matched(job.companion))
    positioned = table.filter(keep | nss_hole).num_rows
    kept = table.filter(keep | nss_hole | matched)
    holes = table.filter(nss_hole).num_rows
    without_parallax = table["parallax"].null_count
    unpositioned = kept.num_rows - positioned
    return kept, {
        "rows_without_parallax": without_parallax - holes,
        "rows_nss_without_parallax": holes,
        "rows_below_threshold": table.num_rows - without_parallax - positioned + holes,
        "rows_dr3_matched_unpositioned": unpositioned,
        "min_parallax_over_error": MIN_PARALLAX_OVER_ERROR,
        "nss_origins_without_parallax": list(NSS_ORIGINS_WITHOUT_PARALLAX),
        "dr3_matches": DR3_MATCHES,
    }


def star_selection() -> dict[str, object]:
    """The settings that decide which stars `gaia_source` keeps."""
    return {
        "min_parallax_over_error": MIN_PARALLAX_OVER_ERROR,
        "nss_origins_without_parallax": list(NSS_ORIGINS_WITHOUT_PARALLAX),
        "dr3_matches": DR3_MATCHES,
    }


def is_star_selection(record: dict) -> bool:
    return {key: record.get(key) for key in star_selection()} == star_selection()


class GaiaSourceDownloader(RegionTableDownloader):
    name = PROVIDERS.GAIA_SOURCE
    table_path = TABLE_PATH
    columns = BASES[BASE_TABLE].columns
    joins = BASES[BASE_TABLE].joins
    count_keys = (
        "rows_without_parallax",
        "rows_nss_without_parallax",
        "rows_below_threshold",
        "rows_dr3_matched_unpositioned",
    )
    select = staticmethod(select_positionable)

    def __init__(self, client: httpx.Client) -> None:
        super().__init__(client)
        self.pairs: dict[str, Path] = {}

    def list_chunks(self) -> dict[str, str]:
        # A partial DR3 table would drop the DR3 matches of its missing chunks.
        if not GaiaDr3SourceDownloader(self.client).is_complete(None):
            raise DownloadError("gaia_dr3_source is not complete: run it first")
        self.pairs = neighbourhood_files()
        return super().list_chunks()

    def companion(self, chunk: str) -> Path | None:
        return self.pairs.get(self.region[chunk])

    def waits(self, chunk: str) -> bool:
        companion = self.companion(chunk)
        return super().waits(chunk) or companion is None or not companion.exists()

    def selection(self) -> dict[str, object]:
        return super().selection() | star_selection()

    def is_current(self, stats: dict) -> bool:
        return is_star_selection(stats)

    def download(self, limit: int | None = None, **kwargs: object) -> None:
        fetch_release_notes(self.client, gaia_bulk.OUT_DIR / RELEASE)
        super().download(limit, **kwargs)


def neighbourhood_files() -> dict[str, Path]:
    """The `dr3_neighbourhood` file of each region, none before its download."""
    directory = gaia_bulk.OUT_DIR / gaia_dr3_neighbourhood.TABLE_PATH
    listing = directory / "_files.json"
    if not listing.exists():
        return {}
    names = json.loads(listing.read_text())
    return {
        region: directory / name
        for region, name in by_region("dr3_neighbourhood", names).items()
    }


# A source_id holds the nested level-12 HEALPix pixel of its source above bit 35.
PIXEL_SHIFT = 35
PIXEL_LEVEL = 12


def stars_dir() -> Path:
    return gaia_bulk.OUT_DIR / TABLE_PATH


def star_files(directory: Path | None = None) -> dict[str, Path]:
    """The file that `gaia_source` writes for each region, in `directory` or
    in `stars_dir()`."""
    directory = directory or stars_dir()
    listing = directory / "_files.json"
    if not listing.exists():
        raise DownloadError(f"{listing} is missing: run gaia_source first")
    names = json.loads(listing.read_text())
    return {
        region: directory / name
        for region, name in by_region(BASE_TABLE, names).items()
    }


def star_records(files: dict[str, Path]) -> dict[str, dict]:
    """The record of each `gaia_source` file on disk, by region."""
    present = {region: path for region, path in files.items() if path.exists()}
    with ThreadPoolExecutor(32) as pool:
        records = pool.map(gaia_bulk.read_chunk_record, present.values())
    return {region: record for region, (_, record) in zip(present, records)}


def stars_complete() -> bool:
    metadata = stars_dir() / "metadata.json"
    return (
        metadata.exists() and json.loads(metadata.read_text()).get("complete") is True
    )


def stars_upstream(record: dict) -> dict[str, object]:
    """The upstream file of a `gaia_source` region, from its record."""
    return {"md5": record["md5"], "size": record["size"]}


def stars_digest(records: dict[str, dict]) -> str:
    """A hash of the upstream file of each `gaia_source` region on disk."""
    upstream = {region: stars_upstream(record) for region, record in records.items()}
    return hashlib.sha256(json.dumps(upstream, sort_keys=True).encode()).hexdigest()


def current_stars_digest(directory: Path | None = None) -> str:
    """`stars_digest` of the `gaia_source` files on disk, in `directory` or in
    `stars_dir()`. A KeptStars table is current when its metadata holds it."""
    return stars_digest(star_records(star_files(directory)))


def read_stars(path: Path) -> tuple[pa.Array, dict]:
    """The source ids of a region that `gaia_source` wrote, and its record."""
    stars = pq.read_table(path, columns=["source_id"])
    record = json.loads(stars.schema.metadata[gaia_bulk.STATS_KEY])
    return stars["source_id"].combine_chunks(), record


def region_of_source(source_id: int, regions: Container[str]) -> str | None:
    """The region of `regions` that holds a source, None if none does."""
    pixel = source_id >> PIXEL_SHIFT
    name = f"{pixel >> 2 * PIXEL_LEVEL:X}"
    for level in range(1, PIXEL_LEVEL + 1):
        name += str(pixel >> 2 * (PIXEL_LEVEL - level) & 3)
        if name in regions:
            return name
    return None


def stars_elsewhere(
    ids: pa.ChunkedArray, stars: pa.Array, region: str, files: dict[str, Path]
) -> tuple[pa.Array, dict[str, object]]:
    """The `ids` that `gaia_source` kept in a region other than `region`.

    Also the upstream file of each region read, None for one not written yet.
    """
    others: dict[str, list[int]] = defaultdict(list)
    outside = ids.filter(pc.invert(pc.is_in(ids, value_set=stars)))
    for source_id in pc.unique(outside).drop_null().to_pylist():
        other = region_of_source(source_id, files)
        if other is not None and other != region:
            others[other].append(source_id)
    found = [pa.array([], pa.int64())]
    upstream: dict[str, object] = {}
    for other, candidates in others.items():
        if not files[other].exists():
            upstream[other] = None
            continue
        kept, record = read_stars(files[other])
        upstream[other] = stars_upstream(record)
        array = pa.array(candidates, pa.int64())
        found.append(array.filter(pc.is_in(array, value_set=kept)))
    return pa.concat_arrays(found), upstream


def keep_rows_of_stars(
    table: pa.Table, job: ChunkJob, secondary: str | None = None
) -> tuple[pa.Table, dict[str, Any]]:
    """Keep the rows whose source_id names a star of the region.

    With `secondary`, a row also stays when that column names a star that
    `gaia_source` kept in any region.
    """
    assert job.companion is not None
    region = region_of(job.companion.relative_to(stars_dir()).as_posix())
    stars, record = read_stars(job.companion)
    upstream: dict[str, object] = {region: stars_upstream(record)}
    value_sets = {"source_id": stars}
    elsewhere = None
    if secondary is not None:
        elsewhere, read = stars_elsewhere(table[secondary], stars, region, star_files())
        upstream |= read
        value_sets[secondary] = pa.concat_arrays([stars, elsewhere])
    kept = table.filter(
        reduce(
            pc.or_,
            (pc.is_in(table[key], value_set=ids) for key, ids in value_sets.items()),
        )
    )
    found = pa.concat_arrays([kept[key].combine_chunks() for key in value_sets])
    with_row = pc.sum(pc.is_in(stars, value_set=found)).as_py() or 0
    stats: dict[str, Any] = {
        "stars": len(stars),
        "stars_without_row": len(stars) - with_row,
        "stars_upstream": upstream,
        **{key: record[key] for key in star_selection()},
    }
    if elsewhere is not None:
        stats["stars_elsewhere"] = len(elsewhere)
    return kept, stats


def select_kept_stars(table: pa.Table, job: ChunkJob) -> tuple[pa.Table, dict]:
    return keep_rows_of_stars(table, job)


class KeptStarsDownloader(RegionTableDownloader):
    """Reduce a DR4 table to the rows of the stars that `gaia_source` kept.

    A region reads the file of the same region that `gaia_source` wrote, and
    waits until that file is there. It records the star selection and the
    upstream file of each `gaia_source` file it read, and is reduced again
    when one of them changes. The table is complete only for the
    `gaia_source` files it was reduced from.

    ESA's CDN may have no file for an empty region. So without a full
    `_MD5SUM.txt`, its listing is also final when `gaia_source` is complete
    and the table lists the same files as at the previous run. The DZA
    manifest names every region.
    """

    count_keys = ("stars", "stars_without_row")
    select = staticmethod(select_kept_stars)

    def __init__(self, client: httpx.Client) -> None:
        super().__init__(client)
        self.stars: dict[str, Path] = {}
        # The record of each gaia_source file on disk, by region.
        self.star_records: dict[str, dict] = {}
        # The listing of the previous run, None before the first.
        self.previous_files: dict[str, list] | None = None

    def list_chunks(self) -> dict[str, str]:
        self.stars = star_files()
        self.star_records = star_records(self.stars)
        other = [r for r in self.star_records.values() if not is_star_selection(r)]
        if other:
            raise DownloadError(
                f"{len(other)} gaia_source regions are from another star "
                "selection: run gaia_source first"
            )
        listing = self.out_dir / "_files.json"
        if listing.exists():
            self.previous_files = json.loads(listing.read_text())
        return super().list_chunks()

    def listing_is_final(self) -> bool:
        if super().listing_is_final():
            return True
        listed = {name: [f.size, f.md5] for name, f in self.files.items()}
        return (
            self.manifest is None and stars_complete() and listed == self.previous_files
        )

    def companion(self, chunk: str) -> Path | None:
        return self.stars.get(self.region[chunk])

    def waits(self, chunk: str) -> bool:
        return super().waits(chunk) or self.region[chunk] not in self.star_records

    def selection(self) -> dict[str, object]:
        return super().selection() | {"stars": TABLE_PATH, **star_selection()}

    def is_current(self, stats: dict) -> bool:
        return is_star_selection(stats)

    def is_complete(self, limit: int | None) -> bool:
        if not super().is_complete(limit) or not (stars_dir() / "_files.json").exists():
            return False
        recorded = json.loads(self.metadata_file.read_text()).get("stars_digest")
        return recorded == current_stars_digest()

    def _upstream(self, region: str) -> dict[str, object] | None:
        record = self.star_records.get(region)
        return None if record is None else stars_upstream(record)

    def _written(self, chunks: list[str], names: list[str]) -> dict[str, dict]:
        current: dict[str, dict] = {}
        for chunk, stats in super()._written(chunks, names).items():
            if self.waits(chunk):
                continue
            read = stats["stars_upstream"]
            if all(self._upstream(region) == read[region] for region in read):
                current[chunk] = stats
            else:
                logger.info(
                    "%s: gaia_source rewrote a region it read, reducing again", chunk
                )
        return current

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
            stars_digest=stars_digest(self.star_records),
            **extra,
        )

    def download(self, limit: int | None = None, **kwargs: object) -> None:
        super().download(limit, **kwargs)
        waiting = sorted(
            region for region in self.region.values() if region not in self.star_records
        )
        if waiting:
            raise DownloadError(
                f"{len(waiting)} regions wait for their gaia_source file "
                f"({', '.join(waiting[:10])}); a later run reduces them"
            )
