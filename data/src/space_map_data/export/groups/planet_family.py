"""Planet family (``planet-``) group pages, and the planets of the Planets
category page.

One page per family of ``constants/planets/families.py``. The extrasolar
export tags the exoplanets, so their counts and the exoplanets that a page
lists come from its served planet files, as for the star families. The
planets of the Solar System get their families from the same rules
(``export/solar_planets.py``) and add to the counts and the lists.

The Planets category page is the root of the tree: the families without a
parent are below it. It counts every planet, the Solar System's and the
served exoplanets of the IAU class ``planet``, and it has the stats and the
plot of all of them.

A list puts the planets with a Wikipedia article first, most sitelinks
first, then the other planets, nearest host first. An exoplanet entry has the
diameter of its measured radius, else that of its estimated radius in a field
of its own, and the year of its discovery.

Each page has a discovery timeline: its exoplanets by the year of their
discovery. Uranus and Neptune are listed below it instead, as the only
Solar System planets with a discovery year: in the chart, they would stretch
the axis from 1781 and bin three decades of exoplanets into a few bars.
"""

import logging
from collections import Counter, defaultdict
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path

from space_map_data.constants.categories import PLANETS_SLUG
from space_map_data.constants.planets.families import (
    EARTH_MASSES_PER_JUPITER,
    EARTH_RADII_PER_JUPITER,
    FAMILIES,
    FAMILY_SLUG_PREFIX,
    JUPITER_RADIUS_CM,
    PARENTS,
)
from space_map_data.export.extrasolar.build import served
from space_map_data.export.extrasolar.planet_families import known
from space_map_data.export.extrasolar.reader import ExportReader
from space_map_data.export.groups.family_pages import (
    FamilyGroups,
    FamilyPages,
    object_sitelink_rank,
    served_metadata,
    sitelink_rank,
)
from space_map_data.export.groups.kind_plots import (
    ESTIMATED,
    MEASURED,
    MINIMUM,
    FamilySets,
)
from space_map_data.export.groups.stats import GroupExtraStats
from space_map_data.export.names import Names, ObjectNames
from space_map_data.export.notable import NotableObject
from space_map_data.export.objects.stars import PREFIX
from space_map_data.export.wikidata import WikidataEntityCache
from space_map_data.extrasolar.exoplanets.catalogues import MINIMUM_MASS
from space_map_data.extrasolar.exoplanets.iau import PLANET
from space_map_data.extrasolar.exoplanets.wikidata import planet_qid
from space_map_data.utils.paths import TILES_DIR

logger = logging.getLogger(__name__)

# As many planets as the star families list.
NOTABLE_PLANETS = 20

PAGES = FamilyPages(
    FAMILY_SLUG_PREFIX,
    PARENTS,
    "published_planet_count",
    "estimated_planet_count",
    root=PLANETS_SLUG,
)

# Significant digits of a plotted value and of a listed diameter.
PLOT_DIGITS = 4
# The planet records give radii in Jupiter radii.
JUPITER_DIAMETER_KM = 2 * JUPITER_RADIUS_CM / 1e5
# A card shows no uncertainty, so its value has error bars within this
# fraction of it.
CARD_PRECISION = 0.1


def served_planet_families_stamp(extrasolar_dir: Path = TILES_DIR) -> dict | None:
    """The family counts and the planets token of the served extrasolar
    export, None with no planets served. The pages count the families and
    list planets from the planet files, so they change with either."""
    metadata = served_metadata(extrasolar_dir)
    planets = None if metadata is None else metadata.get("planets")
    if planets is None:
        return None
    return {"families": planets["families"], "planets": planets["token"]}


@dataclass(frozen=True)
class SolarPlanets:
    """The planets of the Solar System: their category members in
    heliocentric order, and their planet records by object id."""

    members: list[NotableObject]
    records: dict[str, dict]


@dataclass
class PlanetsPage:
    """The Planets category page: every planet."""

    member_count: int
    notable_members: list[NotableObject]
    # The Solar System planets on their own, in heliocentric order.
    solar_members: list[NotableObject]
    stats: GroupExtraStats
    # Columns of kind_plots.PLANET_FILE.
    plot: dict
    # The names of the planets that the stat cards name, by object id.
    card_names: dict[str, Names] = field(default_factory=dict)


@dataclass
class PlanetGroups(FamilyGroups):
    """The family pages and the Planets page."""

    planets: PlanetsPage | None = None
    # The served planets of each host.
    hosts: Counter[int] = field(default_factory=Counter)
    # The earliest discovery year of the served planets of each host.
    host_years: dict[int, int] = field(default_factory=dict)
    # Page slug -> {discovery year: exoplanets}, the Planets page included.
    discovery_histograms: dict[str, dict[int, int]] = field(default_factory=dict)
    # Page slug -> the Solar System planets its timeline lists below it, as
    # (object id, discovery year, names), earliest first.
    listed_discoveries: dict[str, list[tuple[str, int, Names]]] = field(
        default_factory=dict
    )


@dataclass
class _Planet:
    """What the pages need of a planet."""

    object_id: str
    # The names of its system file, or of its category member.
    names: Names
    qid: str | None
    # Its published families.
    families: tuple[str, ...]
    # It has an estimated family and no published one.
    estimated_only: bool
    # pc; 0 in the Solar System, None when the render tree does not draw the
    # host.
    distance: float | None
    # (value, how it is known) of the mass (M⊕), the radius (R⊕) and the
    # semi-major axis (AU); (None, None) without a value.
    mass: tuple[float | None, int | None]
    radius: tuple[float | None, int | None]
    axis: tuple[float | None, int | None]
    # True for an exoplanet with an object entry.
    entry: bool = False
    # An exoplanet's host.
    host: int | None = None
    # A Solar System planet's category member.
    body: NotableObject | None = None
    # The diameter of a measured radius, else None.
    diameter_km: float | None = None
    # The diameter of an estimated radius, else None.
    estimated_diameter_km: float | None = None
    # The discovery year, as YYYY.
    discovery_year: str | None = None
    # A card can show its radius.
    precise_radius: bool = False
    # Its estimated families: those that are not published.
    estimated: tuple[str, ...] = ()


def build_planet_family_groups(
    names: ObjectNames,
    solar: SolarPlanets,
    extrasolar_dir: Path = TILES_DIR,
) -> PlanetGroups:
    """Counts, child families and listed planets of every planet- page, and
    the Planets page.

    With no planets served, the pages count and list the Solar System only.
    """
    out = PlanetGroups()
    exoplanets: list[_Planet] = []
    listed: list[dict] = []
    root = extrasolar_dir / "v1" / "x"
    with served(extrasolar_dir):
        if not (root / "metadata.json").exists():
            logger.warning("Planet pages without exoplanets: no export at %s", root)
        else:
            reader = ExportReader(root)
            if "planets" not in reader.metadata:
                logger.warning("Planet pages without exoplanets: none served")
            else:
                listed = reader.metadata["planets"]["families"]
                exoplanets = [
                    _planet(record, object_id, names, distance)
                    for object_id, names, record, distance in planet_records(reader)
                ]
    planets = [*_solar_planets(solar), *exoplanets]

    exo_counts = {entry["slug"]: entry for entry in listed}
    solar_counts = Counter(f for p in planets if p.body for f in p.families)
    PAGES.count(
        out,
        (
            (
                family,
                exo_counts.get(family, {}).get("published", 0) + solar_counts[family],
                exo_counts.get(family, {}).get("estimated", 0),
            )
            for family in FAMILIES
        ),
    )
    ranked = _ranked(planets, names.entities)
    out.notable_members = _family_lists(ranked, names)
    out.planets = _planets_page(planets, ranked, names, out.member_counts)
    out.hosts = Counter(p.host for p in exoplanets if p.host is not None)
    out.host_years = _host_years(exoplanets)
    out.discovery_histograms = _discovery_histograms(exoplanets)
    out.listed_discoveries = _listed_discoveries(planets)
    logger.info(
        "Planet pages: %d planets (%d exoplanets), %d families, %d with planets,"
        " %d with listed planets",
        len(planets),
        len(exoplanets),
        len(FAMILIES),
        sum(1 for n in out.member_counts.values() if n),
        len(out.notable_members),
    )
    return out


def _discovery_histograms(exoplanets: list[_Planet]) -> dict[str, dict[int, int]]:
    """The exoplanets of each page by the year of their discovery, the Planets
    page included. A page counts a planet of a published or an estimated
    family, as its member count does; both lists hold the parent families."""
    out: dict[str, dict[int, int]] = defaultdict(dict)
    for planet in exoplanets:
        if planet.discovery_year is None:
            continue
        year = int(planet.discovery_year)
        for slug in PAGES.pages_of((*planet.families, *planet.estimated)):
            out[slug][year] = out[slug].get(year, 0) + 1
    return dict(out)


def _listed_discoveries(
    planets: list[_Planet],
) -> dict[str, list[tuple[str, int, Names]]]:
    """The Solar System planets with a discovery year, on each page that
    would count them in its timeline, earliest first."""
    dated = sorted(
        (int(p.discovery_year), p.object_id, p)
        for p in planets
        if p.body is not None and p.discovery_year is not None
    )
    out: dict[str, list[tuple[str, int, Names]]] = defaultdict(list)
    for year, object_id, planet in dated:
        for slug in PAGES.pages_of((*planet.families, *planet.estimated)):
            out[slug].append((object_id, year, planet.names))
    return dict(out)


def _host_years(exoplanets: list[_Planet]) -> dict[int, int]:
    """The year of the first discovery of a planet around each host."""
    out: dict[int, int] = {}
    for planet in exoplanets:
        if planet.host is None or planet.discovery_year is None:
            continue
        year = int(planet.discovery_year)
        out[planet.host] = min(year, out.get(planet.host, year))
    return out


def _plotted(
    record: dict, name: str, scale: float = 1.0
) -> tuple[float | None, int | None]:
    """A value of a planet record for the plot and the stats, and how it is
    known. A limit or an assumed value is no value."""
    found = known(record, name, scale)
    if found is None or found.point is None:
        return None, None
    if not found.measured:
        return found.point, ESTIMATED
    if name == "mass" and record["values"].get("mass_kind") == MINIMUM_MASS:
        return found.point, MINIMUM
    return found.point, MEASURED


def measured_diameter_km(record: dict) -> float | None:
    """The diameter of the planet record's radius, when it is measured."""
    diameter, how = _plotted(record, "radius", JUPITER_DIAMETER_KM)
    return _round(diameter) if how == MEASURED else None


def estimated_diameter_km(record: dict) -> float | None:
    """The diameter of the planet record's radius, when it is an estimate."""
    diameter, how = _plotted(record, "radius", JUPITER_DIAMETER_KM)
    return _round(diameter) if how == ESTIMATED else None


def _planet(
    record: dict,
    object_id: str,
    names: Names,
    distance: float | None,
    body: NotableObject | None = None,
) -> _Planet:
    """A Solar System planet from its record and its category member
    (``body``), or an exoplanet from its system file record."""
    mass = _plotted(record, "mass", EARTH_MASSES_PER_JUPITER)
    year = record["values"].get("discovery_year")
    discovery_year = None if year is None else str(year)
    entry = body is None and record["object"]
    return _Planet(
        object_id=object_id,
        names=names,
        qid=body.wikidata_qid
        if body
        else (planet_qid(record["cross_ids"]) if entry else None),
        families=tuple(record["families"]),
        estimated_only=bool(not record["families"] and record["families_estimated"]),
        distance=distance,
        mass=mass,
        radius=_plotted(record, "radius", EARTH_RADII_PER_JUPITER),
        axis=_plotted(record, "semi_major_axis"),
        entry=entry,
        host=record.get("host"),
        body=None if body is None else replace(body, date=discovery_year),
        diameter_km=measured_diameter_km(record),
        estimated_diameter_km=estimated_diameter_km(record),
        discovery_year=discovery_year,
        precise_radius=body is not None or _precise_radius(record),
        estimated=tuple(record["families_estimated"]),
    )


def _precise_radius(record: dict) -> bool:
    """Whether both error bars of the radius are within CARD_PRECISION of it."""
    values = record["values"]
    value = values.get("radius")
    errors = (values.get("radius_error_upper"), values.get("radius_error_lower"))
    return value is not None and all(
        e is not None and e <= CARD_PRECISION * value for e in errors
    )


def _solar_planets(solar: SolarPlanets) -> list[_Planet]:
    """The planets of the Solar System that have a planet record."""
    return [
        _planet(
            solar.records[member.object_id],
            member.object_id,
            member.names,
            0.0,
            body=member,
        )
        for member in solar.members
        if member.object_id in solar.records
    ]


def planet_records(
    reader: ExportReader,
) -> Iterator[tuple[str, Names, dict, float | None]]:
    """The object id, names, record and host distance [pc] of every served planet
    of the IAU class planet, by system file, then host and number."""
    hosts = reader.planet_hosts()
    keys = sorted({host["system"] for host in hosts.values()})
    with ThreadPoolExecutor(8) as pool:
        systems = list(pool.map(reader.system, keys))
    for system in systems:
        distances = {host["id"]: host["distance"] for host in system["hosts"]}
        for planet in system["planets"]:
            if planet["class"] == PLANET:
                yield (
                    f"{PREFIX}{planet['host']}-b-{planet['number']}",
                    Names(planet["name"], planet["names"]),
                    planet,
                    distances[planet["host"]],
                )


def _rank(planet: _Planet, wikidata_entities: WikidataEntityCache) -> tuple[int, bool]:
    """The sitelinks of the planet's item, and whether one is an article in a
    language of the site."""
    rank = sitelink_rank if planet.body is None else object_sitelink_rank
    return rank(wikidata_entities, planet.qid)


def _ranked(
    planets: list[_Planet], wikidata_entities: WikidataEntityCache
) -> list[tuple[_Planet, int | None]]:
    """Every planet in list order, with its sitelinks when an article puts it
    first. The planets with a Wikipedia article in a language of the site
    come first, most sitelinks first. The others follow, nearest host first."""
    entries = [planet for planet in planets if planet.qid]
    with ThreadPoolExecutor(8) as pool:
        ranks = dict(
            zip(
                (p.object_id for p in entries),
                pool.map(lambda p: _rank(p, wikidata_entities), entries),
            )
        )
    first = sorted(
        (p for p in entries if ranks[p.object_id][1]),
        key=lambda p: (-ranks[p.object_id][0], p.object_id),
    )
    chosen = {p.object_id for p in first}
    rest = sorted(
        (p for p in planets if p.object_id not in chosen),
        key=lambda p: (p.distance is None, p.distance or 0.0, p.object_id),
    )
    return [(p, ranks[p.object_id][0]) for p in first] + [(p, None) for p in rest]


def _names(planet: _Planet, names: ObjectNames) -> Names:
    """The names of the planet's page: those of its entry, else those of its
    system file or its category member."""
    return (names.find(planet.object_id) if planet.entry else None) or planet.names


def _member(
    planet: _Planet, sitelinks: int | None, names: ObjectNames
) -> NotableObject:
    """The list entry of a planet. A Solar System planet keeps its category
    member."""
    if planet.body is not None:
        return replace(planet.body, sitelinks_count=sitelinks)
    return NotableObject(
        object_id=planet.object_id,
        wikidata_qid=planet.qid,
        names=_names(planet, names),
        diameter_km=planet.diameter_km,
        estimated_diameter_km=planet.estimated_diameter_km,
        date=planet.discovery_year,
        extrasolar=True,
        sitelinks_count=sitelinks,
    )


def _family_lists(
    ranked: list[tuple[_Planet, int | None]], names: ObjectNames
) -> dict[str, list[NotableObject]]:
    """The planets that each family page lists. A published family only: a
    page lists what the measured values say."""
    out: dict[str, list[NotableObject]] = defaultdict(list)
    for planet, sitelinks in ranked:
        lists = [
            members
            for family in planet.families
            if len(members := out[PAGES.slug(family)]) < NOTABLE_PLANETS
        ]
        if not lists:
            continue
        # Only for a listed planet: the entities stay in a shared cache.
        member = _member(planet, sitelinks, names)
        for members in lists:
            members.append(member)
    return {slug: members for slug, members in out.items() if members}


def _planets_page(
    planets: list[_Planet],
    ranked: list[tuple[_Planet, int | None]],
    names: ObjectNames,
    member_counts: dict[str, int],
) -> PlanetsPage:
    """The Planets page: every planet, its list, its stats and its plot."""
    solar_members = [p.body for p in planets if p.body is not None]
    stats = GroupExtraStats(
        solar_member_count=len(solar_members),
        exoplanet_count=len(planets) - len(solar_members),
        published_planet_count=sum(1 for p in planets if p.families),
        estimated_planet_count=sum(1 for p in planets if p.estimated_only),
        planet_family_count=sum(1 for n in member_counts.values() if n),
    )
    card_names: dict[str, Names] = {}
    # A wide error bar can hide a disk's glow (HD 100546 b, radius ±42%).
    largest = _largest([p for p in planets if p.precise_radius], names)
    if largest is not None:
        card, page = largest
        stats.largest_planet = card
        card_names[card["primary_id"]] = page
    first = _first_exoplanet(planets, names)
    if first is not None:
        card, page = first
        stats.first_exoplanet = card
        card_names[card["primary_id"]] = page
    return PlanetsPage(
        member_count=len(planets),
        notable_members=[
            _member(planet, sitelinks, names)
            for planet, sitelinks in ranked[:NOTABLE_PLANETS]
        ],
        solar_members=solar_members,
        stats=stats,
        plot=_plot(planets),
        card_names=card_names,
    )


def _largest(planets: list[_Planet], names: ObjectNames) -> tuple[dict, Names] | None:
    """The planet with the largest measured radius, as {primary_type,
    primary_id, name, radius_earth}, and the names of its page."""
    found = [p for p in planets if p.radius[1] == MEASURED]
    if not found:
        return None
    best = max(found, key=lambda p: (p.radius[0], p.object_id))
    page = _names(best, names)
    return {
        "primary_type": "object",
        "primary_id": best.object_id,
        "name": page.name,
        "radius_earth": _round(best.radius[0]),
    }, page


def _first_exoplanet(
    planets: list[_Planet], names: ObjectNames
) -> tuple[dict, Names] | None:
    """The exoplanet with the earliest discovery year, as {primary_type,
    primary_id, name, discovery_year}, and the names of its page. In a tie, a
    planet with an object entry goes first."""
    found = [
        (int(p.discovery_year), not p.entry, p.object_id, p)
        for p in planets
        if p.body is None and p.discovery_year is not None
    ]
    if not found:
        return None
    year, _, _, best = min(found)
    page = _names(best, names)
    return {
        "primary_type": "object",
        "primary_id": best.object_id,
        "name": page.name,
        "discovery_year": year,
    }, page


def _round(x: float | None) -> float | None:
    return None if x is None else float(f"{x:.{PLOT_DIGITS}g}")


def _plot(planets: list[_Planet]) -> dict:
    """Columns of every planet, Solar System first: its object id and name,
    the mass (M⊕), the radius (R⊕) and the semi-major axis (AU), each with
    how it is known, and the family pages it is on. `solar` names the planets
    of the first rows."""
    names = ("mass", "radius", "semi_major_axis")
    columns: dict[str, list] = {
        column: [] for name in names for column in (name, f"{name}_flag")
    }
    sets = FamilySets()
    family_set = []
    for planet in planets:
        for name, (value, flag) in zip(
            names, (planet.mass, planet.radius, planet.axis), strict=True
        ):
            columns[name].append(_round(value))
            columns[f"{name}_flag"].append(flag)
        published = PAGES.pages_of(planet.families)
        family_set.append(
            sets.index(
                (p for p in published if p != PLANETS_SLUG),
                (p for p in PAGES.pages_of(planet.estimated) if p != PLANETS_SLUG),
            )
        )
    return {
        "id": [p.object_id for p in planets],
        "name": [p.names.name for p in planets],
        **columns,
        "family_set": family_set,
        "family_sets": sets.sets,
        "solar": [p.object_id for p in planets if p.body is not None],
    }
