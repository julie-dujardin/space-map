"""Download the satellite and aerial photos of launch sites and observatories, and
what says which structures stand there.

``space_map_data.launch_imagery`` finds the sites, from GCAT's pads and the
served map of Earth, and its ``sources`` hold the layout on disk. Sentinel-2
needs the CDSE S3 key pair, as for ``earth_sentinel2``.
"""

import logging
from datetime import date

from space_map_data.constants.providers import PROVIDERS
from space_map_data.download.downloader import Downloader, DownloadError
from space_map_data.download.providers.images.earth_sentinel2 import (
    EarthSentinel2Downloader,
)
from space_map_data.launch_imagery.served import Served
from space_map_data.launch_imagery.sources import Sources

log = logging.getLogger(__name__)


class LaunchImageryDownloader(Downloader):
    """Fetch what the sites lack: 1 to 5 GB of satellite photos for each, and
    up to 15 GB of aerial ones."""

    name = PROVIDERS.LAUNCH_IMAGERY
    title = EarthSentinel2Downloader.title
    page_url = EarthSentinel2Downloader.page_url
    observers = EarthSentinel2Downloader.observers

    def is_complete(self, limit: int | None) -> bool:
        return all(Sources(site).complete for site in Served().sites()[:limit])

    def download(
        self,
        limit: int | None = None,
        *,
        epoch: date | None = None,
        force: bool = False,
    ) -> None:
        failed = []
        for site in Served().sites()[:limit]:
            try:
                Sources(site).download(self.client, force=force)
            except Exception as error:
                log.exception("%s failed", site.slug)
                failed.append(f"{site.slug}: {error}")
        if failed:
            raise DownloadError("; ".join(failed))
