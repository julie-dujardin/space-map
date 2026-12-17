"""TAP queries, synchronous or as asynchronous jobs, with an optional
uploaded table.

A query reads the uploaded table as `TAP_UPLOAD.sent`. The table has one
column.
"""

import csv
import io
import logging
import re
import time
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Literal
from xml.sax.saxutils import escape

import httpx

from space_map_data.download.downloader import DownloadError

logger = logging.getLogger(__name__)

_UPLOAD_NAME = "sent"
# The largest table starts to arrive after about 25 s.
TIMEOUT_SECONDS = 180.0
# A service sometimes accepts a query and never answers it, or fails it on a
# fault of its own.
ATTEMPTS = 3
RETRY_PAUSE_SECONDS = 20.0
_FIELDS = {
    "char": '<FIELD name="{}" datatype="char" arraysize="*"/>',
    "long": '<FIELD name="{}" datatype="long"/>',
}
_ERROR_RE = re.compile(
    r'<INFO name="QUERY_STATUS" value="ERROR">(.*?)</INFO>', re.DOTALL
)
# Server faults that a query passes when sent again.
_TRANSIENT_RE = re.compile(r"UploadDBException|too busy")
_TOO_LARGE_RE = re.compile(r"Out of memory")
# A job may wait in a queue before it runs.
JOB_SECONDS = 2 * 3600.0
POLL_FIRST_SECONDS = 1.0
POLL_MAX_SECONDS = 15.0

Rows = tuple[list[str], list[list[str]]]


class _Busy(Exception):
    """The service cannot answer the query now. It can be sent again."""


class TooLarge(DownloadError):
    """The service ran out of memory or time on the query. A smaller one may
    pass."""


class _GatewayTimeout(_Busy):
    """A proxy in front of the service stopped waiting for the answer."""


def votable(
    column: str, datatype: Literal["char", "long"], values: Iterable[object]
) -> bytes:
    """Build a VOTable with one column."""
    rows = "".join(f"<TR><TD>{escape(str(value))}</TD></TR>" for value in values)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<VOTABLE version="1.3" xmlns="http://www.ivoa.net/xml/VOTable/v1.3">'
        f"<RESOURCE><TABLE>{_FIELDS[datatype].format(column)}"
        f"<DATA><TABLEDATA>{rows}</TABLEDATA></DATA></TABLE></RESOURCE></VOTABLE>"
    ).encode()


def _form(query: str, max_rows: int | None = None) -> dict[str, str]:
    form = {"REQUEST": "doQuery", "LANG": "ADQL", "FORMAT": "csv", "QUERY": query}
    if max_rows is not None:
        form["MAXREC"] = str(max_rows)
    return form


def _query(
    query: str, upload: bytes | None, max_rows: int | None
) -> tuple[dict[str, str], dict[str, tuple[str, bytes, str]] | None]:
    """The form fields and the uploaded file of one query."""
    data = _form(query, max_rows)
    if upload is None:
        return data, None
    data["UPLOAD"] = f"{_UPLOAD_NAME},param:{_UPLOAD_NAME}"
    return data, {_UPLOAD_NAME: ("sent.xml", upload, "application/x-votable+xml")}


def _check(url: str, status: int, body: str) -> None:
    """Raise if the answer is not a CSV table."""
    # A TAP service answers a failed query with a VOTable, whatever the format.
    error = _ERROR_RE.search(body)
    if error:
        message = error.group(1).strip()
        if _TRANSIENT_RE.search(message):
            raise _Busy(message)
        if _TOO_LARGE_RE.search(message):
            raise TooLarge(f"TAP query failed at {url}: {message}")
        raise DownloadError(f"TAP query failed at {url}: {message}")
    # Harvard's SIMBAD mirror answers 504 after 60 s.
    if status == 504:
        raise _GatewayTimeout(f"HTTP {status}")
    if status == 429 or status >= 500:
        raise _Busy(f"HTTP {status}")
    if status >= 400 or body.lstrip().startswith("<"):
        raise DownloadError(f"TAP query failed at {url}: {body[:300]}")
    if not body.strip():
        raise DownloadError(f"TAP service at {url} sent an empty answer")


def _with_retry[T](url: str, send: Callable[[], T]) -> T:
    """Call `send`. Call it again after a pause if the service does not answer."""
    reason = ""
    timed_out = False
    for attempt in range(1, ATTEMPTS + 1):
        if attempt > 1:
            time.sleep(RETRY_PAUSE_SECONDS)
        try:
            return send()
        except (httpx.TransportError, _Busy) as exc:
            reason = str(exc) or type(exc).__name__
            timed_out = isinstance(exc, _GatewayTimeout)
            logger.warning(
                "TAP query to %s got no answer (%s), attempt %d of %d",
                url,
                reason,
                attempt,
                ATTEMPTS,
            )
    if timed_out:
        raise TooLarge(f"TAP service at {url} timed out: {reason}")
    raise DownloadError(f"TAP service at {url} did not answer: {reason}")


def tap_sync(
    client: httpx.Client,
    url: str,
    query: str,
    *,
    upload: bytes | None = None,
    max_rows: int | None = None,
) -> str:
    """Run one ADQL query and return the CSV body.

    Without `max_rows`, a service can cut the answer at its default limit.
    """
    data, files = _query(query, upload, max_rows)

    def send() -> str:
        response = client.post(url, data=data, files=files, timeout=TIMEOUT_SECONDS)
        _check(url, response.status_code, response.text)
        return response.text

    return _with_retry(url, send)


def tap_async(
    client: httpx.Client,
    url: str,
    query: str,
    *,
    upload: bytes | None = None,
    max_rows: int | None = None,
) -> str:
    """Run one ADQL query as a job of the asynchronous endpoint `url` and
    return the CSV body. The job is deleted afterwards.

    A job may run far longer than a sync query. Without `max_rows`, a service
    can cut the answer at its default limit.
    """
    data, files = _query(query, upload, max_rows)
    data["PHASE"] = "RUN"

    def send() -> str:
        response = client.post(
            url,
            data=data,
            files=files,
            timeout=TIMEOUT_SECONDS,
            follow_redirects=False,
        )
        location = response.headers.get("location")
        if not location:
            _check(url, response.status_code, response.text)
            raise DownloadError(f"TAP service at {url} started no job: {response}")
        # Harvard's SIMBAD mirror names its jobs on http://, which redirects.
        job = str(response.url.join(location).copy_with(scheme=response.url.scheme))
        try:
            return _job_result(client, job)
        finally:
            _delete_job(client, job)

    return _with_retry(url, send)


def _job_result(client: httpx.Client, job: str) -> str:
    """Wait for `job` to end. Return its result or raise its error."""
    deadline = time.monotonic() + JOB_SECONDS
    pause = POLL_FIRST_SECONDS
    while True:
        response = client.get(f"{job}/phase", timeout=TIMEOUT_SECONDS)
        _check(job, response.status_code, response.text)
        phase = response.text.strip()
        if phase in ("COMPLETED", "ERROR", "ABORTED"):
            break
        if time.monotonic() + pause > deadline:
            raise DownloadError(f"TAP job {job} is still {phase} after {JOB_SECONDS} s")
        time.sleep(pause)
        pause = min(pause * 1.5, POLL_MAX_SECONDS)
    if phase == "COMPLETED":
        result = client.get(f"{job}/results/result", timeout=TIMEOUT_SECONDS)
        _check(job, result.status_code, result.text)
        return result.text
    if phase == "ABORTED":
        raise _Busy(f"job {job} was aborted")
    error = client.get(f"{job}/error", timeout=TIMEOUT_SECONDS)
    _check(job, error.status_code, error.text)
    raise DownloadError(f"TAP job {job} failed: {error.text[:300]}")


def _delete_job(client: httpx.Client, job: str) -> None:
    # A job kept on the service counts against the account's quota.
    try:
        client.delete(job, timeout=TIMEOUT_SECONDS, follow_redirects=False)
    except httpx.TransportError as exc:
        logger.warning("Could not delete TAP job %s: %s", job, exc)


def tap_to_file(client: httpx.Client, url: str, query: str, path: Path) -> None:
    """Run one ADQL query and stream the CSV body to `path`."""

    def send() -> None:
        with client.stream(
            "POST", url, data=_form(query), timeout=TIMEOUT_SECONDS
        ) as response:
            if response.status_code >= 400:
                _check(url, response.status_code, response.read().decode())
            with path.open("wb") as fh:
                for chunk in response.iter_bytes(chunk_size=1 << 20):
                    fh.write(chunk)
        with path.open("rb") as fh:
            head = fh.read(4096).decode(errors="replace")
        _check(url, 200, head)

    _with_retry(url, send)


def parse_csv(body: str) -> Rows:
    """Split a CSV body into its header and its rows."""
    reader = csv.reader(io.StringIO(body))
    header = next(reader, None)
    if not header:
        raise DownloadError(f"CSV answer has no header: {body[:80]!r}")
    return header, list(reader)


def tap_rows(
    client: httpx.Client,
    url: str,
    query: str,
    *,
    max_rows: int | None = None,
    run: Callable[..., str] = tap_sync,
) -> Rows:
    """Run one ADQL query with `run`, tap_sync or tap_async as `url` is, and
    return the header and the rows.

    An answer of `max_rows` rows can be cut, so it is an error.
    """
    header, rows = parse_csv(run(client, url, query, max_rows=max_rows))
    if max_rows is not None and len(rows) >= max_rows:
        raise DownloadError(f"TAP answer from {url} reached {max_rows} rows")
    return header, rows


def tap_join(
    client: httpx.Client,
    url: str,
    query: str,
    column: str,
    datatype: Literal["char", "long"],
    values: Sequence[object],
    chunk: int,
    *,
    run: Callable[..., str] = tap_sync,
) -> Rows:
    """Run `query` against `values`, uploaded `chunk` at a time, with `run`:
    tap_sync or tap_async, as `url` is.

    A chunk the service cannot answer within its limits is sent again in
    halves, and so is every chunk after it.
    """
    if not values:
        raise DownloadError(f"No {column} to send to {url}")
    header: list[str] = []
    rows: list[list[str]] = []
    start = 0
    while start < len(values):
        piece = values[start : start + chunk]
        try:
            body = run(client, url, query, upload=votable(column, datatype, piece))
        except TooLarge:
            if len(piece) == 1:
                raise
            chunk = (len(piece) + 1) // 2
            logger.info("Sending %d %s values at a time to %s", chunk, column, url)
            continue
        header, part = parse_csv(body)
        rows.extend(part)
        start += len(piece)
    return header, rows


def write_csv(path: Path, header: list[str], rows: Iterable[Sequence[object]]) -> None:
    with path.open("w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(header)
        writer.writerows(rows)
