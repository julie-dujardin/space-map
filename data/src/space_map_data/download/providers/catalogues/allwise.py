"""Download the AllWISE sources at the survey galaxies that no other catalogue
gives a W1.

`allwise.upload_list` (galaxy sources) chooses the galaxies from the
downloaded surveys and catalogues, so this provider runs after
`galaxy_catalogues`. IRSA's TAP service matches them against the AllWISE
source catalogue, BATCH positions per uploaded table, within RADIUS. Each
answered batch is written at once, so an interrupted download goes on with
the first batch that is missing. A forced download chooses the galaxies
again and fetches every batch again.

Writes, below sources/catalogues/galaxies/allwise/:
- positions.parquet                the uploaded galaxies, in sky-region order
- matches/<first>-<last>.parquet   the AllWISE sources of each batch, by the
                                   row of the galaxy in positions.parquet (`n`)
- metadata.json

Licence: none stated. IRSA asks for an acknowledgement of WISE and of IRSA.
"""

import io
import logging
import shutil
from pathlib import Path
from xml.sax.saxutils import escape

import httpx
import numpy as np
import pyarrow as pa
import pyarrow.csv as pacsv
import pyarrow.parquet as pq

from space_map_data.constants import spacecraft_ids
from space_map_data.constants.manifests import Observer
from space_map_data.constants.providers import PROVIDERS
from space_map_data.download.downloader import Downloader, DownloadError
from space_map_data.download.providers.exoplanets.tap import tap_sync
from space_map_data.extrasolar.galaxies.sources import allwise
from space_map_data.utils.files import write_parquet

logger = logging.getLogger(__name__)

TAP_URL = "https://irsa.ipac.caltech.edu/TAP/sync"
TABLE = "allwise_p3as_psd"
# Positions per query. 15,000 in three sky slices took 68 s; at that rate
# 20,000 take about half the TAP helper's timeout.
BATCH = 20_000
# arcsec. The cone of each galaxy, past the reader's MATCH_RADIUS.
RADIUS = 3.0
# Rows per answer; reaching it means the service cut the answer short.
MAX_ROWS = 10 * BATCH
COLUMNS = allwise.MATCH_COLUMNS[1:]
QUERY = (
    "SELECT u.n, {columns} FROM {table} AS a, TAP_UPLOAD.sent AS u"
    " WHERE CONTAINS(POINT('ICRS', a.ra, a.dec),"
    " CIRCLE('ICRS', u.ra, u.dec, {radius})) = 1"
)
MATCH_TYPES = {
    "n": pa.int64(),
    "designation": pa.string(),
    "ra": pa.float64(),
    "dec": pa.float64(),
    "w1mpro": pa.float32(),
    "w1sigmpro": pa.float32(),
    "w1snr": pa.float32(),
    "w1rchi2": pa.float32(),
    "ext_flg": pa.int8(),
    "cc_flags": pa.string(),
}
# Licence tier of the matched W1 (`export/extrasolar/build.py`): the maker is
# in the United States, outside the EU, the UK and Russia, so no database
# right covers it.
DISTRIBUTION = "open"


def query(radius: float = RADIUS) -> str:
    columns = ", ".join(f"a.{name}" for name in COLUMNS)
    return QUERY.format(columns=columns, table=TABLE, radius=radius / 3600)


def votable(n: np.ndarray, ra: np.ndarray, dec: np.ndarray) -> bytes:
    """A VOTable of the row number and the position of each galaxy."""
    cells = "".join(
        f"<TR><TD>{i}</TD><TD>{r!r}</TD><TD>{d!r}</TD></TR>"
        for i, r, d in zip(n.tolist(), ra.tolist(), dec.tolist(), strict=True)
    )
    fields = "".join(
        f'<FIELD name="{escape(name)}" datatype="{kind}"/>'
        for name, kind in (("n", "long"), ("ra", "double"), ("dec", "double"))
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<VOTABLE version="1.3" xmlns="http://www.ivoa.net/xml/VOTable/v1.3">'
        f"<RESOURCE><TABLE>{fields}<DATA><TABLEDATA>{cells}"
        "</TABLEDATA></DATA></TABLE></RESOURCE></VOTABLE>"
    ).encode()


def parse(body: str) -> pa.Table:
    """The CSV answer as MATCH_TYPES columns. A column of only nulls keeps
    its type."""
    names = ["n", *COLUMNS]
    found = pacsv.read_csv(
        io.BytesIO(body.encode()),
        convert_options=pacsv.ConvertOptions(
            column_types=MATCH_TYPES, include_columns=names, strings_can_be_null=True
        ),
    )
    if found.num_rows >= MAX_ROWS:
        raise DownloadError(f"AllWISE answer reached {MAX_ROWS} rows: cut short")
    return found


def batch_name(first: int, last: int) -> str:
    return f"{first:08d}-{last:08d}.parquet"


class AllwiseDownloader(Downloader):
    name = PROVIDERS.ALLWISE
    title = "AllWISE Source Catalog"
    page_url = "https://irsa.ipac.caltech.edu/Missions/wise.html"
    observers = (Observer(id=spacecraft_ids.WISE),)

    def __init__(self, client: httpx.Client, out_dir: Path = allwise.DIRECTORY) -> None:
        super().__init__(client)
        self.out_dir = out_dir
        self.out_dir.mkdir(parents=True, exist_ok=True)

    def download(self, limit: int | None = None, **kwargs: object) -> None:
        positions = self._positions(bool(kwargs.get("force")))
        matches = self.out_dir / allwise.MATCHES_DIR
        matches.mkdir(exist_ok=True)
        text = query()
        found = done = 0
        n = positions.num_rows
        for first in range(0, n, BATCH):
            last = min(first + BATCH, n) - 1
            dest = matches / batch_name(first, last)
            if dest.exists():
                found += pq.read_metadata(dest).num_rows
                done += 1
                continue
            part = positions.slice(first, last - first + 1)
            upload = votable(
                np.arange(first, last + 1),
                part["ra"].to_numpy(),
                part["dec"].to_numpy(),
            )
            table = parse(
                tap_sync(self.client, TAP_URL, text, upload=upload, max_rows=MAX_ROWS)
            )
            write_parquet(table, dest)
            found += table.num_rows
            done += 1
            logger.info(
                "AllWISE: batch %d-%d, %d sources (%d of %d batches)",
                first,
                last,
                table.num_rows,
                done,
                -(-n // BATCH),
            )
        self._save_metadata(
            TAP_URL,
            n,
            complete=True,
            table=TABLE,
            radius_arcsec=RADIUS,
            batch=BATCH,
            sources=found,
        )

    def _positions(self, force: bool) -> pa.Table:
        """The uploaded galaxies, chosen again on a forced download."""
        path = self.out_dir / allwise.POSITIONS_FILE
        if force or not path.exists():
            # Matches of an earlier list are by row of that list.
            shutil.rmtree(self.out_dir / allwise.MATCHES_DIR, ignore_errors=True)
            self.metadata_file.unlink(missing_ok=True)
            found = allwise.upload_list()
            write_parquet(found, path)
            logger.info("AllWISE: %d galaxies to match", found.num_rows)
        return pq.read_table(path)
