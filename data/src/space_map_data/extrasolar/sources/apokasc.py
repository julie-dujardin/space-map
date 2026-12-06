"""APOKASC-3 (Pinsonneault et al. 2025) as an ingest source.

APOKASC-3 gives asteroseismic masses, radii and ages of the red giants of the
Kepler field, from Kepler light curves and APOGEE spectra. Table 4 holds the
recommended values. A row has an age only in the Gold and Silver samples:
"numax must be between 1 and 220 muHz, the source must not be flagged as a
background source or one with poor asteroseismic measurements, and it must
have a valid spectroscopic solution". The paper does not recommend the
scaling relations under 1 µHz, and the table gives those stars no age.

`AgeCat` names the state that the recommended age is for. A star of the lower
red giant branch (`RGB`) or of the red clump (`RC`) has one age, "inferred
from models for the appropriate state only". A luminous giant that can be on
the red giant branch or the asymptotic giant branch (`RGB_AGB`) has an age for
each state, as has a star between the clump and the branch (`RC/RGB`). Such a
star has no single age and is left out.

The bounds are the age with the table's lower and upper error. An upper error
of 99 is the table's fill value, so that age has no upper bound. The table
sets no prior on the age, so an age can be over the age of the universe.

The rows join the Gaia rows by the table's Gaia DR3 id at each ingest. They
hold no catalogue id in the registry.

Licence: none of its own was read (the CDS ReadMe does not answer). CDS asks
for the citation: Pinsonneault et al. 2025, ApJS 276, 69.
"""

import logging
from pathlib import Path

import numpy as np
import pyarrow as pa

from space_map_data.download.cds import read_asu_tsv
from space_map_data.utils.arrays import floats
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

logger = logging.getLogger(__name__)

APOKASC_FILE = (
    SOURCES_CATALOGUES_DIR / "stellar-parameters" / "apokasc-3" / "table4.tsv"
)
COLUMNS = (
    "apokasc3_id",
    "age_apokasc3",
    "age_apokasc3_lower",
    "age_apokasc3_upper",
    "state_apokasc3",
    "category_apokasc3",
    "numax_apokasc3",
)
# The age columns of each `AgeCat` with one age: value, lower and upper error.
AGE_COLUMNS = {
    "RGB": ("AgeRGB", "e_AgeRGB", "E_AgeRGB"),
    "RC": ("AgeRC", "e_AgeRC", "E_AgeRC"),
}
NO_AGE = "NONE"
NO_UPPER_ERROR = 99.0
FIELDS = {
    "KIC": "kic",
    "GaiaDR3": "source_id",
    "AgeCat": "age_class",
    "CatTab": "category",
    "Numax": "numax",
    **{label: label for labels in AGE_COLUMNS.values() for label in labels},
}


def read_stars(path: Path = APOKASC_FILE) -> pa.Table:
    """One row per Gaia DR3 source with a recommended age of one state."""
    rows = read_asu_tsv(path, FIELDS)
    age_class = np.array(rows["age_class"].to_pylist(), object)
    age = np.full(rows.num_rows, np.nan)
    lower = np.full(rows.num_rows, np.nan)
    upper = np.full(rows.num_rows, np.nan)
    for name, (value, low, high) in AGE_COLUMNS.items():
        of_class = age_class == name
        age[of_class] = floats(rows, value)[of_class]
        lower[of_class] = (floats(rows, value) + floats(rows, low))[of_class]
        error = floats(rows, high)
        error = np.where(error == NO_UPPER_ERROR, np.nan, error)
        upper[of_class] = (floats(rows, value) + error)[of_class]
    source_id = floats(rows, "source_id")
    single = np.isin(age_class, list(AGE_COLUMNS))
    keep = single & np.isfinite(age) & (source_id > 0)
    logger.info(
        "APOKASC-3: %d rows, %d with an age of one state and a Gaia DR3 id;"
        " left out: %d with no recommended age, %d with an age for each of two"
        " states, %d of one state with no age, %d with no Gaia DR3 id",
        rows.num_rows,
        int(keep.sum()),
        int((age_class == NO_AGE).sum()),
        int((~single & (age_class != NO_AGE)).sum()),
        int((single & ~np.isfinite(age)).sum()),
        int((single & np.isfinite(age) & ~(source_id > 0)).sum()),
    )
    kept = rows.filter(pa.array(keep))
    return pa.table(
        {
            "source_id": kept["source_id"].cast(pa.int64()),
            "apokasc3_id": kept["kic"].cast(pa.int32()),
            "age_apokasc3": pa.array(age[keep], pa.float32()),
            "age_apokasc3_lower": pa.array(lower[keep], pa.float32(), from_pandas=True),
            "age_apokasc3_upper": pa.array(upper[keep], pa.float32(), from_pandas=True),
            "state_apokasc3": kept["age_class"],
            "category_apokasc3": kept["category"],
            "numax_apokasc3": kept["numax"].cast(pa.float32()),
        }
    )
