"""The subgiant ages of Xiang & Rix 2022 as an ingest source.

The catalogue gives the ages of 247,104 subgiant stars from LAMOST DR7
spectra, Gaia EDR3 parallaxes and Yonsei-Yale isochrones. "The sample stars
have a median relative age uncertainty of only 7.5% across the age range from
1.5 Gyr to the age of the universe". The paper's cuts made the table: every
row is a star of its subgiant sample, so no row is left out for its values.
The fit sets no prior on the age, so an age can be over the age of the
universe. The bounds are the age ∓ its error.

The table gives a J2000 position and no Gaia id. A row takes the Gaia DR3
source that:
1. lies within 1″ of the position, after the source moves to J2000.0 by its
   own proper motion, and
2. has the parallax that the row's distance gives. The distance is from the
   row's Galactic X, Y, Z, with the Sun at the paper's place (X 8.178 kpc,
   Z 0.01 kpc). The paper's distances come from the same Gaia parallaxes,
   so a source of another distance is another star.
A row with no such source, or with two, is left out. So are two rows that
take one source. Only the positionable stars of DR3 are candidates.

The rows join the Gaia rows by source_id at each ingest. They hold no
catalogue id in the registry.

Licence: none of its own was read (the CDS ReadMe does not answer). CDS asks
for the citation: Xiang & Rix 2022, Nature 603, 599.
"""

import logging
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import astropy.units as u
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
from astropy.coordinates import SkyCoord, search_around_sky

from space_map_data.download.cds import read_asu_tsv
from space_map_data.extrasolar import sky
from space_map_data.extrasolar.sources import gaia, pastel
from space_map_data.utils.arrays import floats
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

logger = logging.getLogger(__name__)

XIANG_RIX_FILE = (
    SOURCES_CATALOGUES_DIR / "stellar-parameters" / "xiang-rix-2022" / "table1.tsv"
)
COLUMNS = (
    "xiang_rix_id",
    "age_xiang_rix",
    "age_xiang_rix_lower",
    "age_xiang_rix_upper",
)
FIELDS = {
    "LAMOST": "spectrum",
    "RAJ2000": "ra",
    "DEJ2000": "dec",
    "Age": "age",
    "e_Age": "age_error",
    "X": "x",
    "Y": "y",
    "Z": "z",
}
EPOCH = 2000.0
MATCH_RADIUS = 1.0
# The place of the Sun in the table's X and Z, in kpc.
SUN_X, SUN_Z = 8.178, 0.01
# Gaia parallax (mas) times the row's distance (kpc) for the same star. Of the
# 232,641 rows with one source within the radius, 99.9% are between 0.68 and
# 1.35, with the median at 0.96.
MIN_PARALLAX_RATIO, MAX_PARALLAX_RATIO = 0.6, 1.4


def distance(x: np.ndarray, y: np.ndarray, z: np.ndarray) -> np.ndarray:
    """The distance from the Sun in kpc of the table's Galactic X, Y, Z."""
    return np.sqrt((x - SUN_X) ** 2 + y**2 + (z - SUN_Z) ** 2)


def candidates(
    ra: np.ndarray, dec: np.ndarray, chunks: list[Path], workers: int = 8
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Every Gaia source within MATCH_RADIUS of each J2000 position: the
    index of the position, the source_id and the parallax in mas."""

    def chunk(job: tuple[Path, np.ndarray]) -> tuple:
        path, at = job
        found = pq.read_table(
            path, columns=["source_id", "ra", "dec", "pmra", "pmdec", "parallax"]
        )
        moved_ra, moved_dec = sky.propagate(
            floats(found, "ra"),
            floats(found, "dec"),
            np.nan_to_num(floats(found, "pmra")),
            np.nan_to_num(floats(found, "pmdec")),
            EPOCH - gaia.DR3_EPOCH,
        )
        a, b, _, _ = search_around_sky(
            SkyCoord(ra[at] * u.deg, dec[at] * u.deg),
            SkyCoord(moved_ra * u.deg, moved_dec * u.deg),
            MATCH_RADIUS * u.arcsec,
        )
        return at[a], found["source_id"].to_numpy()[b], floats(found, "parallax")[b]

    parts = [(np.zeros(0, np.int64), np.zeros(0, np.int64), np.zeros(0))]
    with ThreadPoolExecutor(workers) as pool:
        parts += pool.map(chunk, pastel.chunk_rows(ra, dec, chunks))
    row, source_id, parallax = (np.concatenate(part) for part in zip(*parts))
    return row, source_id, parallax


def match(
    ra: np.ndarray,
    dec: np.ndarray,
    kpc: np.ndarray,
    chunks: list[Path],
    workers: int = 8,
) -> np.ndarray:
    """The Gaia DR3 source of each row, 0 where the row has none."""
    row, source_id, parallax = candidates(ra, dec, chunks, workers)
    ratio = parallax * kpc[row]
    same = (ratio > MIN_PARALLAX_RATIO) & (ratio < MAX_PARALLAX_RATIO)
    near = np.bincount(row, minlength=ra.size)
    agreeing = np.bincount(row[same], minlength=ra.size)
    found = np.zeros(ra.size, np.int64)
    one = agreeing[row] == 1
    found[row[same & one]] = source_id[same & one]
    sources, count = np.unique(found[found > 0], return_counts=True)
    shared = np.isin(found, sources[count > 1])
    found[shared] = 0
    logger.info(
        "Xiang & Rix 2022: %d rows, %d with one Gaia DR3 source; left out: %d"
        " with no source within %s arcsec, %d whose sources have another"
        " parallax, %d with several sources of that parallax, %d that share a"
        " source with another row",
        ra.size,
        int((found > 0).sum()),
        int((near == 0).sum()),
        MATCH_RADIUS,
        int(((near > 0) & (agreeing == 0)).sum()),
        int((agreeing > 1).sum()),
        int(shared.sum()),
    )
    return found


def read_stars(
    chunks: list[Path], workers: int = 8, path: Path = XIANG_RIX_FILE
) -> pa.Table:
    """One row per Gaia DR3 source that a row of the table takes."""
    rows = read_asu_tsv(path, FIELDS)
    kpc = distance(floats(rows, "x"), floats(rows, "y"), floats(rows, "z"))
    source_id = match(floats(rows, "ra"), floats(rows, "dec"), kpc, chunks, workers)
    kept = rows.filter(pa.array(source_id > 0))
    age, error = floats(kept, "age"), floats(kept, "age_error")
    return pa.table(
        {
            "source_id": pa.array(source_id[source_id > 0]),
            "xiang_rix_id": kept["spectrum"],
            "age_xiang_rix": pa.array(age, pa.float32()),
            "age_xiang_rix_lower": pa.array(
                age - error, pa.float32(), from_pandas=True
            ),
            "age_xiang_rix_upper": pa.array(
                age + error, pa.float32(), from_pandas=True
            ),
        }
    )
