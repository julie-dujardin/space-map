"""Match GCAT launch sites and pads to Wikidata items by position and name.

The entries of ``constants/earth_sats/gcat_qids.py`` come from these rules and a
check by hand. Wikidata has no property for a GCAT code, so a match is a guess.
A wrong item puts the wrong photograph on a pad, so the rules are strict and
most places get no match.

* A pad matches on its designator: ``SLC4E`` gives ``4e``, and one name of the item
  must have that designator and no other.
* A site matches on its name. With no name match, it takes the one item near its
  point, if there is no second one to confuse it with.

The script writes nothing. It logs each match that differs from the table, and
each entry of the table that has no match.

    uv run python scripts/match_gcat_launch_sites.py
"""

import logging
import math
import re
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

import httpx
from sqlalchemy import select

from space_map_data.constants.earth_sats import GCAT_PAD_QIDS, GCAT_SITE_QIDS
from space_map_data.download.common import load_config
from space_map_data.download.providers.wikidata.id_resolver import SPARQL_URL
from space_map_data.models.object import LaunchPad, LaunchSite
from space_map_data.utils.db import session_scope

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger("gcat-qids")

# Wikidata puts whole cosmodromes and single pads under "launch site". A pad can
# match both kinds. A site matches the first kind only, or it takes its own pad.
SITE_CLASS_ROOTS = ("Q194188", "Q1933026", "Q110146384")
PAD_CLASS_ROOTS = ("Q1353183", "Q853409", "Q87715130")

# The longest prefix that fits must come first: SLC before LC.
PAD_CODE_PREFIXES = ("SLC", "SLP", "PAD", "LC", "LA", "LP", "PU")

PAD_RADIUS_KM = 5.0
# A site is one point for a whole range. The two points of Baikonur are 24 km apart.
SITE_NAME_RADIUS_KM = 30.0
SITE_NEAR_RADIUS_KM = 2.0
SITE_RUNNER_UP_RADIUS_KM = 10.0
# A shorter name is too general to match as a part of another name.
MIN_CONTAINED_NAME_CHARS = 12

EARTH_RADIUS_KM = 6371.0


@dataclass(frozen=True)
class Facility:
    """A Wikidata item with a position that can be a launch site or a pad."""

    names: frozenset[str]
    classes: frozenset[str]
    latitude: float
    longitude: float

    def distance_km(self, place: LaunchSite | LaunchPad) -> float:
        """The distance to a GCAT place, infinite when it has no position."""
        if place.latitude is None or place.longitude is None:
            return math.inf
        phi1, phi2 = math.radians(place.latitude), math.radians(self.latitude)
        half_dlon = math.radians(self.longitude - place.longitude) / 2
        h = (
            math.sin((phi2 - phi1) / 2) ** 2
            + math.cos(phi1) * math.cos(phi2) * math.sin(half_dlon) ** 2
        )
        return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(h))


def _query(client: httpx.Client, query: str) -> list[dict]:
    response = client.post(
        SPARQL_URL,
        data={"query": query},
        headers={"Accept": "application/sparql-results+json"},
    )
    response.raise_for_status()
    return response.json()["results"]["bindings"]


def _qid(cell: Mapping[str, str]) -> str:
    return cell["value"].rsplit("/", 1)[-1]


def subclasses(client: httpx.Client, roots: Iterable[str]) -> set[str]:
    """The classes under ``roots``, with the roots."""
    values = " ".join(f"wd:{qid}" for qid in roots)
    rows = _query(
        client,
        f"SELECT DISTINCT ?cls WHERE {{ VALUES ?root {{ {values} }} "
        "?cls wdt:P279* ?root . }",
    )
    return {_qid(row["cls"]) for row in rows}


def fetch_facilities(client: httpx.Client, classes: set[str]) -> dict[str, Facility]:
    """The items of ``classes`` that have a position, by QID."""
    values = " ".join(f"wd:{qid}" for qid in sorted(classes))
    rows = _query(
        client,
        "SELECT ?item ?cls ?name ?coord WHERE {\n"
        f"  VALUES ?facility {{ {values} }}\n"
        "  ?item wdt:P31 ?facility ; wdt:P31 ?cls ; wdt:P625 ?coord .\n"
        "  OPTIONAL { ?item rdfs:label|skos:altLabel ?name . "
        'FILTER(LANG(?name)="en") }\n'
        "}",
    )
    # One row for each name and class of an item.
    names: dict[str, set[str]] = defaultdict(set)
    item_classes: dict[str, set[str]] = defaultdict(set)
    points: dict[str, tuple[float, float]] = {}
    for row in rows:
        qid = _qid(row["item"])
        item_classes[qid].add(_qid(row["cls"]))
        if "name" in row:
            names[qid].add(row["name"]["value"])
        point = re.match(r"Point\(([-0-9.]+) ([-0-9.]+)\)", row["coord"]["value"])
        if point and qid not in points:
            points[qid] = (float(point[2]), float(point[1]))
    return {
        qid: Facility(
            names=frozenset(names[qid]),
            classes=frozenset(item_classes[qid]),
            latitude=latitude,
            longitude=longitude,
        )
        for qid, (latitude, longitude) in points.items()
    }


def designators(name: str) -> frozenset[str]:
    """The words with a digit in the first part of a name. The parts after it
    are the location, whose numbers name no pad."""
    return frozenset(
        word.lower()
        for word in re.split(r"[^0-9A-Za-z]+", name.split(",")[0])
        if any(ch.isdigit() for ch in word)
    )


def pad_designators(pad: LaunchPad) -> frozenset[str]:
    """The designators of a pad, from its code when that has a known prefix.
    GCAT writes the names at Baikonur in Russian, so only the number agrees."""
    for prefix in PAD_CODE_PREFIXES:
        # A "/" comes before the launcher, which Wikidata does not have.
        rest = pad.code[len(prefix) :].split("/")[0]
        if rest and pad.code.upper().startswith(prefix):
            return designators(rest)
    return designators(pad.name or pad.short_name or "")


def _normalize(names: Iterable[str]) -> set[str]:
    """The names as letters a to z and digits, without those that have none."""
    return {re.sub(r"[^a-z0-9]", "", name.lower()) for name in names} - {""}


def name_strength(wanted: set[str], offered: set[str]) -> int:
    """2 for an equal name, 1 for a name inside another, 0 for none."""
    if wanted & offered:
        return 2
    return int(
        any(
            (a in b or b in a) and min(len(a), len(b)) >= MIN_CONTAINED_NAME_CHARS
            for a in wanted
            for b in offered
        )
    )


def match_pads(
    pads: Iterable[LaunchPad],
    ucodes: Mapping[str, str],
    facilities: Mapping[str, Facility],
) -> dict[tuple[str, str], str]:
    """The QID of each matched pad, by the ucode of its site and its code."""
    matches: dict[tuple[str, str], str] = {}
    for pad in pads:
        wanted = pad_designators(pad)
        near = [
            (distance, qid)
            for qid, facility in facilities.items()
            if (distance := facility.distance_km(pad)) <= PAD_RADIUS_KM
            and any(designators(name) == wanted for name in facility.names)
        ]
        if wanted and near:
            matches[ucodes.get(pad.site, pad.site), pad.code] = min(near)[1]
    return matches


def match_sites(
    sites: Iterable[LaunchSite], facilities: Mapping[str, Facility], taken: set[str]
) -> dict[str, str]:
    """The QID of each matched site, by ucode. An item in ``taken`` is a pad's,
    and only a name can give it to a site."""
    # GCAT has a row for each name a place had. Wikidata can use an old one.
    phases: dict[str, list[LaunchSite]] = defaultdict(list)
    for site in sites:
        phases[site.ucode or site.code].append(site)

    claims: dict[str, tuple[int, float, str]] = {}
    unnamed: dict[str, list[tuple[float, str]]] = {}
    for ucode, rows in phases.items():
        located = [row for row in rows if row.latitude is not None]
        if not located:
            continue
        place = next((row for row in located if row.code == ucode), located[0])
        # A GCAT name has the location after its first comma.
        wanted = _normalize(
            n.split(",")[0] for row in rows for n in (row.name, row.short_name) if n
        )
        near = sorted(
            (distance, qid)
            for qid, facility in facilities.items()
            if (distance := facility.distance_km(place)) <= SITE_NAME_RADIUS_KM
        )
        named = [
            (-strength, distance, qid)
            for distance, qid in near
            if (strength := name_strength(wanted, _normalize(facilities[qid].names)))
        ]
        if not named:
            unnamed[ucode] = near
            continue
        # Two sites can claim one item. The stronger claim keeps it.
        strength, distance, qid = min(named)
        claims[qid] = min(claims.get(qid, (0, 0.0, "")), (strength, distance, ucode))

    matches = {ucode: qid for qid, (_, _, ucode) in claims.items()}
    used = taken | set(claims)
    # The nearest site first: two can be near one item.
    for ucode, near in sorted(unnamed.items(), key=lambda item: item[1][:1]):
        if not near or near[0][0] > SITE_NEAR_RADIUS_KM or near[0][1] in used:
            continue
        if len(near) == 1 or near[1][0] > SITE_RUNNER_UP_RADIUS_KM:
            matches[ucode] = near[0][1]
            used.add(near[0][1])
    return matches


def log_differences(
    kind: str, found: Mapping[str, str], table: Mapping[str, str]
) -> None:
    """Log the matches that are new or different, and the entries with no match."""
    for key in sorted(found.keys() | table.keys()):
        if found.get(key) != table.get(key):
            logger.info(
                "  %s %-16s table %-11s found %s",
                kind,
                key,
                table.get(key, "-"),
                found.get(key, "-"),
            )
    same = sum(table.get(key) == qid for key, qid in found.items())
    logger.info("%ss: %d found, %d as in the table", kind, len(found), same)


def main() -> None:
    headers = {"User-Agent": load_config()["download"]["user_agent"]}
    with httpx.Client(headers=headers, timeout=120.0) as client:
        site_classes = subclasses(client, SITE_CLASS_ROOTS)
        pad_classes = subclasses(client, PAD_CLASS_ROOTS)
        facilities = fetch_facilities(client, site_classes | pad_classes)
    logger.info("%d launch facilities with a position", len(facilities))

    with session_scope() as session:
        sites = list(session.scalars(select(LaunchSite)))
        pads = match_pads(
            session.scalars(select(LaunchPad)),
            {site.code: site.ucode or site.code for site in sites},
            facilities,
        )
        of_sites = match_sites(
            sites,
            {q: f for q, f in facilities.items() if f.classes & site_classes},
            set(pads.values()),
        )

    log_differences("site", of_sites, GCAT_SITE_QIDS)
    log_differences(
        "pad",
        {f"{ucode} {code}": qid for (ucode, code), qid in pads.items()},
        {
            f"{ucode} {code}": qid
            for ucode, codes in GCAT_PAD_QIDS.items()
            for code, qid in codes.items()
        },
    )


if __name__ == "__main__":
    main()
