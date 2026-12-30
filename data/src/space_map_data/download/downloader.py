"""Shared downloader infrastructure."""

import json
import logging
import re
import ssl
from abc import ABC, abstractmethod
from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx

from space_map_data.constants.manifests import Observer

logger = logging.getLogger(__name__)

# Intermediate certificates that some hosts fail to send with their own. Each
# chains to a root the system already trusts, so loading it restores the
# verification a browser does by fetching it; the alternative is to turn
# verification off for that host.
_INTERMEDIATES_DIR = Path(__file__).parent / "certs"


def tls_context() -> ssl.SSLContext:
    """httpx's own trust store plus the bundled intermediates."""
    context = httpx.create_ssl_context()
    for pem in sorted(_INTERMEDIATES_DIR.glob("*.pem")):
        context.load_verify_locations(cafile=str(pem))
    return context


class DownloadError(Exception):
    """A provider hit an unrecoverable error and should not retry this run."""


class DownloadSkipped(Exception):
    """A provider has work left and did none. The runner records it as skipped."""


def transient_wait(response: httpx.Response, default: float) -> float | None:
    """Seconds to wait before a retry if the status is transient, else None.

    Transient: 408, 429 and 5xx. A numeric Retry-After header sets the wait.
    """
    if response.status_code not in (408, 429) and response.status_code < 500:
        return None
    header = response.headers.get("retry-after", "")
    return float(header) if header.isdigit() else default


def require_inputs(paths: Iterable[Path]) -> None:
    for path in paths:
        if not path.exists():
            raise DownloadError(f"{path} is missing, run its provider first")


# The "bot" that ends the product name, which is the text before the version.
_BOT_TOKEN = re.compile(r"^([^/\s]*?)[-_]?bot(?=[/\s]|$)", re.IGNORECASE)
FALLBACK_USER_AGENT = "space-map/0.1"


def user_agent_without_bot(client: httpx.Client) -> str:
    """The shared User-Agent without the "bot" of its product name.

    Some servers refuse every User-Agent that contains "bot". The version and
    the contact details stay as they are.
    """
    shared = str(client.headers.get("User-Agent", ""))
    return _BOT_TOKEN.sub(r"\1", shared).strip() or FALLBACK_USER_AGENT


class Downloader(ABC):
    """Base class for all data source downloaders.

    Subclasses MUST set ``self.out_dir`` (and mkdir it) in ``__init__`` — it's
    where ``metadata.json`` lives, used by ``is_complete``/``_save_metadata``.
    For multi-rooted output (e.g. SPICE splits kernels and derived tables
    across trees), point it at whichever root owns metadata.json.
    """

    name: str
    out_dir: Path
    # Overridden where two providers share one out_dir and would otherwise
    # clobber each other's record.
    metadata_name: str = "metadata.json"
    # Completeness expires after this age, so slowly-changing upstreams get
    # re-pulled. None trusts a complete download forever.
    max_age: timedelta | None = None
    # The spacecraft whose observations the data is made from. A provider that
    # names some also has a `title` and a `page_url`, equal to the `source` of
    # the credit of its data where there is one.
    observers: tuple[Observer, ...] = ()
    title: str
    page_url: str

    def __init__(self, client: httpx.Client) -> None:
        self.client = client

    # The runner passes the run's `epoch` and `force` (the CLI's --force) to
    # every provider. A provider may add keyword options of its own, which only
    # a direct caller passes, so none may be called `force`.
    @abstractmethod
    def download(
        self,
        limit: int | None = None,
        *,
        epoch: date | None = None,
        force: bool = False,
    ) -> None: ...

    @property
    def metadata_file(self) -> Path:
        return self.out_dir / self.metadata_name

    def is_complete(self, limit: int | None) -> bool:
        """Check if a previous download already satisfies the requested limit."""
        if not self.metadata_file.exists():
            return False
        meta = json.loads(self.metadata_file.read_text())
        if self.max_age is not None and self._metadata_is_stale(meta):
            return False
        if meta.get("complete"):
            return True  # all available data already downloaded
        record_count = meta.get("record_count")
        return record_count is not None and limit is not None and limit <= record_count

    def _metadata_is_stale(self, meta: dict) -> bool:
        downloaded_at = meta.get("downloaded_at")
        if not isinstance(downloaded_at, str):
            logger.warning(
                "%s: metadata has no downloaded_at, treating as stale", self.name
            )
            return True
        try:
            age = datetime.now(UTC) - datetime.fromisoformat(downloaded_at)
        except ValueError:
            logger.warning(
                "%s: unparseable downloaded_at %r, treating as stale",
                self.name,
                downloaded_at,
            )
            return True
        return self.max_age is not None and age >= self.max_age

    def _is_fresh(self, path: Path) -> bool:
        """True if ``path`` exists and was written within ``max_age``.

        Per-file counterpart to the metadata staleness check, for providers
        whose download loop skips already-present files: lets an interrupted
        refresh resume without re-fetching what it already refreshed.
        """
        if not path.exists():
            return False
        if self.max_age is None:
            return True
        mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=UTC)
        return datetime.now(UTC) - mtime < self.max_age

    def _save_metadata(
        self,
        url: str,
        record_count: int,
        *,
        complete: bool | None = None,
        **extra: object,
    ) -> None:
        data: dict[str, object] = {
            "downloaded_at": datetime.now(UTC).isoformat(),
            "source_url": url,
            "record_count": record_count,
        }
        # Omitted by downloaders with their own freshness check (e.g. a daily
        # date stamp) that don't rely on the base ``complete``-based skip.
        if complete is not None:
            data["complete"] = complete
        data.update(extra)
        self.metadata_file.write_text(json.dumps(data, indent=2))
        logger.info("Metadata written -> %s", self.metadata_file.name)

    def _previous_count(self) -> int:
        """The record count of the last download, 0 before the first."""
        if not self.metadata_file.exists():
            return 0
        return json.loads(self.metadata_file.read_text())["record_count"]
