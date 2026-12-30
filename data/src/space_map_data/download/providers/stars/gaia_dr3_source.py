"""Download the positionable stars of Gaia DR3.

`gaia_source` has 1.81 billion sources in 3,386 chunks. A star is positionable
when its parallax is more than 5 times the parallax error, which gives a
distance to better than 20%. About 192 million sources pass.

The DR4 `gaia_source` download keeps a row whose probable DR3 match is in
these chunks, so that the star can keep its ID. The extrasolar ingest reads
them too.

Writes, below sources/stars/gaia/gdr3/:
- gaia_source/GaiaSource_<pixels>.parquet   the kept rows of one chunk
- gaia_source/columns.json                  type, unit and description of each column
- gaia_source/_MD5SUM.txt                   the upstream chunk list
- gaia_source/metadata.json
- _citation.txt, _disclaimer.txt, _license.txt, _readme.txt

Licence: CC BY-NC 3.0 IGO, credit ESA/Gaia/DPAC.
https://www.cosmos.esa.int/web/gaia-users/license
"""

import pyarrow as pa
import pyarrow.compute as pc

from space_map_data.constants.providers import PROVIDERS
from space_map_data.download.providers.stars import gaia_bulk
from space_map_data.download.providers.stars.gaia_bulk import (
    BULK_URL,
    MIN_PARALLAX_OVER_ERROR,
    ChunkedTableDownloader,
    ChunkJob,
    fetch_note,
)
from space_map_data.download.providers.stars.gaia_dr3 import (
    COLUMNS,
    RELEASE,
    TABLE_PATH,
)

RELEASE_NOTES = ("_citation.txt", "_disclaimer.txt", "_license.txt", "_readme.txt")


def select_positionable(
    table: pa.Table, job: ChunkJob
) -> tuple[pa.Table, dict[str, float]]:
    kept = table.filter(pc.field("parallax_over_error") > MIN_PARALLAX_OVER_ERROR)
    without_parallax = table["parallax"].null_count
    return kept, {
        "rows_without_parallax": without_parallax,
        "rows_below_threshold": table.num_rows - without_parallax - kept.num_rows,
        "min_parallax_over_error": MIN_PARALLAX_OVER_ERROR,
    }


class GaiaDr3SourceDownloader(ChunkedTableDownloader):
    name = PROVIDERS.GAIA_DR3_SOURCE
    title, page_url = gaia_bulk.DR3
    table_path = TABLE_PATH
    columns = COLUMNS
    count_keys = ("rows_without_parallax", "rows_below_threshold")
    select = staticmethod(select_positionable)

    def selection(self) -> dict[str, object]:
        return super().selection() | {
            "min_parallax_over_error": MIN_PARALLAX_OVER_ERROR
        }

    def is_current(self, stats: dict) -> bool:
        return stats["min_parallax_over_error"] == MIN_PARALLAX_OVER_ERROR

    def download(self, limit: int | None = None, **kwargs: object) -> None:
        for note in RELEASE_NOTES:
            content = fetch_note(self.client, f"{BULK_URL}/{RELEASE}/{note}")
            (gaia_bulk.OUT_DIR / RELEASE / note).write_bytes(content)
        super().download(limit, **kwargs)
