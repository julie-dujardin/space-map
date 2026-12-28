"""The observatories, ground stations and telescopes on Earth.

``observatories.yaml`` next to this module lists them, curated by hand. A site
(an observatory or a ground station) holds its ``telescopes``. A telescope with
no site around it is an entry of its own. Dishes, arrays, radars and particle
detectors are telescopes too. A site that never observed or tracked anything,
such as an office, is not listed, and a telescope that is gone keeps its entry.
``places.yaml`` in the manual overlays of the download dir can add more, with
the same fields.

The fields of an entry:

- ``slug``: the feature id. It is in URLs, so it never changes.
- ``name``: the English name, and the name in a language with no Wikidata label.
- ``type``: one of `SITE_TYPES`, only on an entry of the top level.
- ``lat``, ``lon``: degrees north and east.
- ``qid``: the Wikidata item, where there is one.
- ``mpc_code``: the observatory code of the Minor Planet Center, on the
  telescope that has it, else on the site. Codes of one telescope of a pair
  (Keck, Magellan, Pan-STARRS) or of one survey are not listed.
- ``mpc_sites``: the names of the place in the Minor Planet Center's list of
  discoveries, as `MPCDiscovery.site` has them.
- ``mpc_sites_since``: the year of the first discovery made here, where an older
  one with the same name is from another place in the city.
- ``operators``: the Wikidata items of the organizations that run it.
- ``country``: the ISO 3166 code of today's country, on every entry of the top
  level. A territory has the code of its state (Puerto Rico is US), Antarctica AQ.
- ``label``: false for one that the map shows only while it is selected.
- ``label_extent_m``: the size of the label [m], where the default does not fit.
- ``types``: what it is, after what its Wikidata item says: Wikidata items, or
  text that is the same in every language.
- ``works``: what the entry is from, as ``title`` and ``url``. Its page cites them.

Those of an observatory or a ground station only:

- ``opened``: the year in which this place opened, which can be after the first
  light of a telescope. An institution that moved here has none if only its
  founding is known.
- ``closed``: the year in which it closed.

Those of a telescope only:

- ``kind``: one of `TelescopeKind`.
- ``light``: the `Light` it sees, where that is not the one of its kind
  (`KIND_LIGHT`), from what its articles say of its instruments, past ones
  included.
- ``aperture_m``: the diameter of the main mirror, lens or dish [m]. For an
  array, that of one of its largest elements.
- ``first_light``: the first observation, or the start of regular ones.
- ``ended``: the last observation. Both are ISO dates, to the known precision.
- ``under_construction``: true for one that is being built and does not observe.

``sources`` maps a field to where its value is from, if that is not the
Wikidata item: a URL, "the name", an observatory code of the Minor Planet
Center, or for a position "OpenStreetMap" or "set by hand".
"""

import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field, fields
from enum import StrEnum
from functools import cache
from pathlib import Path

import yaml

from space_map_data.constants.nomenclature.feature_types import (
    GROUND_STATION,
    OBSERVATORY,
    TELESCOPE,
)
from space_map_data.utils.paths import SOURCES_MANUAL_DIR

OVERLAY_PATH = SOURCES_MANUAL_DIR / "places.yaml"
_MANIFEST = Path(__file__).with_suffix(".yaml")

# The feature type code of each ``type``.
SITE_TYPES = {
    "observatory": OBSERVATORY,
    "ground-station": GROUND_STATION,
    "telescope": TELESCOPE,
}


class TelescopeKind(StrEnum):
    """What a telescope detects, or for ``solar`` and ``radar`` what it is for."""

    optical = "optical"  # visible and infrared light
    radio = "radio"  # to submillimetre waves
    solar = "solar"
    radar = "radar"
    gamma_ray = "gamma-ray"
    cosmic_ray = "cosmic-ray"
    neutrino = "neutrino"
    gravitational_wave = "gravitational-wave"


class Light(StrEnum):
    """A part of the spectrum that reaches a telescope on the ground."""

    gamma_ray = "gamma-ray"
    visible = "visible"
    infrared = "infrared"
    millimetre = "millimetre"  # 0.3 to 10 mm
    radio = "radio"  # longer waves


# The light of a telescope with no ``light``. The other kinds see none.
KIND_LIGHT = {
    TelescopeKind.optical: (Light.visible,),
    TelescopeKind.solar: (Light.visible,),
    TelescopeKind.radio: (Light.radio,),
    TelescopeKind.radar: (Light.radio,),
    TelescopeKind.gamma_ray: (Light.gamma_ray,),
}

_DATE = re.compile(r"\d{4}(-(0[1-9]|1[0-2])(-(0[1-9]|[12]\d|3[01]))?)?")
_QID = re.compile(r"Q[1-9]\d*")


def is_qid(text: str) -> bool:
    return _QID.fullmatch(text) is not None


_MPC_CODE = re.compile(r"[0-9A-Z]\d\d")
_COUNTRY = re.compile(r"[A-Z]{2}")


def _in_order(first: str | None, last: str | None) -> bool:
    """Whether two partial dates can be in this order: "1973-02" and "1973" can."""
    return first is None or last is None or first[: len(last)] <= last[: len(first)]


@dataclass(frozen=True, kw_only=True)
class GroundPlace:
    """An entry of the manifest or of the overlay."""

    slug: str
    name: str
    lat: float
    lon: float
    type: str = "telescope"
    parent: str | None = None  # slug of the site that holds it
    qid: str | None = None
    country: str | None = None
    opened: int | None = None
    closed: int | None = None
    kind: TelescopeKind | None = None
    light: tuple[Light, ...] = ()
    aperture_m: float | None = None
    first_light: str | None = None
    ended: str | None = None
    under_construction: bool = False
    mpc_code: str | None = None
    mpc_sites: list[str] = field(default_factory=list)
    mpc_sites_since: int | None = None
    operators: list[str] = field(default_factory=list)
    label: bool = True
    label_extent_m: int | None = None
    types: list[str] = field(default_factory=list)
    works: list[dict[str, str]] = field(default_factory=list)
    sources: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        is_telescope = self.type == "telescope"
        facts = (
            self.kind,
            self.light,
            self.aperture_m,
            self.first_light,
            self.ended,
            self.under_construction,
        )
        qids = [*([self.qid] if self.qid else ()), *self.operators]
        dates = [d for d in (self.first_light, self.ended) if d is not None]
        sourced = {f.name for f in fields(self)} | {"position"}
        valid = (
            self.type in SITE_TYPES
            and is_telescope == (self.kind is not None)
            and (is_telescope or not (self.parent or any(facts)))
            and (self.parent is None) == (self.country is not None)
            and (self.country is None or _COUNTRY.fullmatch(self.country))
            and not (is_telescope and (self.opened or self.closed))
            and (self.closed is None or self.closed >= (self.opened or self.closed))
            and (self.aperture_m is None or self.aperture_m > 0)
            and all(isinstance(d, str) and _DATE.fullmatch(d) for d in dates)
            and _in_order(self.first_light, self.ended)
            and not (self.under_construction and dates)
            and all(is_qid(q) for q in qids)
            and (
                self.label_extent_m is None
                or (isinstance(self.label_extent_m, int) and self.label_extent_m > 0)
            )
            and all(work.keys() == {"title", "url"} for work in self.works)
            and all(
                isinstance(text, str) and text
                for text in (*self.types, *(t for w in self.works for t in w.values()))
            )
            and (self.mpc_code is None or _MPC_CODE.fullmatch(self.mpc_code))
            and (self.mpc_sites_since is None or self.mpc_sites)
            and -90 <= self.lat <= 90
            and -180 <= self.lon <= 180
            and self.sources.keys() <= sourced
        )
        if not valid:
            raise ValueError(f"Places of Earth: bad entry {self}")


def _entries() -> Iterator[GroundPlace]:
    rows = yaml.safe_load(_MANIFEST.read_text())
    if OVERLAY_PATH.exists():
        rows += yaml.safe_load(OVERLAY_PATH.read_text()) or []
    for row in rows:
        held = row.pop("telescopes", ())
        for entry in (row, *({**h, "parent": row["slug"]} for h in held)):
            if "kind" in entry:
                entry["kind"] = kind = TelescopeKind(entry["kind"])
                light = entry.get("light") or KIND_LIGHT.get(kind, ())
                entry["light"] = tuple(Light(band) for band in light)
            yield GroundPlace(**entry)


@cache
def ground_places() -> tuple[GroundPlace, ...]:
    """Every entry, each after the site that holds it."""
    places = tuple(_entries())
    ids = Counter(
        i
        for p in places
        for i in (p.slug, p.qid, p.mpc_code, *p.mpc_sites)
        if i is not None
    )
    if shared := [i for i, n in ids.items() if n > 1]:
        raise ValueError(f"Places of Earth: two entries have {shared}")
    types = {p.slug: p.type for p in places}
    if inside := [
        p.slug for p in places if p.parent and types[p.parent] == "telescope"
    ]:
        raise ValueError(f"Places of Earth: inside a telescope: {inside}")
    return places


@cache
def slug_by_qid() -> dict[str, str]:
    return {place.qid: place.slug for place in ground_places() if place.qid}


@cache
def _by_mpc_site() -> dict[str, GroundPlace]:
    return {site: place for place in ground_places() for site in place.mpc_sites}


def discovery_place(mpc_site: str, date: str) -> str | None:
    """The slug of the place that the Minor Planet Center names as the site of a
    discovery on this ISO date, None for a place that is not listed."""
    place = _by_mpc_site().get(mpc_site)
    if place is None or int(date[:4]) < (place.mpc_sites_since or 0):
        return None
    return place.slug


def ground_place_refs() -> set[str]:
    """The items that entries name besides their own."""
    return {
        text
        for place in ground_places()
        for text in (*place.operators, *place.types)
        if is_qid(text)
    }
