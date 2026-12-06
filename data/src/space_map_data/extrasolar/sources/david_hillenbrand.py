"""The ages of early-type stars of David & Hillenbrand 2015 as an ingest
source.

Table 5 gives the ages of 3,493 field stars from Strömgren photometry and
PARSEC isochrones, as the posterior of a Bayesian fit. The paper keeps "only
B0-F5 stars belonging to luminosity classes IV, V, because this is the range
for which our method has been shown to work with high fidelity", so every row
of the table is inside that range. The paper names no single age. The age here
is the median of the posterior (`Agemed`) with the 68% interval as its bounds.

`age_david_hillenbrand_interval` is the percentage that the bounds hold: "In
rare instances (for ~5% of the sample), true 68% and 95% confidence intervals
were not obtained due to numerical precision, the star's location near the
edge of the computational grid, or some combination of the two effects. In
these cases the actual confidence interval quoted is noted as a flag".

A star below the main sequence takes the age of the paper's 2D linear
interpolation (`Age2D`), which has no bounds: "The Bayesian age estimates for
stars below the MS are likely to be unrealistically old", "For those stars
below the MS we encourage the use of interpolated ages rather than Bayesian
ages". The paper tells such a star by "log(age/yr)Bayes - log(age/yr)interp >
1.0". A row with no interpolated age above zero cannot take that test and
keeps its Bayesian age.

The ages are in Myr in the table and in Gyr here. The rows join the Hipparcos
rows by HIP number at each ingest. They hold no catalogue id in the registry.

Licence: none of its own was read (the CDS ReadMe does not answer). CDS asks
for the citation: David & Hillenbrand 2015, ApJ 804, 146.
"""

import logging
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from space_map_data.download.cds import read_asu_tsv
from space_map_data.extrasolar.sources.hipparcos import one_row_per_hip
from space_map_data.utils.arrays import floats
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

logger = logging.getLogger(__name__)

NAME = "David & Hillenbrand 2015"
DAVID_FILE = (
    SOURCES_CATALOGUES_DIR
    / "stellar-parameters"
    / "david-hillenbrand-2015"
    / "table5.tsv"
)
COLUMNS = (
    "age_david_hillenbrand",
    "age_david_hillenbrand_lower",
    "age_david_hillenbrand_upper",
    "age_david_hillenbrand_interval",
    "age_david_hillenbrand_interpolated",
)
FIELDS = {
    "HIP": "hip",
    "Agemed": "median",
    "Age68lo": "lower",
    "Age68up": "upper",
    "Age68t": "interval",
    "Age2D": "interpolated",
}
MYR_PER_GYR = 1000.0
# log10 of the Bayesian age over the interpolated age, above which the star
# is below the main sequence.
BELOW_MAIN_SEQUENCE = 1.0


def read_stars(path: Path = DAVID_FILE) -> pa.Table:
    """One row per HIP number with an age."""
    rows = read_asu_tsv(path, FIELDS)
    median, interpolated = floats(rows, "median"), floats(rows, "interpolated")
    has_age = np.isfinite(median)
    with np.errstate(divide="ignore", invalid="ignore"):
        excess = np.log10(median / interpolated)
    below = has_age & (interpolated > 0) & (excess > BELOW_MAIN_SEQUENCE)
    interval = floats(rows, "interval")
    logger.info(
        "%s: %d rows, %d with an age; left out: %d with no solution. %d below"
        " the main sequence take the interpolated age; %d bounds hold less"
        " than 68%%",
        NAME,
        rows.num_rows,
        int(has_age.sum()),
        int((~has_age).sum()),
        int(below.sum()),
        int((has_age & ~below & (interval < 68)).sum()),
    )
    bayesian = pa.array(~below[has_age])
    kept = rows.filter(pa.array(has_age))
    gyr = pa.scalar(MYR_PER_GYR, pa.float64())

    def bound(name: str) -> pa.Array:
        value = pc.divide(kept[name].cast(pa.float64()), gyr)
        return pc.if_else(bayesian, value, pa.scalar(None, pa.float64())).cast(
            pa.float32()
        )

    age = np.where(below, interpolated, median)[has_age] / MYR_PER_GYR
    stars = pa.table(
        {
            "hip": kept["hip"].cast(pa.int64()),
            "age_david_hillenbrand": pa.array(age, pa.float32()),
            "age_david_hillenbrand_lower": bound("lower"),
            "age_david_hillenbrand_upper": bound("upper"),
            "age_david_hillenbrand_interval": pc.if_else(
                bayesian, kept["interval"].cast(pa.int8()), pa.scalar(None, pa.int8())
            ),
            "age_david_hillenbrand_interpolated": pa.array(below[has_age]),
        }
    )
    return one_row_per_hip(stars, NAME)
