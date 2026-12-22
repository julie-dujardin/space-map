"""Planets, their host stars, star systems and galaxies in the search index.

Source files, in the extrasolar export (`space-map-tiles/v1/x/`):

    metadata.json               the planets and systems sections, with their tokens and paths
    planets/index.json.gz       every host, with its system
    planets/{system}.json.gz    the hosts and planets of one system
    systems/index.json.gz       the star systems that a page draws up close, with their held stars

A host is an object document with the ID `x-<id>`, which the app routes as
any star of the catalogue. A host with an entry has main's object document
under that ID, with or without a description, so it gets the planet facts on
that document instead: a second document with the same ID replaces the first,
and main's has the localized names, the image and the sitelinks. A planet is
a document of its own kind, keyed as its page is: `x-<host>-b-<n>`. A planet
with an entry takes the descriptions and aliases, the sitelinks and the
thumbnail of main's document of that entry, which is not indexed on its own.

A star system or a held star ("Kepler-16 A") of the systems index makes no
document. It is in search only when main indexes its entry, which needs a
Wikipedia extract, as a star's does. The document of a held star then takes the
ID and name of its system.

The names are those of the pages (`export.names`), from the `name` and
`names` of the system files: `name` and `name_{lang}`, and for a planet
`host_name` and `host_name_{lang}`.

The root `classes` of a document are its type and the class pages it is on. A
star has the pages of its families, published and estimated. A node of a star
system has no family: its stars do. A galaxy has the pages of its galaxy
families, published and estimated, and the Galaxies page. A nebula has the
pages of its families (`nebula_families` of its Extended row) and the Nebulae
page. A star cluster and a group of galaxies are on no class page: each has
its type and `class-<class>`, the class of its Metadata row ("open cluster"
is `class-open-cluster`), which a cluster of no known kind lacks. A planet of the IAU class `planet` has its families. A
companion of another class gets no family from the export, but it is a brown
dwarf or lighter, so the Stars row lists it with the brown dwarfs. A host of a
planet of the class planet is on
the Planetary Systems page, a pair that a planet circles too.

The root `star_count` is on a star system and `planet_count`, of the class
planet alone, on a planetary system, so a range on one leaves that kind of
system.

The root `constellation` is the IAU abbreviation ("Ori") of the constellation
that holds the position of the object's home row, and `distance_ly` its
distance in light years: where the site places a star, else the adopted
distance of its row, which is comoving. A planet has those of its host. The
galaxy of the Sun and the groups that hold it are in every direction, so they
have no constellation.
"""

import gzip
import json
import logging
from collections import Counter, defaultdict
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
from astropy.coordinates import SkyCoord

from space_map_data.constants.categories import (
    PLANETARY_SYSTEMS_SLUG,
    STAR_SYSTEMS_SLUG,
    STARS_SLUG,
)
from space_map_data.export.extrasolar.build import served
from space_map_data.export.extrasolar.nebulae import FAMILY_MASKS
from space_map_data.export.extrasolar.reader import ExportReader
from space_map_data.export.groups.distributions import LIGHT_YEARS_PER_PC
from space_map_data.export.groups.galaxy_family import (
    galaxy_pages,
    listed_galaxy_families,
)
from space_map_data.export.groups.nebula_family import (
    listed_nebula_families,
    nebula_pages,
)
from space_map_data.export.groups.planet_family import PAGES as PLANET_PAGES
from space_map_data.export.groups.planet_family import measured_diameter_km
from space_map_data.export.groups.records import star_distances
from space_map_data.export.groups.star_family import (
    SUFFIXES,
    served_families,
    star_pages,
)
from space_map_data.export.groups.star_lineup import drawable_star_radii
from space_map_data.export.objects.stars import (
    GALAXY_GROUP_TYPE,
    GALAXY_TYPE,
    NEBULA_TYPE,
    PLANET_ID,
    STAR_CLUSTER_TYPE,
    SYSTEM_TYPES,
)
from space_map_data.export.objects.stars import PREFIX as STAR_PREFIX
from space_map_data.extrasolar.clusters.rows import STAR_CLUSTER
from space_map_data.extrasolar.exoplanets.iau import PLANET
from space_map_data.extrasolar.ids import table_of
from space_map_data.extrasolar.tables import (
    EXTENDED,
    METADATA,
    POINT_SOURCE,
    SYSTEM,
    TABLES,
)

from .base import extrasolar_pk, planet_pk
from .objects import build_object_documents

logger = logging.getLogger(__name__)

# Catalogues whose catalogue id is a name of the star. The archive's are
# numbers such as `2.58355`.
NAME_CATALOGUES = frozenset({"iau", "exoplanet-eu", "open-exoplanet-catalogue"})
# How a numbered catalogue id reads, by (catalogue, release). A star keeps
# the DR3 id that its DR4 row claims, so both releases' numbers find it.
NUMBERED = {
    ("gaia", "dr4"): "Gaia DR4 {}",
    ("gaia", "dr3"): "Gaia DR3 {}",
    ("hip", "2007"): "HIP {}",
    ("hd", "1949"): "HD {}",
}
# The types that are on no class page.
_TYPE_ALONE = frozenset({STAR_CLUSTER_TYPE, GALAXY_GROUP_TYPE})
# The home tables of the stars that `star_distances` places.
_STAR_TABLES = frozenset({POINT_SOURCE.number, SYSTEM.number})


def _read(root: Path, path: str, token: str) -> dict:
    content = json.loads(gzip.decompress((root / path).read_bytes()))
    if content["token"] != token:
        raise ValueError(f"{path}: token {content['token']}, expected {token}")
    return content


def designations(host: dict) -> list[str]:
    """The names and numbers a host goes by, besides its name."""
    found = []
    if host["catalogue_name"]:
        found.append(host["catalogue_name"])
    for item in host["cross_ids"]:
        catalogue, release, value = (
            item["catalogue"],
            item["release"],
            item["catalogue_id"],
        )
        if (catalogue, release) in NUMBERED:
            found.append(NUMBERED[catalogue, release].format(value))
        elif catalogue in NAME_CATALOGUES:
            found.append(value)
    return list(dict.fromkeys(found))


def host_document(host: dict) -> dict[str, Any]:
    obj: dict[str, Any] = {
        "id": f"x-{host['id']}",
        "type": host["class"].replace(" ", "_"),
        "extrasolar": True,
    }
    names = [name for name in designations(host) if name != host["name"]]
    if names:
        obj["designations"] = names
    return {
        "id": extrasolar_pk(host["id"]),
        "kind": "object",
        "name": host["name"],
        "object": obj,
    } | {f"name_{lang}": n for lang, n in host["names"].items()}


def _planet_classes(planet: dict) -> list[str]:
    if planet["class"] != PLANET:
        return star_pages(["brown-dwarf"])
    families = [*planet["families"], *planet["families_estimated"]]
    return PLANET_PAGES.pages_of(families)


def planet_document(planet: dict, system: int, host: dict) -> dict[str, Any]:
    values = planet["values"]
    fields: dict[str, Any] = {
        "host_id": f"x-{planet['host']}",
        "number": planet["number"],
        "system_id": f"x-{system}",
        "host_name": host["name"],
        "designation": planet["designation"],
        "class": planet["class"],
        "status": planet["status"],
    }
    aliases = [name for name in planet["aliases"] if name != planet["name"]]
    if aliases:
        fields["aliases"] = aliases
    for name in ("discovery_year", "discovery_method"):
        if name in values:
            fields[name] = values[name]
    fields |= {f"host_name_{lang}": n for lang, n in host["names"].items()}
    doc: dict[str, Any] = {
        "id": planet_pk(planet["host"], planet["number"]),
        "kind": "planet",
        "name": planet["name"],
        "planet": fields,
        "classes": _planet_classes(planet),
    } | {f"name_{lang}": n for lang, n in planet["names"].items()}
    diameter = measured_diameter_km(planet)
    if diameter is not None:
        doc["diameter_km"] = diameter
    return doc


# Root fields of an object document that a planet document takes from it.
_ENTRY_FIELDS = ("sitelinks_count", "thumbnail")
_ENTRY_PREFIXES = ("description_",)


def _add_entry(planet: dict[str, Any], doc: dict[str, Any]) -> None:
    """Put the fields of main's object document `doc` of a planet's entry on
    the planet document `planet`."""
    for key, value in doc.items():
        if key in _ENTRY_FIELDS or key.startswith(_ENTRY_PREFIXES):
            planet[key] = value
    for key, value in doc["object"].items():
        if key.startswith("aliases_"):
            planet["planet"][key] = value


def _add_planet_facts(obj: dict[str, Any], host: dict[str, Any]) -> None:
    """Put the planet facts of the host object `host` on main's object `obj`.
    Main's type and names stay."""
    obj["extrasolar"] = True
    found = obj.get("designations", [])
    names = [name for name in host.get("designations", []) if name not in found]
    if names:
        obj["designations"] = found + names


def _add_system_facts(obj: dict[str, Any], facts: dict[str, Any]) -> None:
    """Put the facts of a system or held star on the object `obj` of the
    document with its ID. Its type stays."""
    obj["extrasolar"] = True
    obj.update(facts)


def _add_class_facts(
    stars: list[dict[str, Any]],
    planets: dict[str, dict[str, Any]],
    extrasolar_dir: Path,
) -> None:
    """Put the `classes` on each star, system, galaxy, star cluster, group of
    galaxies and nebula, its stars on each system and the planets of the class
    planet on each planetary system. A tile holds many of them, so they are
    read together."""
    singles = {}
    systems = {}
    galaxies = {}
    nebulae = {}
    alone = {}
    for doc in stars:
        id_ = int(doc["id"].removeprefix(STAR_PREFIX))
        if doc["object"]["type"] == GALAXY_TYPE:
            doc["classes"] = [GALAXY_TYPE, *galaxy_pages(())]
            galaxies[id_] = doc
        elif doc["object"]["type"] in _TYPE_ALONE:
            doc["classes"] = [doc["object"]["type"]]
            alone[id_] = doc
        elif doc["object"]["type"] == NEBULA_TYPE:
            doc["classes"] = [NEBULA_TYPE, *nebula_pages(0, [])]
            nebulae[id_] = doc
        elif doc["object"]["type"] in SYSTEM_TYPES.values():
            doc["classes"] = [doc["object"]["type"], STAR_SYSTEMS_SLUG]
            systems[id_] = doc
        else:
            doc["classes"] = [doc["object"]["type"], *star_pages(())]
            singles[id_] = doc
    root = extrasolar_dir / "v1" / "x"
    with served(extrasolar_dir):
        if stars and (root / "metadata.json").exists():
            reader = ExportReader(root)
            rows = reader.rows(SYSTEM.slug, sorted(systems), ["stars"])
            for id_, row in rows.items():
                systems[id_]["star_count"] = row["stars"]
            listed = served_families(reader.metadata)
            columns = sorted(
                {f["column"] + suffix for f in listed for suffix in SUFFIXES}
            )
            rows = reader.rows(METADATA.slug, sorted(singles | systems), columns)
            for id_, row in rows.items():
                pages = star_pages(
                    f["slug"]
                    for f in listed
                    if any(
                        row[f["column"] + suffix] >> f["bit"] & 1 for suffix in SUFFIXES
                    )
                )
                if id_ in singles:
                    singles[id_]["classes"] = [singles[id_]["object"]["type"], *pages]
                else:
                    # A system is no star of the Stars page.
                    systems[id_]["classes"] += [p for p in pages if p != STARS_SLUG]
            bits = [
                entry["slug"] for entry in listed_galaxy_families(reader.metadata, root)
            ]
            columns = ["galaxy_families", "galaxy_families_estimated"]
            rows = reader.rows(METADATA.slug, sorted(galaxies), columns)
            for id_, row in rows.items():
                mask = row["galaxy_families"] | row["galaxy_families_estimated"]
                galaxies[id_]["classes"] = [
                    GALAXY_TYPE,
                    *galaxy_pages(
                        family for bit, family in enumerate(bits) if mask >> bit & 1
                    ),
                ]
            for id_, row in reader.rows(
                METADATA.slug, sorted(alone), ["class"]
            ).items():
                if row["class"] != STAR_CLUSTER:
                    alone[id_]["classes"].append(
                        "class-" + row["class"].replace(" ", "-")
                    )
            listed = listed_nebula_families(reader.metadata, root)
            column = FAMILY_MASKS.name
            rows = reader.rows(EXTENDED.slug, sorted(nebulae), [column])
            for id_, row in rows.items():
                nebulae[id_]["classes"] = [
                    NEBULA_TYPE,
                    *nebula_pages(row[column] or 0, listed),
                ]
    hosted = Counter(
        doc["planet"]["host_id"]
        for doc in planets.values()
        if doc["planet"]["class"] == PLANET
    )
    for doc in stars:
        if count := hosted[doc["id"]]:
            doc["classes"].append(PLANETARY_SYSTEMS_SLUG)
            doc["planet_count"] = count


def build_extrasolar_documents(
    extrasolar_dir: Path, export_dir: Path | None = None
) -> Iterator[dict[str, Any]]:
    """The object documents of the main export in `export_dir`, then the host
    and planet documents of the extrasolar export. A host with an object
    document gets its planet facts there and no document of its own. A planet
    with an entry gets the descriptions, aliases, sitelinks and thumbnail of
    the entry on its own document. A system or held star with an indexed
    document gets its facts there."""
    hosts, planets = _read_documents(extrasolar_dir)
    systems = _read_system_facts(extrasolar_dir)
    objects = (
        ()
        if export_dir is None
        else build_object_documents(export_dir, set(hosts) | set(planets))
    )
    merged = 0
    entries = 0
    # Held back: the facts of the stars are read for all of them at once.
    stars: list[dict[str, Any]] = []
    for doc in objects:
        if PLANET_ID.match(doc["id"]):
            # The entry of a planet the extrasolar export does not serve has no page.
            if (planet := planets.get(doc["id"])) is not None:
                _add_entry(planet, doc)
                entries += 1
            continue
        host = hosts.pop(doc["id"], None)
        if host is not None:
            _add_planet_facts(doc["object"], host["object"])
            merged += 1
        if (facts := systems.get(doc["id"])) is not None:
            _add_system_facts(doc["object"], facts)
            merged += 1
        if doc["id"].startswith(STAR_PREFIX):
            stars.append(doc)
        else:
            yield doc
    logger.info(
        "Put the facts of %d hosts and systems on their object documents, and"
        " the entries of %d planets on their planet documents",
        merged,
        entries,
    )
    for key, host in hosts.items():
        if (facts := systems.get(key)) is not None:
            _add_system_facts(host["object"], facts)
        stars.append(host)
    _add_class_facts(stars, planets, extrasolar_dir)
    _mark_drawable(stars, extrasolar_dir)
    _add_place_facts(stars, planets, extrasolar_dir)
    yield from stars
    yield from planets.values()


def _mark_drawable(stars: list[dict[str, Any]], extrasolar_dir: Path) -> None:
    """Give the stars and systems a row can draw the size it draws them at."""
    if not stars:
        return
    root = extrasolar_dir / "v1" / "x"
    ids = [int(doc["id"].removeprefix(STAR_PREFIX)) for doc in stars]
    with served(extrasolar_dir):
        if not (root / "metadata.json").exists():
            logger.warning("No star is drawable: no export at %s", root)
            return
        radii = drawable_star_radii(ExportReader(root), ids)
    for id_, doc in zip(ids, stars):
        if id_ in radii:
            doc["object"]["drawable"] = True
            doc["diameter_km"] = 2 * radii[id_]
    logger.info("%d of %d stars and systems can be drawn", len(radii), len(ids))


def _around_sun(reader: ExportReader) -> set[int]:
    """The galaxy of the Sun and the groups that hold it."""
    found: set[int] = set()
    id_ = reader.metadata.get("home_galaxy")
    while id_ is not None and id_ not in found:
        found.add(id_)
        id_ = reader.rows(METADATA.slug, [id_], ["parent"]).get(id_, {}).get("parent")
    return found


def _add_place_facts(
    stars: list[dict[str, Any]],
    planets: dict[str, dict[str, Any]],
    extrasolar_dir: Path,
) -> None:
    """Put the `constellation` and the `distance_ly` on each star, system,
    galaxy, star cluster, group of galaxies and nebula, and those of its host
    on each planet."""
    root = extrasolar_dir / "v1" / "x"
    docs = {int(doc["id"].removeprefix(STAR_PREFIX)): doc for doc in stars}
    by_table: dict[int, list[int]] = defaultdict(list)
    for id_ in sorted(docs):
        by_table[int(table_of(id_))].append(id_)
    with served(extrasolar_dir):
        if not stars or not (root / "metadata.json").exists():
            return
        reader = ExportReader(root)
        distances = star_distances(
            reader, [id_ for id_ in sorted(docs) if table_of(id_) in _STAR_TABLES]
        )
        places: dict[int, tuple[float, float]] = {}
        for table in TABLES:
            ids = by_table.get(table.number, [])
            served_columns = reader.metadata["tables"][table.slug]["columns"]
            names = {column["name"] for column in served_columns}
            if not ids or "ra" not in names:
                continue
            # A star's is where `star_distances` places it.
            column = (
                None
                if table.number in _STAR_TABLES
                else next(
                    (c for c in ("adopted_distance", "distance") if c in names), None
                )
            )
            columns = ["ra", "dec", *([column] if column else [])]
            for id_, row in reader.rows(table.slug, ids, columns).items():
                if row["ra"] is not None and row["dec"] is not None:
                    places[id_] = row["ra"], row["dec"]
                if column and row[column] and np.isfinite(row[column]):
                    distances[id_] = row[column]
        for id_ in _around_sun(reader):
            places.pop(id_, None)
    if places:
        ra, dec = np.array(list(places.values())).T
        sky = SkyCoord(ra, dec, unit="deg")
        for id_, name in zip(places, sky.get_constellation(short_name=True)):
            docs[id_]["constellation"] = str(name)
    for id_, distance in distances.items():
        docs[id_]["distance_ly"] = distance * LIGHT_YEARS_PER_PC
    hosts = {doc["id"]: doc for doc in stars}
    for planet in planets.values():
        host = hosts.get(planet["planet"]["host_id"], {})
        for field in ("constellation", "distance_ly"):
            if field in host:
                planet[field] = host[field]
    logger.info(
        "%d of %d stars, systems, galaxies and nebulae have a constellation"
        " and %d a distance",
        len(places),
        len(docs),
        len(distances),
    )


def _read_documents(
    extrasolar_dir: Path,
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """The host and the planet documents of the export, by ID."""
    root = extrasolar_dir / "v1" / "x"
    metadata_path = root / "metadata.json"
    if not metadata_path.exists():
        logger.warning("No extrasolar export at %s: no planets to index", root)
        return {}, {}
    section = json.loads(metadata_path.read_text()).get("planets")
    if section is None:
        logger.warning("The extrasolar export at %s has no planets", root)
        return {}, {}
    token = section["token"]
    index = _read(root, section["index"], token)
    hosts: dict[str, dict[str, Any]] = {}
    planets: dict[str, dict[str, Any]] = {}
    for key in sorted({host["system"] for host in index["hosts"]}):
        system = _read(root, section["system"].replace("{key}", str(key)), token)
        by_id = {host["id"]: host for host in system["hosts"]}
        for host in system["hosts"]:
            if host["planets"]:
                doc = host_document(host)
                hosts[doc["id"]] = doc
        for planet in system["planets"]:
            doc = planet_document(planet, key, by_id[planet["host"]])
            planets[doc["id"]] = doc
    logger.info("Indexing %d planets and %d host stars", len(planets), len(hosts))
    return hosts, planets


def _read_system_facts(extrasolar_dir: Path) -> dict[str, dict[str, Any]]:
    """The facts of each named system and each held star of the systems
    index, by ID. Those of a system are empty: it needs only its key here."""
    root = extrasolar_dir / "v1" / "x"
    metadata_path = root / "metadata.json"
    if not metadata_path.exists():
        return {}
    section = json.loads(metadata_path.read_text()).get("systems")
    if section is None:
        logger.warning("The extrasolar export at %s has no systems index", root)
        return {}
    index = _read(root, section["index"], section["token"])
    facts: dict[str, dict[str, Any]] = {}
    for system in index["systems"]:
        key = extrasolar_pk(system["id"])
        if system["name"]:
            facts[key] = {}
        for held in system["held"]:
            facts[extrasolar_pk(held["id"])] = {
                "system_id": key,
                "system_name": system["name"],
            }
    return facts
