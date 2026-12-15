"""Range-resume file download shared by the providers that fetch large files.

Sized for the slow backup uplink: kill-safe (``.part`` + Range), sequential
callers, generous retries on transient errors.
"""

import hashlib
import logging
import time
from collections.abc import Callable, Mapping
from email.message import Message
from pathlib import Path

import httpx

from space_map_data.utils.files import flush_to_disk

logger = logging.getLogger(__name__)

CHUNK = 1 << 16
RETRIES = 5
RETRY_WAIT_SECONDS = 30.0
# A byte range needs the file as the server stores it.
AS_STORED = {"Accept-Encoding": "identity"}


def download_resumable(
    client: httpx.Client,
    url: str,
    dest: Path,
    *,
    method: str = "GET",
    data: Mapping[str, str] | None = None,
    headers: Mapping[str, str] | None = None,
    replace: bool = False,
    html: bool = False,
    attachment: bool = False,
    check: Callable[[Path], None] | None = None,
    sync_bytes: int | None = None,
    isolate_partial: bool = False,
) -> bool:
    """Fetch ``url`` → ``dest``. Returns False on a non-retryable failure.

    ``replace`` fetches when ``dest`` exists. ``html`` accepts an HTML body.
    ``attachment`` accepts an HTML body only when the server sends it as an
    attachment (``Content-Disposition``): some archives label every file
    text/html. Give it a ``check`` of the file's type. ``check`` reads the
    partial file before it becomes ``dest``. When it raises, the partial file
    is removed and ``dest`` stays as it was.
    ``sync_bytes`` flushes the file to disk each time that many bytes arrive.
    Unflushed data on a network mount counts against a memory cap.
    """
    if not replace and dest.exists() and dest.stat().st_size > 0:
        return True
    # Different mirrors can reuse validators for different bytes.
    key = hashlib.sha256(url.encode()).hexdigest()[:16] if isolate_partial else ""
    suffix = f".{key}.part" if key else ".part"
    part = dest.with_suffix(dest.suffix + suffix)
    dest.parent.mkdir(parents=True, exist_ok=True)

    # Validator sidecar: resuming across a server-side regeneration of the
    # same URL stitches two file generations together (observed with DAMIT's
    # monthly dump). If-Range makes the server send the full body instead.
    meta = part.with_suffix(part.suffix + ".meta")

    for attempt in range(1, RETRIES + 1):
        offset = part.stat().st_size if method == "GET" and part.exists() else 0
        request_headers = dict(headers or {})
        if offset:
            request_headers["Range"] = f"bytes={offset}-"
            if meta.exists():
                request_headers["If-Range"] = meta.read_text().strip()
        try:
            with client.stream(
                method, url, data=data, headers=request_headers, timeout=120.0
            ) as resp:
                if resp.status_code == 416:  # past EOF: we already have every byte
                    break
                resp.raise_for_status()
                # Routers intercept dead uplinks with a 200 text/html error
                # page. Retry it unless the caller expects an HTML body.
                ctype = resp.headers.get("content-type", "")
                header = Message()
                header["content-disposition"] = resp.headers.get(
                    "content-disposition", ""
                )
                attached = (
                    attachment and header.get_content_disposition() == "attachment"
                )
                if not (html or attached) and "text/html" in ctype:
                    raise httpx.TransportError(
                        f"text/html response (captive portal?): {ctype}"
                    )
                if resp.status_code != 206:
                    offset = (
                        0  # full body: no Range, server ignored it, or file changed
                    )
                validator = resp.headers.get("etag") or resp.headers.get(
                    "last-modified"
                )
                if validator and not offset:
                    meta.write_text(validator)
                done = offset
                pending = 0
                started = time.monotonic()
                with part.open("ab" if offset else "wb") as fh:
                    for chunk in resp.iter_bytes(CHUNK):
                        fh.write(chunk)
                        done += len(chunk)
                        pending += len(chunk)
                        if sync_bytes is not None and pending >= sync_bytes:
                            flush_to_disk(fh)
                            pending = 0
                    if sync_bytes is not None:
                        flush_to_disk(fh)
                rate = (done - offset) / max(time.monotonic() - started, 0.01) / 1024
                logger.info(
                    "got %s (%.1f MiB, %.0f KiB/s)", dest.name, done / 2**20, rate
                )
            break
        except httpx.HTTPStatusError as e:
            if e.response.status_code in (401, 403, 404):
                logger.error(
                    "FAILED %s: HTTP %s — source URL needs fixing",
                    url,
                    e.response.status_code,
                )
                return False
            logger.warning("attempt %d/%d failed for %s: %s", attempt, RETRIES, url, e)
        except httpx.HTTPError as e:
            logger.warning("attempt %d/%d failed for %s: %s", attempt, RETRIES, url, e)
        if attempt == RETRIES:
            logger.error("FAILED %s after %d attempts", url, RETRIES)
            return False
        time.sleep(RETRY_WAIT_SECONDS)

    if part.exists():
        if check is not None:
            try:
                check(part)
            except Exception:
                part.unlink()
                meta.unlink(missing_ok=True)
                raise
        part.replace(dest)
    meta.unlink(missing_ok=True)
    return True
