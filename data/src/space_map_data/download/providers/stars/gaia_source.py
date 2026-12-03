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

import json
import logging
from dataclasses import dataclass
from pathlib import Path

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
        return super().selection() | {
            "min_parallax_over_error": MIN_PARALLAX_OVER_ERROR,
            "nss_origins_without_parallax": NSS_ORIGINS_WITHOUT_PARALLAX,
            "dr3_matches": DR3_MATCHES,
        }

    def is_current(self, stats: dict) -> bool:
        return (
            stats["min_parallax_over_error"] == MIN_PARALLAX_OVER_ERROR
            and stats["nss_origins_without_parallax"]
            == list(NSS_ORIGINS_WITHOUT_PARALLAX)
            and stats.get("dr3_matches") == DR3_MATCHES
        )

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
