"""Download the Gaia DR4 non-single-star tables of the positionable stars.

- `nss_two_body_orbit`: one row per orbit solution. An astrometric solution
  gives the orbit of the light centre with its orientation on the sky. A
  spectroscopic or eclipsing solution does not.
- `nss_acceleration_astro`: astrometry with an acceleration term. Like
  `nss_two_body_orbit`, it holds the parallax of the `gaia_source` rows that
  a DR4 known issue left without one.
- `nss_masses`: the masses of the two stars, and for some the flux ratio,
  for a part of the orbit solutions.
- `nss_resolved_pair`: the joint astrometry of two resolved sources that are
  physically bound. A row names a primary and a secondary source.
- `nss_multiplicity`: each source that the resolved-pair processing paired,
  with the sources of all its pairs (up to 20 within 4 arcsec). Most of these
  pairs are not bound.

Each provider keeps every column, and the rows of the stars that
`gaia_source` kept. A resolved pair stays when either of its sources is kept.
Its row is in the region of its primary. `stars_elsewhere` counts the kept
secondaries of another region, which `stars_without_row` of their own region
also counts.

Writes, below sources/stars/gaia/gdr4/<table>/:
- <table>_<region>.parquet   the kept rows of one region
- columns.json     type, unit and description of each column
- _files.json      the written files, with the size and MD5 of their upstream
- metadata.json

Licence: CC BY-NC 3.0 IGO, credit ESA/Gaia/DPAC.
https://www.cosmos.esa.int/web/gaia-users/license
"""

import pyarrow as pa

from space_map_data.constants.providers import PROVIDERS
from space_map_data.download.providers.stars.gaia_bulk import ChunkJob
from space_map_data.download.providers.stars.gaia_dr4 import RELEASE
from space_map_data.download.providers.stars.gaia_source import (
    KeptStarsDownloader,
    keep_rows_of_stars,
)


def select_kept_pairs(table: pa.Table, job: ChunkJob) -> tuple[pa.Table, dict]:
    return keep_rows_of_stars(table, job, "source_id_secondary")


class GaiaNssTwoBodyOrbitDownloader(KeptStarsDownloader):
    name = PROVIDERS.GAIA_NSS_TWO_BODY_ORBIT
    table_path = f"{RELEASE}/nss_two_body_orbit"


class GaiaNssAccelerationAstroDownloader(KeptStarsDownloader):
    name = PROVIDERS.GAIA_NSS_ACCELERATION_ASTRO
    table_path = f"{RELEASE}/nss_acceleration_astro"


class GaiaNssMassesDownloader(KeptStarsDownloader):
    name = PROVIDERS.GAIA_NSS_MASSES
    table_path = f"{RELEASE}/nss_masses"


class GaiaNssResolvedPairDownloader(KeptStarsDownloader):
    name = PROVIDERS.GAIA_NSS_RESOLVED_PAIR
    table_path = f"{RELEASE}/nss_resolved_pair"
    count_keys = ("stars", "stars_without_row", "stars_elsewhere")
    select = staticmethod(select_kept_pairs)


class GaiaNssMultiplicityDownloader(KeptStarsDownloader):
    name = PROVIDERS.GAIA_NSS_MULTIPLICITY
    table_path = f"{RELEASE}/nss_multiplicity"
