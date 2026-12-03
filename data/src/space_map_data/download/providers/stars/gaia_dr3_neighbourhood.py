"""Download the Gaia DR4 table of DR3 neighbours.

`dr3_neighbourhood` pairs each DR4 `gaia_source` source with every DR3
`gaia_source` source within 2 arcsec, after the DR4 position is moved to
J2016.0 by its proper motion. A pair is a `probable_match` when the
separation is under 60 mas and -0.25 <= G(DR4) - G(DR3) <= 0.35. A source
can have 0, 1 or several neighbours on either side.

The table keeps every pair. A DR3 id is claimed for sure only when it has one
probable match and that DR4 source has no other one, so the pairs that are
not probable matches stay too. DR3 sources that are only in DR4's
`all_source_*` tables have no row here.

Writes, below sources/stars/gaia/gdr4/dr3_neighbourhood/:
- dr3_neighbourhood_<region>.parquet   the rows of one region
- columns.json     type, unit and description of each column
- _files.json      the written files, with the size and MD5 of their upstream
- metadata.json

Licence: CC BY-NC 3.0 IGO, credit ESA/Gaia/DPAC.
https://www.cosmos.esa.int/web/gaia-users/license
"""

from space_map_data.constants.providers import PROVIDERS
from space_map_data.download.providers.stars.gaia_bulk import keep_all
from space_map_data.download.providers.stars.gaia_dr4 import (
    RELEASE,
    RegionTableDownloader,
)

TABLE_PATH = f"{RELEASE}/dr3_neighbourhood"
COLUMNS = (
    "source_id",
    "dr3_source_id",
    "angular_distance",
    "magnitude_difference",
    "proper_motion_propagation",
    "probable_match",
)


class GaiaDr3NeighbourhoodDownloader(RegionTableDownloader):
    name = PROVIDERS.GAIA_DR3_NEIGHBOURHOOD
    table_path = TABLE_PATH
    columns = COLUMNS
    select = staticmethod(keep_all)
