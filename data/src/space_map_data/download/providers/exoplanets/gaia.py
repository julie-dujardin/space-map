"""Download the Gaia tables that bear on exoplanets.

Reads the Gaia ids that the NASA archive and SIMBAD give. A DR2 id leads to
its DR3 sources through `gaiadr3.dr2_neighbourhood`. Each DR3 id leads to its
certain DR4 match through `gaiadr4.dr3_neighbourhood`, by the rule of the
ingest. Writes, below sources/exoplanets/gaia/gdr4/:
- dr2_neighbourhood.csv       the DR3 sources near each Gaia DR2 id
- nss_two_body_orbit.csv      the DR4 orbits of the certain matches, with
                              `dr3_source_id`. The poorly constrained and
                              pulsation solutions are left out.
- vari_planetary_transit.csv  Gaia's DR4 transit candidates
- gaia_source.parquet         the DR4 `gaia_source` rows of the certain
                              matches without a 5σ parallax, with their
                              `all_source_flags` and `dr3_source_id`. The bulk
                              download holds the others.
- ap_xp.parquet, ap_rvs.parquet, ap_hot.parquet, ap_emission.parquet
                              the DR4 parameters of those rows, by DR4 names;
                              ap_rvs with the [Fe/M] of ap_chem

Licence: CC BY-NC 3.0 IGO, credit ESA/Gaia/DPAC.
https://www.cosmos.esa.int/web/gaia-users/license
"""

import logging
import re
from collections.abc import Iterable

import httpx
import pyarrow as pa

from space_map_data.constants import spacecraft_ids
from space_map_data.constants.manifests import Observer
from space_map_data.constants.providers import PROVIDERS
from space_map_data.download.downloader import DownloadError
from space_map_data.download.providers.exoplanets import nasa_archive, simbad
from space_map_data.download.providers.exoplanets.inputs import InputReader
from space_map_data.download.providers.exoplanets.tap import (
    tap_join,
    tap_rows,
    write_csv,
)
from space_map_data.download.providers.stars import (
    gaia_ap,
    gaia_bulk,
    gaia_dr4,
    gaia_named,
    gaia_tap,
)
from space_map_data.extrasolar.sources.gaia import AP_COLUMNS, ap_schema
from space_map_data.extrasolar.sources.gaia_orbits import WITHHELD
from space_map_data.utils.files import write_parquet
from space_map_data.utils.paths import SOURCES_EXOPLANETS_DIR

logger = logging.getLogger(__name__)

TAP_URL = gaia_tap.TAP_URL
# Apart from the DR3 files in the parent folder, which older checkouts still
# write and read on the shared downloads root.
OUT_DIR = SOURCES_EXOPLANETS_DIR / "gaia" / gaia_dr4.RELEASE
ID_CHUNK = 1000

_GAIA_ID_RE = re.compile(r"Gaia DR([23]) (\d+)")

DR2_NEIGHBOURHOOD = (
    "select n.* from TAP_UPLOAD.sent as s"
    " join gaiadr3.dr2_neighbourhood as n on n.dr2_source_id = s.id"
)
_WITHHELD = ", ".join(f"'{name}'" for name in sorted(WITHHELD))
_HOST_ORBITS = (
    "select o.* from TAP_UPLOAD.sent as s"
    " join gaiadr4.nss_two_body_orbit as o on o.source_id = s.id"
    f" where o.solution_type not in ({_WITHHELD})"
)
_TRANSITS = "select * from gaiadr4.vari_planetary_transit"
# DR4 has 1,007 transit rows. An answer of this many rows can be cut, so it
# is an error.
TRANSIT_MAX_ROWS = 10_000
# The ap_rvs columns that ap_chem holds.
_CHEM = frozenset(gaia_ap.AP_CHEM_COLUMNS) - {"source_id"}
ORBIT_FILE = "nss_two_body_orbit.csv"
SOURCE_FILE = "gaia_source.parquet"
AP_FILES = {table: f"{table}.parquet" for table in AP_COLUMNS}
FILES = (ORBIT_FILE, SOURCE_FILE, *AP_FILES.values())


def ap_query(table: str) -> str:
    """The query of the rows of one DR4 parameter table for uploaded ids."""
    names = ap_schema(table).names
    columns = ", ".join(f"{'c' if n in _CHEM else 'a'}.{n}" for n in names)
    query = (
        f"select {columns} from TAP_UPLOAD.sent as u"
        f" join gaiadr4.{table} as a on a.source_id = u.source_id"
    )
    if table == "ap_rvs":
        query += " left outer join gaiadr4.ap_chem as c on c.source_id = a.source_id"
    return query


def gaia_ids(texts: Iterable[str]) -> tuple[list[int], list[int]]:
    """Find the Gaia DR2 ids and the Gaia DR3 ids printed in `texts`."""
    found: dict[str, set[int]] = {"2": set(), "3": set()}
    for text in texts:
        for release, source_id in _GAIA_ID_RE.findall(text):
            found[release].add(int(source_id))
    return sorted(found["2"]), sorted(found["3"])


class ExoplanetGaiaDownloader(InputReader):
    name = PROVIDERS.EXOPLANET_GAIA
    title, page_url = gaia_bulk.DR4
    observers = (Observer(id=spacecraft_ids.GAIA),)
    # Files that print ids as `Gaia DR3 <id>` and `Gaia DR2 <id>`.
    id_files = (
        nasa_archive.OUT_DIR / "stellarhosts.csv",
        nasa_archive.OUT_DIR / "k2pandc.csv",
        simbad.OUT_DIR / simbad.IDS_FILE,
    )
    # The column types of the DR4 rows come from the bulk download.
    inputs = (*id_files, gaia_named.DR4_COLUMNS_FILE)
    # A Gaia release does not change. The provider runs again when an input
    # does.
    max_age = None

    def __init__(self, client: httpx.Client) -> None:
        self.client = client
        self.out_dir = OUT_DIR
        self.out_dir.mkdir(parents=True, exist_ok=True)

    def is_complete(self, limit: int | None) -> bool:
        # A file or a column added since the last run forces a refetch: the
        # ingest reads every column.
        return (
            super().is_complete(limit)
            and all((self.out_dir / name).exists() for name in FILES)
            and gaia_named.has_columns(
                self.out_dir / SOURCE_FILE, gaia_named.SOURCE_COLUMNS
            )
            and all(
                gaia_named.has_columns(self.out_dir / name, ap_schema(table).names)
                for table, name in AP_FILES.items()
            )
        )

    def _by_id(self, query: str, ids: list[int]) -> tuple[list[str], list[list[str]]]:
        return tap_join(self.client, TAP_URL, query, "id", "long", ids, ID_CHUNK)

    def orbits(self, pairs: pa.Table) -> tuple[list[str], list[list[str]]]:
        """The orbit rows of the DR4 sources of `pairs`, with `dr3_source_id`."""
        if not pairs.num_rows:
            return ["source_id", "dr3_source_id"], []
        header, rows = self._by_id(_HOST_ORBITS, sorted(pairs["source_id"].to_pylist()))
        dr3_of = dict(
            zip(pairs["source_id"].to_pylist(), pairs["dr3_source_id"].to_pylist())
        )
        at = header.index("source_id")
        return [*header, "dr3_source_id"], [
            [*row, str(dr3_of[int(row[at])])] for row in rows
        ]

    def download(self, limit: int | None = None, **kwargs: object) -> None:
        gaia_named.require_dr4_pull()
        self.require_inputs()
        gaia_tap.login(self.client)
        dr2_ids, dr3_ids = gaia_ids(path.read_text() for path in self.id_files)
        logger.info(
            "Fetching Gaia tables for %d DR2 ids and %d DR3 ids...",
            len(dr2_ids),
            len(dr3_ids),
        )
        neighbour_header, neighbours = self._by_id(DR2_NEIGHBOURHOOD, dr2_ids)
        if not neighbours:
            raise DownloadError(f"Gaia has no neighbour for {len(dr2_ids)} DR2 ids")
        at = neighbour_header.index("dr3_source_id")
        wanted = sorted(set(dr3_ids) | {int(row[at]) for row in neighbours})
        pairs = gaia_named.certain_matches(self.client, wanted)
        orbit_header, orbits = self.orbits(pairs)
        transit_header, transits = tap_rows(
            self.client, TAP_URL, _TRANSITS, max_rows=TRANSIT_MAX_ROWS
        )
        sources = gaia_named.weak_rows(self.client, pairs)
        weak = sorted(sources["source_id"].to_pylist())
        parameters = {
            table: gaia_tap.ask_ids(self.client, ap_query(table), weak, _types(table))
            for table in AP_FILES
        }
        logger.info(
            "  %d DR2 neighbours, %d DR3 ids, %d certain DR4 matches, %d orbits,"
            " %d transits, %d DR4 sources without a 5σ parallax (%s)",
            len(neighbours),
            len(wanted),
            pairs.num_rows,
            len(orbits),
            len(transits),
            sources.num_rows,
            ", ".join(f"{t} {rows.num_rows}" for t, rows in parameters.items()),
        )

        # Every query has passed, so the files are one generation.
        write_csv(self.out_dir / "dr2_neighbourhood.csv", neighbour_header, neighbours)
        write_csv(self.out_dir / ORBIT_FILE, orbit_header, orbits)
        write_csv(self.out_dir / "vari_planetary_transit.csv", transit_header, transits)
        write_parquet(sources, self.out_dir / SOURCE_FILE)
        for table, rows in parameters.items():
            write_parquet(rows, self.out_dir / AP_FILES[table])
        self._save_metadata(
            TAP_URL,
            len(neighbours),
            complete=True,
            dr2_ids=len(dr2_ids),
            dr3_ids=len(dr3_ids),
            certain_dr4_matches=pairs.num_rows,
            orbits=len(orbits),
            transits=len(transits),
            unpositionable_sources=sources.num_rows,
            **{f"{table}_rows": rows.num_rows for table, rows in parameters.items()},
        )


def _types(table: str) -> dict[str, pa.DataType]:
    schema = ap_schema(table)
    return dict(zip(schema.names, schema.types))
