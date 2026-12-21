"""Mirror the DAMIT lightcurve-inversion model database.

DAMIT (https://damit.cuni.cz, CC BY 4.0) regenerates its full export DAILY:
one tar.gz with every shape/spin file. Its CSV tables (asteroids, models,
references), which map models to asteroids and publications, come from the
per-table export instead: some archives come out without them, and the table
export fails (HTTP 500) when DAMIT's export is broken, so fetching the tables
first costs a few MB rather than a multi-GB archive. An archive replaces the
extract only when it holds the files of most models the tables list. A
freshness window keeps us from re-pulling GBs every day. Ingest reads the
extracted tree + CSVs directly; per-asteroid permalinks are
``.../asteroids/view/<asteroid_id>``.
"""

import csv
import logging
import re
import shutil
import tarfile
from datetime import UTC, datetime
from pathlib import Path

import httpx

from space_map_data.constants.providers import PROVIDERS
from space_map_data.download.downloader import Downloader, DownloadError
from space_map_data.download.providers.three_d.resumable import download_resumable
from space_map_data.utils.paths import SOURCES_MODELS_BODIES_DIR

logger = logging.getLogger(__name__)

EXPORTS_URL = "https://damit.cuni.cz/projects/damit/exports"
TIER_DIR = SOURCES_MODELS_BODIES_DIR / "lightcurve"
EXTRACT_DIR = TIER_DIR / "damit"
MAX_ARCHIVE_AGE_DAYS = 30
TABLES = (
    "asteroids",
    "asteroid_models",
    "tumblers",
    "references",
    "asteroid_models_references",
    "references_tumblers",
)
# The tables are live and the archive is from the night before, so a whole
# archive can miss the models added since; a cut one misses most of them.
MIN_MODEL_SHARE = 0.9
# The newest export an earlier run found missing most models, so a run before
# the next export does not fetch it again.
REJECTED_FILE = TIER_DIR / "rejected-export"
_STAMP_RE = re.compile(r"damit-(\d{8}T\d{6}Z)")
_LISTED_RE = re.compile(r">(damit-\d{8}T\d{6}Z\.tar\.gz) \(")


def _archive_age_days(archive_name: str) -> float | None:
    m = _STAMP_RE.search(archive_name)
    if not m:
        return None
    stamp = datetime.strptime(m.group(1), "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
    return (datetime.now(UTC) - stamp).total_seconds() / 86400


def newest_archive(page: str) -> str:
    """The newest export on the export page, which lists the newest first."""
    m = _LISTED_RE.search(page)
    if not m:
        raise DownloadError("DAMIT export page lists no archive")
    return m.group(1)


def has_tables(root: Path) -> bool:
    """True when an extracted export holds the tables that ingest reads."""
    return any(
        (candidate / "asteroid_models.csv").exists()
        and (candidate / "asteroids.csv").exists()
        for candidate in (root / "tables", root)
    )


def model_share(root: Path) -> float:
    """Share of the models in ``root/tables`` whose shape ingest can read
    from ``root/files``."""
    with (root / "tables" / "asteroid_models.csv").open(newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        return 0.0
    present = sum(
        (
            root
            / "files"
            / f"asteroid_{r.get('asteroid_id')}"
            / f"model_{r.get('id')}"
            / "shape.txt"
        ).exists()
        for r in rows
    )
    return present / len(rows)


class DAMITDownloader(Downloader):
    """Fetch the DAMIT tables and complete export, and extract them."""

    name = PROVIDERS.DAMIT

    def __init__(self, client: httpx.Client) -> None:
        self.client = client
        self.out_dir = TIER_DIR
        self.out_dir.mkdir(parents=True, exist_ok=True)

    def is_complete(self, limit: int | None) -> bool:
        # Always re-run; the HEAD check makes a fresh run cheap.
        return False

    def download(self, limit: int | None = None, **kwargs: object) -> None:
        extracted_marker = EXTRACT_DIR / ".extracted-from"
        usable = extracted_marker.exists() and has_tables(EXTRACT_DIR)

        if usable:
            age = _archive_age_days(extracted_marker.read_text().strip())
            if age is not None and age < MAX_ARCHIVE_AGE_DAYS:
                logger.info(
                    "DAMIT extract is %.0f day(s) old — refresh skipped (< %d)",
                    age,
                    MAX_ARCHIVE_AGE_DAYS,
                )
                return

        archive_name = self._newest_archive_name()
        archive = self.out_dir / archive_name

        if usable and extracted_marker.read_text().strip() == archive_name:
            logger.info("DAMIT %s already extracted", archive_name)
            return

        if REJECTED_FILE.exists() and REJECTED_FILE.read_text().strip() == archive_name:
            raise DownloadError(
                f"newest DAMIT export {archive_name} was rejected before; "
                "waiting for a newer one"
            )
        tables = self._fetch_tables()
        url = f"{EXPORTS_URL}/complete/{archive_name}"
        if not download_resumable(self.client, url, archive):
            raise DownloadError(f"DAMIT archive download failed: {archive_name}")

        try:
            self._extract(archive, tables)
        except DownloadError as e:
            archive.unlink(missing_ok=True)
            REJECTED_FILE.write_text(archive_name + "\n")
            raise DownloadError(f"DAMIT archive rejected, deleted: {e}") from e
        except (tarfile.TarError, EOFError, OSError) as e:
            # Corrupt bytes (e.g. resume across a server-side regeneration):
            # drop the archive so the next run redownloads.
            archive.unlink(missing_ok=True)
            raise DownloadError(f"DAMIT archive corrupt, deleted: {e}") from e
        extracted_marker.write_text(archive_name + "\n")
        for old in self.out_dir.glob("damit-*.tar.gz"):
            if old.name != archive_name:
                logger.info("removing superseded archive %s", old.name)
                old.unlink()
        self._save_metadata(url, 1, complete=True, archive=archive_name)

    def _newest_archive_name(self) -> str:
        resp = self.client.get(EXPORTS_URL, timeout=60.0, follow_redirects=True)
        resp.raise_for_status()
        return newest_archive(resp.text)

    def _fetch_tables(self) -> dict[str, str]:
        """Every table as CSV text, without the byte order mark DAMIT adds."""
        tables: dict[str, str] = {}
        for name in TABLES:
            url = f"{EXPORTS_URL}/table/{name}"
            try:
                resp = self.client.get(url, timeout=300.0, follow_redirects=True)
                resp.raise_for_status()
            except httpx.HTTPError as e:
                raise DownloadError(f"DAMIT table {name} failed: {e}") from e
            if not resp.headers.get("content-type", "").startswith("text/plain"):
                raise DownloadError(
                    f"DAMIT table {name}: {resp.headers.get('content-type')}"
                )
            tables[name] = resp.content.decode("utf-8-sig")
        return tables

    def _extract(self, archive: Path, tables: dict[str, str]) -> None:
        """Replace EXTRACT_DIR with ``archive``'s files and ``tables``,
        stripping a single common root dir if any. An archive without most of
        the tables' models leaves the extract in place."""
        staging = EXTRACT_DIR.with_name(f"{EXTRACT_DIR.name}.new")
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True)
        try:
            logger.info("extracting %s ...", archive.name)
            with tarfile.open(archive, "r:gz") as tar:
                members = tar.getmembers()
                roots = {m.name.split("/", 1)[0] for m in members}
                strip = len(roots) == 1 and all(
                    "/" in m.name or m.isdir() for m in members
                )
                for m in members:
                    if strip:
                        if "/" not in m.name:
                            continue
                        m.name = m.name.split("/", 1)[1]
                    tar.extract(m, staging, filter="data")
            logger.info("extracted %d entries", len(members))
            tables_dir = staging / "tables"
            tables_dir.mkdir(exist_ok=True)
            for name, text in tables.items():
                with (tables_dir / f"{name}.csv").open(
                    "w", encoding="utf-8", newline=""
                ) as f:
                    f.write(text)
            share = model_share(staging)
            if share < MIN_MODEL_SHARE:
                raise DownloadError(
                    f"{archive.name} holds the files of {share:.0%} of the models"
                )
        except BaseException:
            shutil.rmtree(staging)
            raise
        if EXTRACT_DIR.exists():
            shutil.rmtree(EXTRACT_DIR)
        staging.rename(EXTRACT_DIR)
