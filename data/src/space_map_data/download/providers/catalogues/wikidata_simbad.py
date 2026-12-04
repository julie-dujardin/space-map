"""Download the Wikidata items with a SIMBAD identifier and a Wikipedia article.

Property `P3083` holds one SIMBAD identifier, for example `M 31`. It matches
`ident.id` in SIMBAD, so it links a Wikidata item to a SIMBAD object. An item
is in the list when it has an article in at least one of the site's
languages. The list gives one row per item and identifier, with the item's
English and multilingual labels and its count of articles. The galaxy ingest
reads it: SIMBAD tells which items are about galaxies.

The Wikidata query service cannot return this many rows. The list comes from
QLever, a mirror of Wikidata at the University of Freiburg.

Writes, below sources/catalogues/wikidata-simbad-ids/:
- items.tsv.gz    one row per item and identifier (SPARQL TSV)
- metadata.json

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

_PREFIXES = """\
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
# Items are added more often than removed. A count under this share of the
# previous one shows a failed query.
MIN_SHARE_OF_PREVIOUS = 0.95


@dataclass(frozen=True)
class SimbadItem:
    qid: str
    # One SIMBAD identifier of the item, as Wikidata gives it.
    simbad: str
    label_en: str | None
    label_mul: str | None
    # Articles in the site's languages.
    articles: int


def items_path() -> Path:
    return OUT_DIR / ITEMS_FILE


def read_items(path: Path | None = None) -> list[SimbadItem]:
    """The rows of the list. Raises ValueError for a file that does not parse."""
    path = items_path() if path is None else path
    with gzip.open(path, "rt", encoding="utf-8", newline="\n") as file:
        lines = file.read().split("\n")
    if tuple(lines[0].split("\t")) != COLUMNS:
        raise ValueError(f"{path}: columns {lines[0]!r}")
    items = []
    for line in lines[1:]:
        if not line:
            continue
        item, simbad, en, mul, articles = map(parse_term, line.split("\t"))
        if item is None or simbad is None or articles is None:
            raise ValueError(f"{path}: row without an item, an id or a count: {line!r}")
        items.append(SimbadItem(item, simbad, en, mul, int(articles)))
    return items


class WikidataSimbadIdsDownloader(Downloader):
    name = PROVIDERS.WIKIDATA_SIMBAD_IDS
    # Wikidata gains identifiers and articles all the time.
    max_age = timedelta(days=30)

    def __init__(self, client: httpx.Client) -> None:
        super().__init__(client)
        self.out_dir = OUT_DIR
        self.out_dir.mkdir(parents=True, exist_ok=True)

    def download(self, limit: int | None = None, **kwargs: object) -> None:
        counted = download_item_list(
            self.client,
            self.out_dir / ITEMS_FILE,
            COUNT_QUERY,
            ITEMS_QUERY,
            int(self._previous_count() * MIN_SHARE_OF_PREVIOUS),
            read_items,
        )
        self._save_metadata(QLEVER_URL, counted, complete=True)
