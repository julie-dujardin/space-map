"""Download the Minor Planet Center's list of numbered minor planets.

One row per number with the official discovery: date, site and discoverers.
Layout: https://www.minorplanetcenter.net/iau/lists/NumberedMPs000001.html
"""

import gzip
import logging
from datetime import timedelta

import httpx

from space_map_data.constants.providers import PROVIDERS
from space_map_data.download.downloader import Downloader, DownloadError
from space_map_data.ingest.providers.objects.mpc_discoveries import LIST_FILE, parse_row
from space_map_data.utils.paths import DOWNLOAD_DIR

logger = logging.getLogger(__name__)

LIST_URL = "https://www.minorplanetcenter.net/iau/lists/NumberedMPs.txt.gz"

# The list of September 2026 has 895,910 rows, and a number is never withdrawn.
MIN_ROWS = 895_000


class MPCDiscoveriesDownloader(Downloader):
    name = PROVIDERS.MPC_DISCOVERIES
    # The list grows with each batch of Minor Planet Circulars.
    max_age = timedelta(days=30)

    def __init__(self, client: httpx.Client) -> None:
        super().__init__(client)
        self.list_file = DOWNLOAD_DIR / LIST_FILE
        self.out_dir = self.list_file.parent
        self.out_dir.mkdir(parents=True, exist_ok=True)

    def download(self, limit: int | None = None, **kwargs: object) -> None:
        response = self.client.get(LIST_URL, timeout=300.0)
        response.raise_for_status()
        text = gzip.decompress(response.content).decode()
        rows = sum(parse_row(line) is not None for line in text.splitlines())
        floor = max(MIN_ROWS, self._previous_count())
        if rows < floor:
            raise DownloadError(
                f"{rows} discoveries where at least {floor} are expected: "
                "the list is cut or its layout changed"
            )
        partial = self.list_file.with_suffix(".partial")
        partial.write_bytes(response.content)
        partial.replace(self.list_file)
        logger.info("%d discoveries of numbered minor planets", rows)
        self._save_metadata(LIST_URL, rows, complete=True)
