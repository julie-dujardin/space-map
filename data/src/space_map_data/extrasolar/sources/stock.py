"""The giant-star ages of Stock, Reffert & Quirrenbach 2018 as an ingest
source.

The catalogue gives Bayesian masses, radii and ages of the 372 giants of the
Lick planet search from PARSEC tracks. A star has two rows: one solution on
the red giant branch (`RGB`) and one on the horizontal branch (`HB`), each
with its probability. "The evolutionary stage is assigned based on its
probability", so the star takes the row of the more probable stage. A star
whose two stages are equally probable is left out.

The age is the mode of the posterior (`logAmode`): "in the case of
multi-modal PDFs, it is less biased towards the center of the range". The
bounds are the 1σ limits of the table, which always hold the mode. A row with
the flag `AM` is left out: its age posterior "has multiple modes and should be
checked before blindly adopting the provided value". So is a row with `AC`,
where the mean age is outside the 1σ interval: "Stellar parameters from PDFs
where this is the case should be regarded with caution." A blank age means
"the determination was not successful".

The paper checks the stages and the masses against asteroseismology. It makes
no check of the ages.

VizieR cuts a flag list at 21 characters and ends it with "...". The flags
of a list keep one order: mass, radius, temperature, age. No cut list of a
more probable stage hides an age flag of a star that is kept.

The ages are log10 of years in the table and Gyr here. The rows join the
Hipparcos rows by HIP number at each ingest. They hold no catalogue id in the
registry.

Licence: none of its own was read (the CDS ReadMe does not answer). CDS asks
for the citation: Stock, Reffert & Quirrenbach 2018, A&A 616, A33.
"""

import logging
from pathlib import Path

import numpy as np
import pyarrow as pa

from space_map_data.download.cds import read_asu_tsv
from space_map_data.utils.arrays import floats
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

logger = logging.getLogger(__name__)

NAME = "Stock et al. 2018"
STOCK_FILE = SOURCES_CATALOGUES_DIR / "stellar-parameters" / "stock-2018" / "giants.tsv"
COLUMNS = (
    "age_stock",
    "age_stock_lower",
    "age_stock_upper",
    "stage_stock",
    "stage_probability_stock",
)
FIELDS = {
    "HIP": "hip",
    "Stage": "stage",
    "P": "probability",
    "logAmode": "age",
    "e_logA": "lower",
    "E_logA": "upper",
    "Flag": "flags",
}
# The flags of an age posterior that the paper warns about.
AGE_FLAGS = frozenset({"AM", "AC"})
LOG_YEARS_PER_GYR = 9.0


def read_stars(path: Path = STOCK_FILE) -> pa.Table:
    """One row per HIP number: the age of its more probable stage."""
    rows = read_asu_tsv(path, FIELDS)
    hip = rows["hip"].cast(pa.int64()).to_numpy()
    probability = floats(rows, "probability")
    # The more probable row of each star comes first.
    order = np.lexsort((-probability, hip))
    first = np.r_[True, hip[order][1:] != hip[order][:-1]][: order.size]
    best = order[first]
    count = np.diff(np.r_[np.flatnonzero(first), order.size])
    second = order[np.minimum(np.flatnonzero(first) + 1, order.size - 1)]
    tied = (count > 1) & (probability[second] == probability[best])
    flags = rows["flags"].fill_null("").to_pylist()
    warned = np.array([bool(AGE_FLAGS & set(flags[at].split(","))) for at in best])
    age = floats(rows, "age")[best]
    keep = ~tied & ~warned & np.isfinite(age)
    logger.info(
        "%s: %d rows of %d stars, %d kept; left out: %d with two equally"
        " probable stages, %d with an age flag (AM or AC), %d with no age",
        NAME,
        rows.num_rows,
        best.size,
        int(keep.sum()),
        int(tied.sum()),
        int((~tied & warned).sum()),
        int((~tied & ~warned & ~np.isfinite(age)).sum()),
    )
    kept = rows.take(pa.array(best[keep]))

    def gyr(name: str) -> pa.Array:
        return pa.array(
            10 ** (floats(kept, name) - LOG_YEARS_PER_GYR),
            pa.float32(),
            from_pandas=True,
        )

    return pa.table(
        {
            "hip": kept["hip"].cast(pa.int64()),
            "age_stock": gyr("age"),
            "age_stock_lower": gyr("lower"),
            "age_stock_upper": gyr("upper"),
            "stage_stock": kept["stage"],
            "stage_probability_stock": kept["probability"].cast(pa.float32()),
        }
    )
