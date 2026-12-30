"""The spacecraft whose observations the served data is made from.

The sources name them where they are defined: the texture and catalogue
manifests, and the `observers` of the provider classes. `Observers` links each
one to its page, and gives the reverse list: what each craft gave the app, and
what it discovered.
"""

import logging
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

import pyarrow.compute as pc
from sqlalchemy.orm import Session, joinedload

from space_map_data.constants.categories import COMETS_SLUG, PLANETS_SLUG
from space_map_data.constants.manifests import Observer, check_observers
from space_map_data.constants.manifests.catalogues import (
    MANIFESTS_DIR,
    load_catalogues,
)
from space_map_data.constants.manifests.textures import load_entries
from space_map_data.constants.providers import BASE_LOCALE, LANGUAGES
from space_map_data.download.common import PROVIDERS_CLASSES
from space_map_data.export.extrasolar.planets import read_planets
from space_map_data.export.groups.bundles import group_name
from space_map_data.export.groups.registry import GROUP_BY_SLUG
from space_map_data.export.names import Names, ObjectNames
from space_map_data.export.systems import layer_identity
from space_map_data.extrasolar.exoplanets.catalogues import SPACE_FACILITIES
from space_map_data.extrasolar.exoplanets.iau import PLANET
from space_map_data.extrasolar.registry import NoRegistry, Registry
from space_map_data.models.object import Object, ObjectType
from space_map_data.utils.paths import REGISTRY_ROOT, SOURCES_TEXTURES_DIR

logger = logging.getLogger(__name__)

MAP = "map"
CATALOGUE = "catalogue"
DATA = "data"

COMET = "comet"
EXOPLANET = "exoplanet"
# The page that lists every object of a kind.
_DISCOVERY_PAGES = {COMET: COMETS_SLUG, EXOPLANET: PLANETS_SLUG}

_MAP_TITLES = {
    "cylindrical": "surface map",
    "cylindrical_monthly": "surface map",
    "cylindrical_displacement": "height map",
    "cylindrical_night_lights": "night lights",
}
_SKY_TITLES = {"cubemap_skybox": "Star map", "cubemap_starless": "Star map"}


@dataclass(frozen=True)
class Work:
    """A map, a catalogue or a data set that spacecraft observed. `body_id` and
    `layer`, the `type` of the manifest entry, are set on a map, and
    `instrument_layer` (`layer_identity`) on one that the reader can choose."""

    title: str
    url: str
    kind: str
    observers: tuple[Observer, ...]
    body_id: str | None = None
    layer: str | None = None
    instrument_layer: Mapping[str, str] | None = None


def _observed_works(names: ObjectNames) -> list[Work]:
    """Every work of the manifests and of the provider classes that names its
    spacecraft."""
    entries = [
        (entry, observers)
        for entry in load_entries(SOURCES_TEXTURES_DIR)
        if not entry.get("skip")
        and (observers := check_observers(entry, entry["body_name"]))
    ]
    bodies = names.objects(entry["body"] for entry, _ in entries)
    maps = [
        Work(
            _SKY_TITLES.get(entry["type"])
            or f"{bodies[entry['body']].name} {_MAP_TITLES[entry['type']]}",
            entry["source"],
            MAP,
            observers,
            entry["body"],
            entry["type"],
            layer_identity(entry) or None,
        )
        for entry, observers in entries
    ]
    data = [
        Work(cls.title, cls.page_url, DATA, cls.observers)
        for cls in PROVIDERS_CLASSES
        if cls.observers
    ]
    catalogues = [
        Work(c.title, c.page_url, CATALOGUE, c.observers)
        for manifest in sorted(MANIFESTS_DIR.glob("*.yaml"))
        for c in load_catalogues(manifest.stem)
        if c.observers
    ]
    return maps + data + catalogues


# The year of a comet's designation is that of its discovery. Its first
# observation can be older: a survey finds it in earlier images. A numbered
# comet ("461P/WISE") has no year to hold against the launch, so it is left out.
_COMET = re.compile(r"^[A-Z]/(\d{4}) .*\(([^()]+)\)$")
# Some crafts have "UNKNOWN" for a COSPAR id.
_LAUNCH_YEAR = re.compile(r"^(\d{4})-")
_ALIAS = re.compile(r"^(.+?) \(([^()]+)\)$")


def _craft_names(session: Session) -> dict[str, dict[str, int]]:
    """The launch year of the spacecraft of each name, by id. A craft goes by
    its catalogue name, whole and on either side of its parentheses ("SOHO
    (Solar and Heliospheric Observatory)"), and by its name at launch (WISE,
    now NEOWISE)."""
    out: dict[str, dict[str, int]] = {}
    crafts = (
        session.query(Object)
        .options(joinedload(Object.launchlog))
        .filter(
            Object.object_type == ObjectType.spacecraft, Object.cospar_id.is_not(None)
        )
    )
    for craft in crafts:
        if (launch := _LAUNCH_YEAR.match(craft.cospar_id or "")) is None:
            continue
        known = {craft.name, craft.launchlog.name if craft.launchlog else None}
        for name in filter(None, known):
            alias = _ALIAS.match(name)
            for form in (name, *(alias.groups() if alias else ())):
                out.setdefault(form.casefold(), {})[craft.id] = int(launch[1])
    return out


def _comets(session: Session) -> Counter[str]:
    """The comets that carry the name of a spacecraft, by its id. A comet found
    before the launch carries the name of a person (Swift, Herschel)."""
    crafts = _craft_names(session)
    found: Counter[str] = Counter()
    matched: Counter[tuple[str, str]] = Counter()
    for (comet,) in session.query(Object.name).filter(
        Object.object_type == ObjectType.comet
    ):
        if (match := _COMET.match(comet or "")) is None:
            continue
        year, discoverer = int(match[1]), match[2]
        launched = [
            craft
            for craft, launch in crafts.get(discoverer.casefold(), {}).items()
            if launch <= year
        ]
        if len(launched) > 1:
            raise ValueError(f"{comet}: {discoverer} names the crafts {launched}")
        found.update(launched)
        matched.update((discoverer, craft) for craft in launched)
    for (discoverer, craft), count in matched.most_common():
        logger.info("%d comets named %s: %s", count, discoverer, craft)
    return found


def _exoplanets() -> Counter[str]:
    """The exoplanets of the Planets page that a space telescope discovered, by
    the id of the craft."""
    try:
        with Registry(REGISTRY_ROOT).reader() as registry:
            table = read_planets(registry)
    except NoRegistry as error:
        logger.warning("No exoplanet discoveries: %s", error)
        return Counter()
    found: Counter[str] = Counter()
    if table is None:
        return found
    planets = table.filter(pc.equal(table["class"], PLANET))
    for facility, count in Counter(planets["discovery_facility"].to_pylist()).items():
        if facility in SPACE_FACILITIES:
            found[SPACE_FACILITIES[facility]] += count
            logger.info("%d exoplanets discovered by %s", count, facility)
    return found


class Observers:
    """The spacecraft behind `works`, linked to their pages.

    `discoveries` counts the objects that each craft discovered, by kind.
    Raises KeyError for a craft with no object or a group with no page.
    """

    def __init__(
        self,
        names: ObjectNames,
        works: Iterable[Work],
        discoveries: Mapping[str, Mapping[str, int]],
    ) -> None:
        self._works = list(works)
        self._discoveries = discoveries
        observers = [o for work in self._works for o in work.observers]
        crafts = {o.id for o in observers if o.id is not None}.union(
            *discoveries.values()
        )
        # The names of each craft and constellation, by page id.
        self.names: dict[str, Names] = names.objects(crafts)
        if missing := sorted(crafts - self.names.keys()):
            raise KeyError(f"observers with no object: {missing}")
        self._groups = {o.group for o in observers if o.group is not None}
        for slug in sorted(self._groups):
            langs = {
                lang: name
                for lang in LANGUAGES
                if (name := group_name(GROUP_BY_SLUG[slug], lang, names.entities))
            }
            self.names[slug] = Names(langs[BASE_LOCALE], langs)
        self._by_source: dict[tuple[str | None, str | None, str], Work] = {}
        for work in self._works:
            self._by_source.setdefault((work.body_id, work.layer, work.url), work)

    @classmethod
    def load(cls, session: Session, names: ObjectNames) -> Observers:
        """The spacecraft of every source, with the discoveries of the database
        and of the extrasolar registry."""
        return cls(
            names,
            _observed_works(names),
            {COMET: _comets(session), EXOPLANET: _exoplanets()},
        )

    def _link(self, page_id: str) -> dict:
        return {
            "name": self.names[page_id].name,
            "primary_type": "group" if page_id in self._groups else "object",
            "primary_id": page_id,
        }

    def of_source(
        self, source: str, body_id: str | None = None, layer: str | None = None
    ) -> list[dict]:
        """The spacecraft behind the credit that links `source`: those of the
        manifest entry of the `layer` of a body, else those of the provider with
        that page."""
        work = self._by_source.get((body_id, layer, source)) or self._by_source.get(
            (None, None, source)
        )
        if work is None:
            return []
        return [self._link(_page_id(o)) | o.role() for o in work.observers]

    def spacecraft(self) -> list[dict]:
        """Each spacecraft and constellation with the works made from its
        observations and the counts of its discoveries, by name.

        A page that several sources share is one work, under the first title. A
        map counts for each body and layer that it shows, and carries the
        `layer` of an instrument layer, which its title leaves out.
        """
        works: dict[str, list[dict]] = {page_id: [] for page_id in self.names}
        for work in self._works:
            entry = {"title": work.title, "url": work.url, "kind": work.kind}
            if work.body_id is not None and work.layer not in _SKY_TITLES:
                entry["body_id"] = work.body_id
            if work.instrument_layer is not None:
                entry["layer"] = dict(work.instrument_layer)
            for observer in work.observers:
                listed = works[_page_id(observer)]
                if not any(
                    same["url"] == work.url
                    and (
                        work.kind != MAP
                        or (same["title"], same.get("layer"))
                        == (work.title, entry.get("layer"))
                    )
                    for same in listed
                ):
                    listed.append(entry | observer.role())
        out = []
        for page_id, listed in works.items():
            entry = self._link(page_id) | {"works": listed}
            discoveries = [
                {
                    "kind": kind,
                    "count": found[page_id],
                    "group": {
                        "primary_type": "group",
                        "primary_id": _DISCOVERY_PAGES[kind],
                    },
                }
                for kind, found in self._discoveries.items()
                if found.get(page_id)
            ]
            if discoveries:
                entry["discoveries"] = discoveries
            out.append(entry)
        return sorted(out, key=lambda entry: entry["name"].casefold())


def _page_id(observer: Observer) -> str:
    page_id = observer.id or observer.group
    assert page_id is not None  # check_observers
    return page_id
