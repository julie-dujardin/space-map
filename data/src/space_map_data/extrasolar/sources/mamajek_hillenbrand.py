"""The activity ages of Mamajek & Hillenbrand 2008 as an ingest source.

Table 13 gives the ages of the 100 nearest solar-type dwarfs from their
chromospheric activity, log R'HK. `tau2` is the age: the activity gives a
rotation period through the Rossby number, and the period gives an age through
the paper's gyrochronology relation. "The final column of ages tau2 are the
preferred age estimates."

The calibration holds for "F7-K2 dwarfs (0.5 < B-V < 0.9 mag)", "the color
region where both the R'HK calculations and revised gyrochronology relations
are constrained". The table omits evolved stars. A very active star is left
out: "the uncertainties in the inferred ages for the very active stars (log
R'HK > -4.3) are large (~1 dex)". A row whose age is a limit is left out too.

The table gives no error, so an age has no bounds. The paper gives only a
typical one: "A conservative estimate of the typical age uncertainty is ~50%
for the preferred ages tau2 of the lower activity stars."

The rows join the Hipparcos rows by HIP number at each ingest. They hold no
catalogue id in the registry.

Licence: none of its own was read (the CDS ReadMe does not answer). CDS asks
for the citation: Mamajek & Hillenbrand 2008, ApJ 687, 1264.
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

NAME = "Mamajek & Hillenbrand 2008"
MAMAJEK_FILE = (
    SOURCES_CATALOGUES_DIR
    / "stellar-parameters"
    / "mamajek-hillenbrand-2008"
    / "table13.tsv"
)
COLUMNS = (
    "age_mamajek_hillenbrand",
    "bv_mamajek_hillenbrand",
    "rhk_mamajek_hillenbrand",
)
FIELDS = {
    "HIP": "hip",
    "B-V": "bv",
    "logR'HK": "rhk",
    "l_tau2": "limit",
    "tau2": "age",
}
# The B - V range of the calibration, both ends excluded.
MIN_BV, MAX_BV = 0.5, 0.9
# log R'HK from here up is a very active star.
VERY_ACTIVE = -4.3


def read_stars(path: Path = MAMAJEK_FILE) -> pa.Table:
    """One row per HIP number with an age inside the paper's calibration."""
    rows = read_asu_tsv(path, FIELDS)
    bv, rhk, age = floats(rows, "bv"), floats(rows, "rhk"), floats(rows, "age")
    in_colour = (bv > MIN_BV) & (bv < MAX_BV)
    quiet = rhk < VERY_ACTIVE
    measured = rows["limit"].is_null().to_numpy(zero_copy_only=False)
    has_hip = rows["hip"].is_valid().to_numpy(zero_copy_only=False)
    keep = in_colour & quiet & measured & np.isfinite(age) & has_hip
    logger.info(
        "%s: %d rows, %d kept; left out: %d outside %s < B-V < %s, %d with"
        " log R'HK >= %s, %d with an age limit, %d with no age, %d with no HIP"
        " number",
        NAME,
        rows.num_rows,
        int(keep.sum()),
        int((~in_colour).sum()),
        MIN_BV,
        MAX_BV,
        int((in_colour & ~quiet).sum()),
        VERY_ACTIVE,
        int((in_colour & quiet & ~measured).sum()),
        int((in_colour & quiet & measured & ~np.isfinite(age)).sum()),
        int((in_colour & quiet & measured & np.isfinite(age) & ~has_hip).sum()),
    )
    kept = rows.filter(pa.array(keep))
    age = age[keep]
    stars = pa.table(
        {
            "hip": kept["hip"].cast(pa.int64()),
            "age_mamajek_hillenbrand": pa.array(age, pa.float32()),
            "bv_mamajek_hillenbrand": kept["bv"].cast(pa.float32()),
            "rhk_mamajek_hillenbrand": kept["rhk"].cast(pa.float32()),
        }
    )
    return one_row_per_hip(stars, NAME)
