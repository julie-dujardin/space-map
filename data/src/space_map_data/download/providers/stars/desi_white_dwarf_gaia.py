"""The Gaia DR3 sources near the Gaia DR2 ids of the DESI DR1 white dwarfs.

The DESI DR1 white dwarf catalogue designates a few stars by their Gaia DR2
id. A DR2 id is not a DR3 id, so the extrasolar ingest takes the nearest DR3
source of Gaia's `dr2_neighbourhood` table.

Reads the DESI file of the stellar_remnant_catalogues provider. Writes, below
sources/stars/desi-white-dwarf-gaia/:
- dr2_neighbourhood.csv  the `dr2_neighbourhood` rows of each DR2 id
- metadata.json

Licence: CC BY-NC 3.0 IGO, credit ESA/Gaia/DPAC.
"""

import logging

import httpx

from space_map_data.constants import spacecraft_ids
from space_map_data.constants.manifests import Observer
from space_map_data.constants.providers import PROVIDERS
from space_map_data.download.downloader import DownloadError
from space_map_data.download.providers.exoplanets.gaia import (
    DR2_NEIGHBOURHOOD,
    TAP_URL,
)
from space_map_data.download.providers.exoplanets.inputs import InputReader
from space_map_data.download.providers.exoplanets.tap import tap_join, write_csv
from space_map_data.download.providers.stars import gaia_bulk, gaia_tap
from space_map_data.extrasolar.sources.white_dwarfs import (
    DESI_FILE,
    DESI_NEIGHBOURHOOD,
    desi_dr2_ids,
)

logger = logging.getLogger(__name__)

ID_CHUNK = 1000


class DesiWhiteDwarfGaiaDownloader(InputReader):
    name = PROVIDERS.DESI_WHITE_DWARF_GAIA
    title, page_url = gaia_bulk.DR3
    observers = (Observer(id=spacecraft_ids.GAIA),)

    def __init__(self, client: httpx.Client) -> None:
        super().__init__(client)
        self.inputs = (DESI_FILE,)
        self.out_dir = DESI_NEIGHBOURHOOD.parent
        self.out_dir.mkdir(parents=True, exist_ok=True)

    def download(self, limit: int | None = None, **kwargs: object) -> None:
        self.require_inputs()
        gaia_tap.login(self.client)
        dr2 = desi_dr2_ids()
        logger.info(
            "Sending %d DESI white-dwarf Gaia DR2 ids to the Gaia archive...", len(dr2)
        )
        header, rows = tap_join(
            self.client, TAP_URL, DR2_NEIGHBOURHOOD, "id", "long", dr2, ID_CHUNK
        )
        found = {row[header.index("dr2_source_id")] for row in rows}
        logger.info(
            "Gaia: %d DR3 neighbours for %d of %d DR2 ids; %d without one",
            len(rows),
            len(found),
            len(dr2),
            len(dr2) - len(found),
        )
        if not rows:
            raise DownloadError(f"Gaia gave no DR3 neighbour for {len(dr2)} DR2 ids")
        write_csv(DESI_NEIGHBOURHOOD, header, rows)
        self._save_metadata(
            TAP_URL,
            len(rows),
            complete=True,
            dr2_ids_sent=len(dr2),
            dr2_ids_found=len(found),
        )
