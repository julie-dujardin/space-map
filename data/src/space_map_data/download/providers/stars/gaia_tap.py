"""Ask the TAP service of the Gaia archive, logged in when an account is set.

A logged-in user has a job queue of its own, apart from the anonymous one,
which is often full. The account comes from the environment (`GAIA_USER` /
`GAIA_PASSWORD`). Without it the queries stay anonymous.
"""

import logging
import os
from collections import deque
from collections.abc import Sequence

import httpx
import pyarrow as pa
import pyarrow.csv as pcsv

from space_map_data.download.downloader import DownloadError
from space_map_data.download.providers.exoplanets.tap import (
    TooLarge,
    tap_async,
    votable,
)

logger = logging.getLogger(__name__)

LOGIN_URL = "https://gea.esac.esa.int/tap-server/login"
TAP_URL = "https://gea.esac.esa.int/tap-server/tap/sync"
# A sync query stops after about a minute, which a join of PIECE ids with the
# large tables overruns. A job runs for up to an hour.
ASYNC_URL = "https://gea.esac.esa.int/tap-server/tap/async"
# Ids per query: the answer stays below the 50,000 rows the archive sends by
# default.
PIECE = 20_000
# A cut answer comes with no error. It has DEFAULT_ROWS rows, or k·CUT_ROWS + 1
# rows when the query runs too long.
DEFAULT_ROWS = 50_000
CUT_ROWS = 8192


def login(client: httpx.Client) -> bool:
    """Log `client` in when an account is set. The session cookie stays on
    the client. Returns whether it logged in."""
    user, password = os.environ.get("GAIA_USER"), os.environ.get("GAIA_PASSWORD")
    if not user or not password:
        return False
    response = client.post(LOGIN_URL, data={"username": user, "password": password})
    if response.status_code >= 400:
        raise DownloadError(f"Gaia archive login failed: HTTP {response.status_code}")
    logger.debug("Logged in to the Gaia archive")
    return True


def read_rows(body: str, types: dict[str, pa.DataType]) -> pa.Table:
    return pcsv.read_csv(
        pa.py_buffer(body.encode()),
        convert_options=pcsv.ConvertOptions(
            column_types=types,
            include_columns=list(types),
            null_values=["", "null"],
            strings_can_be_null=True,
        ),
    )


def can_be_cut(rows: int) -> bool:
    """Whether an answer of `rows` rows can be one that the archive cut."""
    return rows >= DEFAULT_ROWS or (rows > CUT_ROWS and rows % CUT_ROWS == 1)


def ask_ids(
    client: httpx.Client,
    query: str,
    ids: Sequence[int],
    types: dict[str, pa.DataType],
    *,
    whole: bool = False,
) -> pa.Table:
    """The rows that `query` gives for `ids`, uploaded as `source_id`, PIECE
    ids at a time, each piece as a job.

    A piece whose answer can be cut is asked again for its ids without a row,
    until an answer adds none. With `whole`, each id needs all its rows, so a
    piece whose answer can be cut is dropped and asked again in halves. A
    piece the service runs out of memory on is halved, and so is every piece
    after it. Each job starts with a fresh login: a session expired after
    45 minutes, and a job polled from an expired session answers 401.
    """
    found = [pa.schema(types).empty_table()]
    size = PIECE
    pieces = deque(_split(ids, size))
    while pieces:
        piece = pieces.popleft()
        upload = votable("source_id", "long", piece)
        login(client)
        try:
            body = tap_async(client, ASYNC_URL, query, upload=upload)
        except TooLarge:
            if len(piece) == 1:
                raise
            size = (len(piece) + 1) // 2
            logger.info(
                "The service ran out of memory on %d ids: asking %d at a time",
                len(piece),
                size,
            )
            pieces = deque(p for q in (piece, *pieces) for p in _split(q, size))
            continue
        rows = read_rows(body, types)
        if not can_be_cut(rows.num_rows):
            found.append(rows)
            continue
        logger.info(
            "The answer for %d ids can be cut (%d rows): asking again",
            len(piece),
            rows.num_rows,
        )
        if whole:
            if len(piece) == 1:
                raise DownloadError(f"The answer for id {piece[0]} can be cut")
            half = len(piece) // 2
            pieces += [piece[:half], piece[half:]]
        else:
            found.append(rows)
            got = set(rows["source_id"].to_pylist())
            if rest := [i for i in piece if i not in got]:
                pieces.append(rest)
    return pa.concat_tables(found)


def _split(ids: Sequence[int], size: int) -> list[list[int]]:
    return [list(ids[i : i + size]) for i in range(0, len(ids), size)]
