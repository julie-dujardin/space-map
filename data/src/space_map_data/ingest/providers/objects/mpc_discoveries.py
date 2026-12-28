"""Ingest the official discovery of each numbered minor planet, from the MPC.

Two marks of the list are left out. The number before the discoverers is the
circular that cites the name, not the discovery. The asterisk after a date says
which rules chose the discovery observation (MPEC 2010-U20); a date with one is
as official as a date without.
"""

import gzip
import logging
import re
import unicodedata
from pathlib import Path
from typing import NamedTuple

from sqlalchemy import delete, insert, select

from space_map_data.constants.nomenclature.observatories import discovery_place
from space_map_data.ingest.providers.objects.ssodnet import SPKID_OFFSET
from space_map_data.models.object import MPCDiscovery, Object
from space_map_data.utils.db import get_session

logger = logging.getLogger(__name__)

LIST_FILE = Path("sources/position/mpc_discoveries/NumberedMPs.txt.gz")

_ROW = re.compile(r" *\((\d+)\) .*? (\d{4}) (\d\d) (\d\d)[* ] (.{24}) (.+)")

# The site has 24 columns, the last 6 of which hold the naming citation if any.
_SITE_COLUMNS = 24
_CITATION_COLUMN = 18

# Sites wider than their columns: the list blanks the character after them and
# runs the rest into the discoverers.
_WIDE_SITES = (
    "Parc National des Cévennes",
    "Santa Maria de Montmagastrell",
    "Santa Maria de  Montmagastrell",
)

# "E. W.", "J.-M.", "Q.-z.", "Yu."
_INITIALS = re.compile(r"(?:[^\W\d_]{1,3}\.[ -]?)+")

# Some rows keep TeX accents: "S\'arneczky", "\v{C}rni Vrh".
_TEX_ACCENT = re.compile(r"""\{?\\(['"v])\{?\\?([^\W\d_])\}*""")
_ACCENTS = {"'": "\u0301", '"': "\u0308", "v": "\u030c"}

_BATCH = 10_000


class Discovery(NamedTuple):
    number: int
    date: str
    site: str | None
    discoverers: str


def _plain(text: str) -> str:
    """The text of a column, without its padding, trailing comma and TeX."""
    text = " ".join(text.split()).rstrip(",")
    text = _TEX_ACCENT.sub(lambda m: m[2] + _ACCENTS[m[1]], text)
    return unicodedata.normalize("NFC", text)


def _discoverers(text: str) -> str:
    """The list's names, with the initials before the surname in every row: old
    rows have "Elst, E. W., Pizarro, G.", new ones "E. W. Elst, G. Pizarro".

    A row that mixes the two forms stays as it is.
    """
    parts = re.split(r"[, ]*, *", _plain(text))
    surnames, initials = parts[::2], parts[1::2]
    if len(surnames) == len(initials) and all(map(_INITIALS.fullmatch, initials)):
        parts = [f"{i} {s}" for s, i in zip(surnames, initials, strict=True)]
    return ", ".join(parts)


def parse_row(row: str) -> Discovery | None:
    """The discovery in one row of the list, None for a row of another layout."""
    match = _ROW.fullmatch(row)
    if match is None:
        return None
    number, year, month, day, site, discoverers = match.groups()
    if site[_CITATION_COLUMN:].strip().isdigit():
        site = site[:_CITATION_COLUMN]
    for wide in _WIDE_SITES:
        if site == wide[:_SITE_COLUMNS]:
            site = wide
            discoverers = discoverers.removeprefix(wide[_SITE_COLUMNS + 1 :])
    return Discovery(
        int(number),
        f"{year}-{month}-{day}",
        _plain(site) or None,
        _discoverers(discoverers),
    )


def ingest(download_dir: Path) -> None:
    path = download_dir / LIST_FILE
    if not path.exists():
        logger.warning("MPC discovery list not found at %s — skipping", path)
        return

    session = get_session()
    by_spkid = {
        spkid: object_id
        for object_id, spkid in session.execute(
            select(Object.id, Object.spkid).where(Object.spkid > SPKID_OFFSET)
        )
    }
    rows: list[dict] = []
    malformed = unmatched = 0
    with gzip.open(path, "rt", encoding="utf-8") as lines:
        for line in lines:
            discovery = parse_row(line.rstrip("\n"))
            if discovery is None:
                malformed += bool(line.strip())
                continue
            object_id = by_spkid.get(SPKID_OFFSET + discovery.number)
            if object_id is None:
                unmatched += 1
                continue
            rows.append(
                {
                    "object_id": object_id,
                    "date": discovery.date,
                    "site": discovery.site,
                    "discoverers": discovery.discoverers,
                }
            )

    session.execute(delete(MPCDiscovery))
    for start in range(0, len(rows), _BATCH):
        session.execute(insert(MPCDiscovery), rows[start : start + _BATCH])
    session.commit()
    logger.info(
        "MPC discoveries: %d ingested, %d from a site with a page "
        "(%d of no known body, %d malformed rows)",
        len(rows),
        sum(bool(r["site"] and discovery_place(r["site"], r["date"])) for r in rows),
        unmatched,
        malformed,
    )
