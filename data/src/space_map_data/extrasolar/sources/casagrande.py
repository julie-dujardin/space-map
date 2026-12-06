"""The ages of Casagrande et al. 2011 as an ingest source.

The paper derives the ages of the F, G and K dwarfs of the Geneva-Copenhagen
Survey again, by a Bayesian fit of Teff, absolute magnitude and metallicity to
isochrones. It gives the ages of two sets of isochrones: "Throughout the
paper, BASTI expectation ages and masses are used in the analysis if not
otherwise specified." The age here is that age (`ageEB`), and its bounds are
the 16% and 84% ages (`age16B`, `age84B`).

Only a good age is kept. "The error sigma for any given age is defined as half
difference of the 84 minus 16 percent value and the relative uncertainty as
the ratio of sigma over expectation age." "Throughout the paper, ages are
defined to be good if sigma < 1 Gyr or the relative uncertainty is better
than 25 percent". The paper tests no age against a cluster or a seismic age.

The rows join the Hipparcos rows by HIP number at each ingest. Two components
of a pair with one HIP number are left out. The rows hold no catalogue id in
the registry.

Licence: none of its own was read (the CDS ReadMe does not answer). CDS asks
for the citation: Casagrande et al. 2011, A&A 530, A138.
"""

import logging
from pathlib import Path

import numpy as np
import pyarrow as pa

from space_map_data.download.cds import read_asu_tsv
from space_map_data.extrasolar.sources.hipparcos import one_row_per_hip
from space_map_data.utils.arrays import floats
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

logger = logging.getLogger(__name__)

NAME = "Casagrande et al. 2011"
CASAGRANDE_FILE = (
    SOURCES_CATALOGUES_DIR / "stellar-parameters" / "casagrande-2011" / "catalog.tsv"
)
COLUMNS = ("age_casagrande", "age_casagrande_lower", "age_casagrande_upper")
FIELDS = {"HIP": "hip", "ageEB": "age", "age16B": "lower", "age84B": "upper"}
# A good age: sigma under this many Gyr, or sigma over the age under this.
MAX_SIGMA = 1.0
MAX_RELATIVE = 0.25


def read_stars(path: Path = CASAGRANDE_FILE) -> pa.Table:
    """One row per HIP number with a good age."""
    rows = read_asu_tsv(path, FIELDS)
    age, lower, upper = (floats(rows, name) for name in ("age", "lower", "upper"))
    has_age = np.isfinite(age) & np.isfinite(lower) & np.isfinite(upper)
    sigma = (upper - lower) / 2
    with np.errstate(divide="ignore", invalid="ignore"):
        good = (sigma < MAX_SIGMA) | (sigma / age < MAX_RELATIVE)
    has_hip = rows["hip"].is_valid().to_numpy(zero_copy_only=False)
    keep = has_age & good & has_hip
    logger.info(
        "%s: %d rows, %d with a good age and a HIP number; left out: %d with"
        " no age, %d whose age is not good, %d with no HIP number",
        NAME,
        rows.num_rows,
        int(keep.sum()),
        int((~has_age).sum()),
        int((has_age & ~good).sum()),
        int((has_age & good & ~has_hip).sum()),
    )
    kept = rows.filter(pa.array(keep))
    stars = pa.table(
        {
            "hip": kept["hip"].cast(pa.int64()),
            "age_casagrande": kept["age"].cast(pa.float32()),
            "age_casagrande_lower": kept["lower"].cast(pa.float32()),
            "age_casagrande_upper": kept["upper"].cast(pa.float32()),
        }
    )
    return one_row_per_hip(stars, NAME)
