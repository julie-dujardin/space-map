"""Download the Gaia DR4 rows of the SIMBAD stars that have no 5σ parallax.

The bulk downloads keep the stars with a parallax over 5 times its error.
Many famous stars have no such parallax: very bright or very red stars, stars
in the Magellanic Clouds, close binaries. SIMBAD names them by their Gaia DR3
ids. `dr3_neighbourhood` maps each DR3 id to its certain DR4 match, by the
rule of the ingest (`extrasolar.sources.gaia.Neighbourhood`). The provider
keeps the DR4 `gaia_source` rows of these matches that have no 5σ parallax,
with the flags of `all_source_flags` and their DR3 id. A DR3 id without a
certain match gets no row.

Writes, below sources/stars/gaia/gdr4/named_stars/:
- gaia_source.parquet   the DR4 rows, with `dr3_source_id`
- metadata.json

Licence: CC BY-NC 3.0 IGO, credit ESA/Gaia/DPAC.
https://www.cosmos.esa.int/web/gaia-users/license
"""

import csv
import json
import logging
import re
from collections.abc import Sequence
from pathlib import Path

import httpx
import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from space_map_data.constants import spacecraft_ids
from space_map_data.constants.manifests import Observer
from space_map_data.constants.providers import PROVIDERS
from space_map_data.download.downloader import DownloadError, DownloadSkipped
from space_map_data.download.providers.exoplanets.inputs import InputReader
from space_map_data.download.providers.stars import (
    gaia_bulk,
    gaia_dr4,
    gaia_source,
    gaia_tap,
    simbad_stars,
)
from space_map_data.download.providers.stars.gaia_bulk import ARROW_TYPES
from space_map_data.utils.files import write_parquet

logger = logging.getLogger(__name__)

TAP_URL = gaia_tap.TAP_URL
OUT_DIR = gaia_bulk.OUT_DIR / gaia_dr4.RELEASE / "named_stars"
DR4_FILE = "gaia_source.parquet"
IDENT_FILE = simbad_stars.OUT_DIR / simbad_stars.IDENT_FILE
DR4_COLUMNS_FILE = gaia_bulk.OUT_DIR / gaia_source.TABLE_PATH / "columns.json"
# The DR4 columns: those of the bulk gaia_source rows and their flags.
DR4_SOURCE_COLUMNS = gaia_source.GAIA_SOURCE_COLUMNS
DR4_FLAG_COLUMNS = tuple(c for c in gaia_source.FLAGS if c != "source_id")
# The columns of the rows that `weak_rows` gives.
SOURCE_COLUMNS = (*DR4_SOURCE_COLUMNS, *DR4_FLAG_COLUMNS, "dr3_source_id")

_GAIA_ID = re.compile(r"Gaia DR3 (\d+)")
_WEAK = " where g.parallax_over_error is null or g.parallax_over_error <= {threshold}"
_DR4_SOURCE = (
    "select {columns} from TAP_UPLOAD.sent as u"
    " join gaiadr4.gaia_source as g on g.source_id = u.source_id"
    " left outer join gaiadr4.all_source_flags as f on f.source_id = g.source_id"
    + _WEAK
)
# The archive compares booleans as strings. Each query names the uploaded id
# `source_id`. An id with part of its pairs looks single, so these queries take
# `ask_ids(whole=True)`.
_BY_DR3 = (
    "select n.dr3_source_id as source_id, n.source_id as dr4_source_id"
    " from TAP_UPLOAD.sent as u join gaiadr4.dr3_neighbourhood as n"
    " on n.dr3_source_id = u.source_id where n.probable_match = 'true'"
)
_BY_DR4 = (
    "select n.source_id, n.dr3_source_id"
    " from TAP_UPLOAD.sent as u join gaiadr4.dr3_neighbourhood as n"
    " on n.source_id = u.source_id where n.probable_match = 'true'"
)
PAIR_TYPES = {"source_id": pa.int64(), "dr4_source_id": pa.int64()}
BACK_TYPES = {"source_id": pa.int64(), "dr3_source_id": pa.int64()}


def simbad_gaia_ids(path: Path) -> list[int]:
    """The Gaia DR3 ids in the identifiers of the SIMBAD list, sorted."""
    with path.open(newline="") as handle:
        return sorted(
            {
                int(match[1])
                for row in csv.DictReader(handle)
                if (match := _GAIA_ID.fullmatch(row["id"].strip()))
            }
        )


def column_types(path: Path, names: tuple[str, ...]) -> dict[str, pa.DataType]:
    """The Arrow type of each of `names`, as a bulk download stores it."""
    declared = {c["name"]: c["datatype"] for c in json.loads(path.read_text())}
    return {name: ARROW_TYPES[declared[name]] for name in names}


def has_columns(path: Path, names: Sequence[str]) -> bool:
    """Whether the parquet file at `path` holds `names`, in this order."""
    return path.exists() and pq.read_schema(path).names == list(names)


def _once(values: np.ndarray) -> np.ndarray:
    """Whether each value occurs once in `values`."""
    _, inverse, counts = np.unique(values, return_inverse=True, return_counts=True)
    return counts[inverse] == 1


def certain_pairs(by_dr3: pa.Table, by_dr4: pa.Table) -> pa.Table:
    """The certain DR4 match of each asked DR3 id: `source_id` (DR4),
    `dr3_source_id`.

    `by_dr3` holds every probable pair of the asked DR3 ids (`source_id` is
    the DR3 id), `by_dr4` every probable pair of their DR4 sources. A pair is
    certain when neither side has another probable pair.
    """
    dr3 = by_dr3["source_id"].to_numpy()
    dr4 = by_dr3["dr4_source_id"].to_numpy()
    back = by_dr4["source_id"].to_numpy()
    single = back[_once(back)]
    keep = _once(dr3) & np.isin(dr4, single)
    return pa.table({"source_id": dr4[keep], "dr3_source_id": dr3[keep]})


def certain_matches(client: httpx.Client, ids: list[int]) -> pa.Table:
    """The certain DR4 match of each of the DR3 `ids` that has one:
    `source_id` (DR4), `dr3_source_id`."""
    by_dr3 = gaia_tap.ask_ids(client, _BY_DR3, ids, PAIR_TYPES, whole=True)
    dr4_ids = sorted(set(by_dr3["dr4_source_id"].to_pylist()))
    by_dr4 = gaia_tap.ask_ids(client, _BY_DR4, dr4_ids, BACK_TYPES, whole=True)
    return certain_pairs(by_dr3, by_dr4)


def weak_rows(client: httpx.Client, pairs: pa.Table) -> pa.Table:
    """The DR4 rows without a 5σ parallax of the DR4 sources of `pairs`, with
    their `all_source_flags` and `dr3_source_id`."""
    types = column_types(DR4_COLUMNS_FILE, (*DR4_SOURCE_COLUMNS, *DR4_FLAG_COLUMNS))
    columns = [f"g.{name}" for name in DR4_SOURCE_COLUMNS]
    columns += [f"f.{name}" for name in DR4_FLAG_COLUMNS]
    query = _DR4_SOURCE.format(
        columns=", ".join(columns), threshold=gaia_bulk.MIN_PARALLAX_OVER_ERROR
    )
    rows = gaia_tap.ask_ids(
        client, query, sorted(pairs["source_id"].to_pylist()), types
    )
    at = pc.index_in(rows["source_id"], value_set=pairs["source_id"])
    return rows.append_column("dr3_source_id", pairs["dr3_source_id"].take(at))


def require_dr4_pull() -> None:
    """Skip a run before the DR4 gaia_source download. That download is
    explicit-only, so a scheduled run cannot make the file."""
    if not DR4_COLUMNS_FILE.exists():
        raise DownloadSkipped(
            f"{DR4_COLUMNS_FILE} is missing: run {PROVIDERS.GAIA_SOURCE} by hand first"
        )


class GaiaNamedStarsDownloader(InputReader):
    name = PROVIDERS.GAIA_NAMED_STARS
    title, page_url = gaia_bulk.DR4
    observers = (Observer(id=spacecraft_ids.GAIA),)
    inputs = (IDENT_FILE, DR4_COLUMNS_FILE)
    # A release does not change. The provider runs again when SIMBAD does.
    max_age = None

    def __init__(self, client: httpx.Client) -> None:
        super().__init__(client)
        self.out_dir = OUT_DIR
        self.out_dir.mkdir(parents=True, exist_ok=True)

    def is_complete(self, limit: int | None) -> bool:
        # A column added since the last run forces a refetch: the ingest reads
        # every column.
        return super().is_complete(limit) and has_columns(
            self.out_dir / DR4_FILE, SOURCE_COLUMNS
        )

    def download(self, limit: int | None = None, **kwargs: object) -> None:
        require_dr4_pull()
        self.require_inputs()
        ids = simbad_gaia_ids(IDENT_FILE)
        if not ids:
            raise DownloadError(f"{IDENT_FILE} names no Gaia DR3 id")
        logger.info("Asking Gaia for %d ids of the SIMBAD list...", len(ids))
        gaia_tap.login(self.client)
        pairs = certain_matches(self.client, ids)
        rows = weak_rows(self.client, pairs)
        logger.info(
            "%d ids: %d with a certain DR4 match, %d of those without a 5σ DR4"
            " parallax",
            len(ids),
            pairs.num_rows,
            rows.num_rows,
        )
        write_parquet(rows, self.out_dir / DR4_FILE)
        self._save_metadata(
            TAP_URL,
            rows.num_rows,
            complete=True,
            ids_sent=len(ids),
            certain_dr4_matches=pairs.num_rows,
            dr4_rows=rows.num_rows,
            min_parallax_over_error=gaia_bulk.MIN_PARALLAX_OVER_ERROR,
        )
