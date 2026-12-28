"""The observatories, ground stations and telescopes on Earth, with what each one
found: ``v1/nomenclature/observatories/``.

One file with every place of ``observatories.yaml``, for the pages of the places
and of their feature types. The facts are from the manifest. The discoveries are
from the source of each kind, and a page has to say which kind it counts:

- asteroids: the numbered ones, whose discovery the Minor Planet Center credits
  to a place;
- comets: those with the name of a survey that has one place;
- exoplanets: those whose facility the NASA Exoplanet Archive names;
- moons of asteroids: those whose facility Johnston's archive names.

No source is complete, so a place without a kind may still have found some. A
site has the discoveries of its telescopes too.

A dish of the Deep Space Network has the signals that Russ Garrett's bot posted.
It posts a signal once data arrives, so a pass without data is missing.
"""

import csv
import gzip
import logging
import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from pathlib import Path

import orjson
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from space_map_data.constants.nomenclature.discovery_places import (
    asteroid_credit,
    comet_places,
    exoplanet_place,
    moon_places,
)
from space_map_data.constants.nomenclature.observatories import (
    GroundPlace,
    discovery_place,
    ground_places,
)
from space_map_data.constants.tracking import (
    DSN_NON_SPACECRAFT,
    DSN_OBJECT_IDS,
    dish_feature_id,
)
from space_map_data.export.extrasolar.build import served
from space_map_data.export.extrasolar.reader import ExportReader
from space_map_data.export.groups.planet_family import planet_records
from space_map_data.export.images import collect_feature_images, pick_thumbnail
from space_map_data.export.in_place import refresh_versions
from space_map_data.export.names import Names, ObjectNames, by_language, feature_names
from space_map_data.export.nomenclature.writer import renderable_feature_filter
from space_map_data.extrasolar.exoplanets.catalogues import ARCHIVE, PSCOMPPARS
from space_map_data.models.feature import Feature, FeatureSource
from space_map_data.models.object import Object, ObjectType
from space_map_data.models.object.johnston import JohnstonMoon
from space_map_data.models.object.mpc_discovery import MPCDiscovery
from space_map_data.models.object.sbdb import SBDB
from space_map_data.tracking.dailylog import DailyLog
from space_map_data.tracking.dsnbot.store import BOT_DIR
from space_map_data.utils.paths import EXPORT_DIR, TILES_DIR

logger = logging.getLogger(__name__)

OBSERVATORY_DIR = "observatories"
GLOBAL_FILE = "__global__.json.gz"

# Discoverers that a place lists, those with the most asteroids first.
TOP_DISCOVERERS = 10

_FRAGMENT = re.compile(r"-[A-Z]{1,2}(?=[ /])")


@dataclass
class Observatories:
    """What the files hold: ``places`` by slug, the period of the signals, and the
    names of the places and of the objects they found, by id."""

    places: dict[str, dict]
    signals: dict[str, str] | None
    names: dict[str, Names]
    objects: dict[str, Names]


@dataclass
class _Finds:
    """The discoveries and the signals of each place, by slug."""

    # The site of each telescope that has one.
    parents: dict[str, str]
    found: dict[str, dict] = field(default_factory=lambda: defaultdict(dict))
    objects: dict[str, Names] = field(default_factory=dict)

    def at(self, slugs: Collection[str]) -> set[str]:
        """The places with the sites that hold them."""
        return {*slugs, *(self.parents[s] for s in slugs if s in self.parents)}


def build_observatories(
    session: Session, names: ObjectNames, extrasolar_dir: Path = TILES_DIR
) -> Observatories:
    """Every place that the map labels, with its facts and its discoveries."""
    features = {
        feature.feature_id: feature
        for feature in session.query(Feature)
        .filter(*renderable_feature_filter())
        .filter(Feature.source == FeatureSource.telescopes)
    }
    labelled = [place for place in ground_places() if place.label]
    listed = [place for place in labelled if place.slug in features]
    if missing := len(labelled) - len(listed):
        logger.warning("%d places of the manifest are not in the database", missing)
    place_names = {
        slug: feature_names(feature, names.entities)
        for slug, feature in features.items()
    }
    finds = _Finds({p.slug: p.parent for p in listed if p.parent})
    _add_asteroids(finds, session)
    _add_comets(finds, session)
    _add_exoplanets(finds, names, extrasolar_dir)
    _add_moons(finds, session, names)
    signals = _add_signals(finds, names, DailyLog(BOT_DIR / "events").records())
    return Observatories(
        {
            place.slug: {
                "name": place_names[place.slug].name,
                **_facts(place),
                **finds.found.get(place.slug, {}),
            }
            for place in listed
        },
        signals,
        {place.slug: place_names[place.slug] for place in listed},
        finds.objects,
    )


def _facts(place: GroundPlace) -> dict:
    facts = {
        "type": place.type,
        "parent": place.parent,
        "country": place.country,
        "opened": place.opened,
        "closed": place.closed,
        "kind": place.kind,
        "light": place.light,
        "aperture_m": place.aperture_m,
        "first_light": place.first_light,
        "ended": place.ended,
        "under_construction": place.under_construction,
        "thumbnail": pick_thumbnail(collect_feature_images(place.slug)),
    }
    return {key: value for key, value in facts.items() if value}


def _add_asteroids(finds: _Finds, session: Session) -> None:
    years: dict[str, Counter[int]] = defaultdict(Counter)
    credited: dict[str, Counter[str]] = defaultdict(Counter)
    spellings: dict[str, Counter[str]] = defaultdict(Counter)
    elsewhere = 0
    rows = session.execute(
        select(MPCDiscovery.site, MPCDiscovery.date, MPCDiscovery.discoverers)
    )
    for site, date, discoverers in rows:
        place = discovery_place(site, date) if site else None
        if place is None:
            elsewhere += 1
            continue
        telescope, people = asteroid_credit(place, discoverers)
        keys = [_plain(name) for name in people]
        for key, name in zip(keys, people, strict=True):
            spellings[key][name] += 1
        for slug in finds.at({place, telescope}):
            years[slug][int(date[:4])] += 1
            credited[slug].update(keys)
    for slug, by_year in years.items():
        finds.found[slug]["asteroids"] = {
            "n": by_year.total(),
            "by_year": dict(sorted(by_year.items())),
            "found_by": [
                {"name": _best_spelling(spellings[key]), "n": n}
                for key, n in sorted(
                    credited[slug].items(), key=lambda item: (-item[1], item[0])
                )[:TOP_DISCOVERERS]
            ],
        }
    logger.info(
        "Asteroids found at %d places, %d found at places that are not listed",
        len(years),
        elsewhere,
    )


def _plain(name: str) -> str:
    """How two spellings of a discoverer compare: "K. Sárneczky", "K.Sarneczky"."""
    letters = unicodedata.normalize("NFKD", name.casefold())
    return "".join(c for c in letters if c.isalnum())


def _best_spelling(spellings: Counter[str]) -> str:
    """The one with the most accents, which old rows leave out, then the usual one."""
    return max(
        spellings, key=lambda s: (sum(not c.isascii() for c in s), spellings[s], s)
    )


def _add_comets(finds: _Finds, session: Session) -> None:
    comets: dict[str, set[str]] = defaultdict(set)
    surveys: dict[str, set[str]] = defaultdict(set)
    rows = session.scalars(
        select(SBDB.full_name)
        .join(Object, Object.id == SBDB.object_id)
        .where(Object.object_type == ObjectType.comet)
    )
    for full_name in filter(None, rows):
        for survey, place in comet_places(full_name).items():
            for slug in finds.at({place}):
                comets[slug].add(_FRAGMENT.sub("", full_name, count=1).strip())
                surveys[slug].add(survey)
    for slug, found in comets.items():
        finds.found[slug]["comets"] = {"n": len(found), "names": sorted(surveys[slug])}
    logger.info("Comets named after %d places", len(comets))


def _add_exoplanets(finds: _Finds, names: ObjectNames, extrasolar_dir: Path) -> None:
    root = extrasolar_dir / "v1" / "x"
    if not PSCOMPPARS.exists():
        logger.warning("No exoplanets of observatories: no %s", PSCOMPPARS)
        return
    with PSCOMPPARS.open(newline="") as fh:
        # The key of the archive that the planet records have.
        circumstances = {
            row["objectid"]: (row["disc_facility"], row["disc_telescope"])
            for row in csv.DictReader(fh)
            if row["disc_locale"] != "Space"
        }
    planets: dict[str, list[dict]] = defaultdict(list)
    unlisted: Counter[str] = Counter()
    with served(extrasolar_dir):
        if not (root / "metadata.json").exists():
            logger.warning("No exoplanets of observatories: no export at %s", root)
            return
        reader = ExportReader(root)
        if "planets" not in reader.metadata:
            logger.warning("No exoplanets of observatories: none served")
            return
        records = list(planet_records(reader))
    for object_id, own_names, record, _ in records:
        key = next(
            (
                str(cross["catalogue_id"])
                for cross in record["cross_ids"]
                if cross["catalogue"] == ARCHIVE
            ),
            None,
        )
        if key not in circumstances:
            continue
        place = exoplanet_place(*circumstances[key])
        if place is None:
            unlisted[circumstances[key][0]] += 1
            continue
        finds.objects[object_id] = names.find(object_id) or own_names
        for slug in finds.at({place}):
            planets[slug].append(
                {"id": object_id, "year": record["values"].get("discovery_year")}
            )
    for slug, found in planets.items():
        finds.found[slug]["exoplanets"] = sorted(
            found, key=lambda planet: (planet["year"] or 0, planet["id"])
        )
    logger.info(
        "Exoplanets found at %d places, %d from the ground at no single listed place: %s",
        len(planets),
        unlisted.total(),
        ", ".join(f"{name} {n}" for name, n in unlisted.most_common()),
    )


def _add_moons(finds: _Finds, session: Session, names: ObjectNames) -> None:
    moons: dict[str, list[dict]] = defaultdict(list)
    rows = session.execute(
        select(
            JohnstonMoon.object_id,
            JohnstonMoon.parent_object_id,
            JohnstonMoon.discovery_date,
            JohnstonMoon.discovery_facility,
        ).where(JohnstonMoon.discovery_facility.isnot(None))
    )
    wanted: set[str] = set()
    for object_id, parent_id, date, facility in rows:
        places = moon_places(facility)
        if not places:
            continue
        wanted |= {object_id, parent_id}
        moon = {"id": object_id, "parent": parent_id, "date": date}
        # A telescope and its site are one place.
        several = places - {finds.parents.get(place) for place in places}
        if len(several) > 1 or ";" in facility:
            moon["shared"] = True
        for slug in finds.at(places):
            moons[slug].append(moon)
    for slug, found in moons.items():
        finds.found[slug]["moons"] = sorted(
            found, key=lambda moon: (moon["date"] or "", moon["id"])
        )
    finds.objects.update(names.objects(wanted))
    logger.info("Moons of asteroids found at %d places", len(moons))


def _add_signals(
    finds: _Finds, names: ObjectNames, records: Iterable[dict]
) -> dict[str, str] | None:
    """Add the signals of each dish, and return the days of the first and the last
    signal of all dishes."""
    dishes = {p.slug for p in ground_places() if p.slug.startswith("dss-")}
    months: dict[str, Counter[str]] = defaultdict(Counter)
    days: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    last: dict[str, str] = {}
    unknown: Counter[str] = Counter()
    span: list[str] = []
    for record in records:
        code = record.get("c")
        if code is None or code in DSN_NON_SPACECRAFT:
            continue
        slug = dish_feature_id(record["d"])
        if slug not in dishes:
            unknown[record["d"]] += 1
            continue
        day = record["t"][:10]
        span = [min(span[0], day), max(span[1], day)] if span else [day, day]
        months[slug][day[:7]] += 1
        last[slug] = max(last.get(slug, ""), day)
        craft = DSN_OBJECT_IDS.get(code)
        craft_names = names.find(craft) if craft else None
        if craft is None or craft_names is None:
            unknown[code] += 1
            continue
        finds.objects[craft] = craft_names
        days[slug][craft].add(day)
    for slug, by_month in months.items():
        finds.found[slug]["signals"] = {
            "by_month": dict(sorted(by_month.items())),
            "last": last[slug],
            "spacecraft": [
                {"id": craft, "days": len(found)}
                for craft, found in sorted(
                    days[slug].items(), key=lambda item: (-len(item[1]), item[0])
                )
            ],
        }
    if unknown:
        logger.warning("Signals of unknown dishes or spacecraft: %s", dict(unknown))
    if not span:
        logger.warning("No signals of the Deep Space Network in %s", BOT_DIR)
        return None
    return {"since": span[0], "until": span[1]}


def write_observatories(out_dir: Path, found: Observatories) -> None:
    """Write the files under ``out_dir/nomenclature/observatories``."""
    target = out_dir / "nomenclature" / OBSERVATORY_DIR
    target.mkdir(parents=True, exist_ok=True)
    payload = {
        "places": found.places,
        "objects": {key: names.name for key, names in sorted(found.objects.items())},
        **({"signals": found.signals} if found.signals else {}),
    }
    # The keys of by_year are numbers.
    text = orjson.dumps(payload, option=orjson.OPT_NON_STR_KEYS)
    (target / GLOBAL_FILE).write_bytes(gzip.compress(text, mtime=0))
    places, objects = by_language(found.names), by_language(found.objects)
    for lang in places.keys() | objects.keys():
        text = orjson.dumps(
            {"places": places.get(lang, {}), "objects": objects.get(lang, {})}
        )
        (target / f"{lang}.json.gz").write_bytes(gzip.compress(text, mtime=0))
    logger.info(
        "Wrote %d observatories, ground stations and telescopes and the names of %d"
        " objects",
        len(found.places),
        len(found.objects),
    )


def export_observatories_only(engine: Engine) -> None:
    """Additive run: write the observatory files only."""
    from space_map_data.export.objects.stars import available_extrasolar_objects
    from space_map_data.export.sitemap import available_planet_pages
    from space_map_data.export.wikidata import WikidataEntityCache

    out_dir = EXPORT_DIR / "v1"
    if not out_dir.exists():
        raise SystemExit(f"Export dir {out_dir} missing — run a full export first.")
    stars, planets = available_extrasolar_objects()
    with Session(engine) as session:
        names = ObjectNames(
            WikidataEntityCache(),
            session,
            stars,
            available_planet_pages().served(planets),
        )
        write_observatories(out_dir, build_observatories(session, names))
    refresh_versions(out_dir, "nomenclature")
