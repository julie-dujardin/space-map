"""Download the Wikidata items that the galaxy ingest reads: the items with a
SIMBAD identifier, and the items of supermassive black holes. An item is in a
list when it has an article in at least one of the site's languages. A row
gives the item's English and multilingual labels and its count of articles.

Property `P3083` holds one SIMBAD identifier, for example `M 31`. It matches
`ident.id` in SIMBAD, so it links a Wikidata item to a SIMBAD object. The
first list gives one row per item and identifier. SIMBAD tells which items
are about galaxies.

The second list gives one row per item of the class supermassive black hole
(Q40392, or a subclass) and each item that it is part of (`P361`) or orbits
(`P397`), or that has it as a part (`P527`) or orbits it. The ingest gives
the item to the hole of the galaxy whose item is one of these
(`black_holes.hole_items`).

The Wikidata query service cannot return this many rows. The lists come from
QLever, a mirror of Wikidata at the University of Freiburg.

Writes, below sources/catalogues/wikidata-simbad-ids/:
- items.tsv.gz    one row per item and identifier (SPARQL TSV)
- holes.tsv.gz    one row per item of a hole and item that it is tied to
- metadata.json   with `holes`, the row count of holes.tsv.gz

Licence: CC0. https://www.wikidata.org/wiki/Wikidata:Licensing
"""

import gzip
import logging
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

import httpx

from space_map_data.constants.providers import LANGUAGES, PROVIDERS
from space_map_data.download.downloader import Downloader
from space_map_data.download.providers.catalogues.fetch import (
    QLEVER_URL,
    download_item_list,
)
from space_map_data.download.providers.stars.wikidata_stars import parse_term
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

logger = logging.getLogger(__name__)

OUT_DIR = SOURCES_CATALOGUES_DIR / "wikidata-simbad-ids"
ITEMS_FILE = "items.tsv.gz"
HOLES_FILE = "holes.tsv.gz"

_PREFIXES = """\
PREFIX wd: <http://www.wikidata.org/entity/>
PREFIX wdt: <http://www.wikidata.org/prop/direct/>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX schema: <http://schema.org/>
"""
_WIKIS = " ".join(f"<https://{lang}.wikipedia.org/>" for lang in LANGUAGES)
# The items with an identifier and an article, and their count of articles.
_ARTICLES = f"""\
SELECT ?item (COUNT(DISTINCT ?wiki) AS ?n) WHERE {{
  ?item wdt:P3083 [] .
  ?article schema:about ?item ; schema:isPartOf ?wiki .
  VALUES ?wiki {{ {_WIKIS} }}
}} GROUP BY ?item"""
ITEMS_QUERY = f"""{_PREFIXES}\
SELECT ?item ?simbad (SAMPLE(?en) AS ?label_en) (SAMPLE(?mul) AS ?label_mul)
  (SAMPLE(?n) AS ?articles)
WHERE {{
  {{ {_ARTICLES} }}
  ?item wdt:P3083 ?simbad .
  OPTIONAL {{ ?item rdfs:label ?en . FILTER(LANG(?en) = "en") }}
  OPTIONAL {{ ?item rdfs:label ?mul . FILTER(LANG(?mul) = "mul") }}
}} GROUP BY ?item ?simbad"""
COUNT_QUERY = f"""{_PREFIXES}\
SELECT (COUNT(*) AS ?rows) WHERE {{ {{ {_ARTICLES} }} ?item wdt:P3083 ?simbad }}"""
COLUMNS = ("?item", "?simbad", "?label_en", "?label_mul", "?articles")
# The items of supermassive black holes with an article, and their count of
# articles.
_HOLE_ARTICLES = f"""\
SELECT ?item (COUNT(DISTINCT ?wiki) AS ?n) WHERE {{
  ?item wdt:P31/wdt:P279* wd:Q40392 .
  ?article schema:about ?item ; schema:isPartOf ?wiki .
  VALUES ?wiki {{ {_WIKIS} }}
}} GROUP BY ?item"""
_HOLE_HOSTS = """\
{ ?item wdt:P361|wdt:P397 ?host } UNION { ?host wdt:P527|wdt:P397 ?item }"""
HOLES_QUERY = f"""{_PREFIXES}\
SELECT ?item ?host (SAMPLE(?en) AS ?label_en) (SAMPLE(?mul) AS ?label_mul)
  (SAMPLE(?n) AS ?articles)
WHERE {{
  {{ {_HOLE_ARTICLES} }}
  {_HOLE_HOSTS}
  OPTIONAL {{ ?item rdfs:label ?en . FILTER(LANG(?en) = "en") }}
  OPTIONAL {{ ?item rdfs:label ?mul . FILTER(LANG(?mul) = "mul") }}
}} GROUP BY ?item ?host"""
HOLES_COUNT_QUERY = f"""{_PREFIXES}\
SELECT (COUNT(*) AS ?rows) WHERE {{
  {{ SELECT DISTINCT ?item ?host WHERE {{ {{ {_HOLE_ARTICLES} }} {_HOLE_HOSTS} }} }}
}}"""
HOLE_COLUMNS = ("?item", "?host", "?label_en", "?label_mul", "?articles")
# Items are added more often than removed. A count under this share of the
# previous one shows a failed query.
MIN_SHARE_OF_PREVIOUS = 0.95
# The list of holes is too short for a share. It always holds Sgr A*.
MIN_HOLES = 1


@dataclass(frozen=True)
class SimbadItem:
    qid: str
    # One SIMBAD identifier of the item, as Wikidata gives it.
    simbad: str
    label_en: str | None
    label_mul: str | None
    # Articles in the site's languages.
    articles: int


@dataclass(frozen=True)
class HoleItem:
    qid: str
    # One item that the hole's item is tied to, such as its galaxy.
    host: str
    label_en: str | None
    label_mul: str | None
    # Articles in the site's languages.
    articles: int


def items_path() -> Path:
    return OUT_DIR / ITEMS_FILE


def holes_path() -> Path:
    return OUT_DIR / HOLES_FILE


def _rows(
    path: Path, columns: tuple[str, ...]
) -> list[tuple[str, str, str | None, str | None, int]]:
    """The item, the other item or id, the two labels and the count of
    articles of each row of a list. Raises ValueError for a file that does
    not parse or a row without its item, its id or its count."""
    with gzip.open(path, "rt", encoding="utf-8", newline="\n") as file:
        lines = file.read().split("\n")
    if tuple(lines[0].split("\t")) != columns:
        raise ValueError(f"{path}: columns {lines[0]!r}")
    rows = []
    for line in lines[1:]:
        if not line:
            continue
        item, other, en, mul, articles = map(parse_term, line.split("\t"))
        if item is None or other is None or articles is None:
            raise ValueError(f"{path}: row without an item, an id or a count: {line!r}")
        rows.append((item, other, en, mul, int(articles)))
    return rows


def read_items(path: Path | None = None) -> list[SimbadItem]:
    """The rows of the list. Raises ValueError for a file that does not parse."""
    path = items_path() if path is None else path
    return [SimbadItem(*row) for row in _rows(path, COLUMNS)]


def read_holes(path: Path | None = None) -> list[HoleItem]:
    """The rows of the list of holes. Raises ValueError for a file that does
    not parse."""
    path = holes_path() if path is None else path
    return [HoleItem(*row) for row in _rows(path, HOLE_COLUMNS)]


def hole_qids() -> set[str]:
    """The items of the list of holes. Empty before its first download."""
    return {item.qid for item in read_holes()} if holes_path().exists() else set()


class WikidataSimbadIdsDownloader(Downloader):
    name = PROVIDERS.WIKIDATA_SIMBAD_IDS
    # Wikidata gains identifiers and articles all the time.
    max_age = timedelta(days=30)

    def __init__(self, client: httpx.Client) -> None:
        super().__init__(client)
        self.out_dir = OUT_DIR
        self.out_dir.mkdir(parents=True, exist_ok=True)

    def is_complete(self, limit: int | None) -> bool:
        return super().is_complete(limit) and (self.out_dir / HOLES_FILE).exists()

    def download(self, limit: int | None = None, **kwargs: object) -> None:
        counted = download_item_list(
            self.client,
            self.out_dir / ITEMS_FILE,
            COUNT_QUERY,
            ITEMS_QUERY,
            int(self._previous_count() * MIN_SHARE_OF_PREVIOUS),
            read_items,
        )
        holes = download_item_list(
            self.client,
            self.out_dir / HOLES_FILE,
            HOLES_COUNT_QUERY,
            HOLES_QUERY,
            MIN_HOLES,
            read_holes,
        )
        self._save_metadata(QLEVER_URL, counted, complete=True, holes=holes)
