"""The bars and mergers that Galaxy Zoo DESI predicts, as a galaxy source.

Walmsley et al. 2023 (MNRAS 526, 4768) predict the votes of Galaxy Zoo
volunteers for the 8.7 M galaxies of the DESI Legacy Imaging Surveys DR8
brighter than r = 19, with a model trained on their votes. The friendly
catalogue gives the predicted fraction of each answer, null where the
volunteers would not reach the question. A row gives:

- `bar`: true where the fractions of a strong and a weak bar add up to over
  GZ_VOTE_MIN.
- `interacting`: true where the fraction of a merger is over GZ_VOTE_MIN.

Only those rows stage, and a value is true or null: the predictions are
estimates, and a better source's flag wins (`tables.REDSHIFT`).

The catalogue names no other catalogue, so a row finds its galaxy within
RADIUS of its position (`centres.py`). Moved 0.5° in declination, 0.075% of
the rows reach a galaxy.

Licence: CC BY 4.0 (`galaxy-structure` manifest).
"""

import logging
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq

from space_map_data.constants.galaxies.families import GZ_VOTE_MIN
from space_map_data.extrasolar.galaxies.sources import centres
from space_map_data.extrasolar.galaxies.sources.centres import Centres, Listed, Values
from space_map_data.extrasolar.tables import GALAXY_ZOO_DESI
from space_map_data.utils.arrays import floats
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

logger = logging.getLogger(__name__)

PATH = (
    SOURCES_CATALOGUES_DIR
    / "galaxy-structure"
    / "galaxy-zoo-desi"
    / "gz_desi_deep_learning_catalog_friendly.parquet"
)
# arcsec.
RADIUS = 2.0
COLUMNS = (
    "dr8_id",
    "ra",
    "dec",
    "bar_strong_fraction",
    "bar_weak_fraction",
    "merging_merger_fraction",
)


def read(path: Path = PATH) -> Listed:
    table = pq.read_table(path, columns=list(COLUMNS))
    bar = (
        np.nan_to_num(floats(table, "bar_strong_fraction"))
        + np.nan_to_num(floats(table, "bar_weak_fraction"))
        > GZ_VOTE_MIN
    )
    merger = floats(table, "merging_merger_fraction") > GZ_VOTE_MIN
    keep = np.flatnonzero(bar | merger)
    logger.info(
        "Galaxy Zoo DESI: of %d galaxies, %d have a bar and %d a merger",
        table.num_rows,
        int(bar.sum()),
        int(merger.sum()),
    )
    return Listed(
        ids=table["dr8_id"].take(keep).to_pylist(),
        ra=floats(table, "ra")[keep],
        dec=floats(table, "dec")[keep],
        values={
            "bar": np.array([True if b else None for b in bar[keep]], object),
            "interacting": np.array(
                [True if m else None for m in merger[keep]], object
            ),
        },
    )


def catalogue(found: Centres, path: Path = PATH) -> Values:
    return Values(centres.source(GALAXY_ZOO_DESI), lambda: read(path), found, RADIUS)
