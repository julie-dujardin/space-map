"""Download Wikidata entities for objects in the space-map database."""

import json
import logging
import time
from collections.abc import Collection
from pathlib import Path
from typing import ClassVar

import httpx
from tqdm import tqdm

from space_map_data.constants.categories import CATEGORIES
from space_map_data.constants.countries import COUNTRIES
from space_map_data.constants.earth_sats import all_wikidata_qids as earth_sats_qids
from space_map_data.constants.earth_sats.launch_vehicles import (
    LAUNCH_VEHICLE_VARIANTS,
    LAUNCH_VEHICLES,
)
from space_map_data.constants.earth_sats.orbit_class import EarthOrbitClass
from space_map_data.constants.earth_sats.reusable_vehicles import REUSABLE_VEHICLE_QIDS
from space_map_data.constants.galaxies.families import GALAXY_FAMILY_PAGES
from space_map_data.constants.galaxies.literature import galaxy_qids
from space_map_data.constants.minor_planet_moons import minor_planet_moon_qids
from space_map_data.constants.nebulae.families import NEBULA_FAMILY_PAGES
from space_map_data.constants.nomenclature.feature_types import FEATURE_TYPES
from space_map_data.constants.nomenclature.observatories import (
    ground_place_refs,
    ground_places,
)
from space_map_data.constants.nomenclature.quadrangles import quadrangle_qids
from space_map_data.constants.object_names import NAME_ENTITIES
from space_map_data.constants.planets.families import PLANET_FAMILY_PAGES
from space_map_data.constants.providers import ID_TYPES, PROVIDERS
from space_map_data.constants.small_bodies import ORBIT_CLASS_QIDS
from space_map_data.constants.spacecraft import CATALOGUE as SPACECRAFT_CATALOGUE
from space_map_data.constants.spacecraft.rockets import ROCKET_QIDS
from space_map_data.constants.stars.constellations import sky_constellation_pages
from space_map_data.constants.stars.cultures import sky_culture_name_qids
from space_map_data.constants.stars.families import STAR_FAMILY_PAGES
from space_map_data.constants.wikidata_topics import topic_page_qids
from space_map_data.download.downloader import Downloader
from space_map_data.download.providers.catalogues import wikidata_simbad
from space_map_data.download.providers.exoplanets import wikidata as wikidata_exoplanets
from space_map_data.download.providers.stars import wikidata_stars
from space_map_data.download.providers.wikidata.id_resolver import WikidataIdResolver
from space_map_data.export.localization import SEEDED_UNIT_QIDS
from space_map_data.export.nomenclature.wikidata_claims import (
    FEATURE_ENTITY_REF_CLAIMS,
    FEATURE_PID_TO_KEY,
)
from space_map_data.export.objects.wikidata_claims import (
    ENTITY_REF_CLAIMS,
    GLOBAL_CLAIMS,
    PID_TO_KEY,
    STAR_ENTITY_REF_CLAIMS,
)
from space_map_data.extrasolar.galaxies.items import item_qids
from space_map_data.probes.probe_id import (
    load_mission_qids as load_probe_mission_qids,
)
from space_map_data.probes.probe_id import load_qids as load_probe_qids
from space_map_data.utils.db import get_session
from space_map_data.utils.paths import SOURCES_METADATA_DIR

logger = logging.getLogger(__name__)

API_URL = "https://www.wikidata.org/w/api.php"

ENTITY_BATCH_SIZE = 50
AFTER_REQUEST_DELAY_SECONDS = 2  # pls don't ban me


def family_page_qids() -> set[str]:
    """Return the QIDs of the star, planet, galaxy and nebula family pages."""
    return {
        qid
        for pages in (
            STAR_FAMILY_PAGES,
            PLANET_FAMILY_PAGES,
            GALAXY_FAMILY_PAGES,
            NEBULA_FAMILY_PAGES,
        )
        for qids in pages.values()
        for qid in qids
    }


class WikidataDownloader(Downloader):
    name = PROVIDERS.WIKIDATA

    def __init__(self, client: httpx.Client) -> None:
        self.client = client
        self.out_dir = SOURCES_METADATA_DIR / "wikidata"
        self.out_dir.mkdir(parents=True, exist_ok=True)

    _OBJECT_ID_TYPES: ClassVar[list[ID_TYPES]] = [
        ID_TYPES.NAIF,
        ID_TYPES.SPKID,
        ID_TYPES.MPC_DESIGNATION,
        ID_TYPES.NORAD_SATCAT,
        ID_TYPES.COSPAR,
        ID_TYPES.PROVISIONAL_DESIGNATION,
    ]

    def download(self, limit: int | None = None, **kwargs: object) -> None:
        session = get_session()
        ids_dir = self.out_dir / "ids"

        resolver = WikidataIdResolver(self.client, session, ids_dir)

        object_qids = resolver.resolve(self._OBJECT_ID_TYPES)
        # Probe QIDs are hand-curated in spice/probe_ids.json (no external
        # ID property gets us there via SPARQL), so seed them directly.
        object_qids |= load_probe_qids()
        # Minor-planet moons are likewise hand-curated (synthetic SPK-IDs match
        # no external-ID property); seed their entities and warn on drift.
        object_qids |= minor_planet_moon_qids()
        resolver.warn_minor_planet_moon_drift()
        objects_dir = self.out_dir / "objects"
        objects_dir.mkdir(exist_ok=True)
        self._fetch_entities(
            object_qids, objects_dir, limit=limit, fetch_desc="objects"
        )

        nomenclature_qids = resolver.resolve([ID_TYPES.IAU_FEATURE_ID]) | {
            place.qid for place in ground_places() if place.qid
        }
        nomenclature_dir = self.out_dir / "nomenclature"
        nomenclature_dir.mkdir(exist_ok=True)
        self._fetch_entities(
            nomenclature_qids, nomenclature_dir, limit=limit, fetch_desc="nomenclature"
        )

        # The extrasolar ingest and export link the stars, planets, galaxies,
        # central black holes, star clusters and groups of galaxies, not the
        # database, so their items come from their own lists. All keep their
        # entities in stars/, which the Wikipedia and Commons downloads read.
        extrasolar_qids = (
            wikidata_stars.star_qids()
            | wikidata_exoplanets.exoplanet_qids()
            | galaxy_qids()
            | wikidata_simbad.hole_qids()
            | item_qids()
        )
        stars_dir = self.out_dir / "stars"
        stars_dir.mkdir(exist_ok=True)
        self._fetch_entities(
            extrasolar_qids,
            stars_dir,
            limit=limit,
            fetch_desc="stars, planets and galaxies",
        )

        # Fetch feature-type entities (one per type code that has a Wikidata
        # counterpart). Used at export time to emit localized
        # label/description messages for the frontend nomenclature popover.
        feature_type_qids = {
            ft.qid for ft in FEATURE_TYPES.values() if ft.qid is not None
        }
        feature_types_dir = self.out_dir / "feature_types"
        feature_types_dir.mkdir(exist_ok=True)
        self._fetch_entities(
            feature_type_qids,
            feature_types_dir,
            limit=None,
            fetch_desc="feature types",
        )

        # Fetch QIDs declared in earth-sat constant catalogs (operators,
        # constellations, launch sites). They aren't necessarily reachable via
        # entity claims on satellites, so seed them directly.
        referenced_dir = self.out_dir / "referenced"
        referenced_dir.mkdir(exist_ok=True)
        self._fetch_entities(
            earth_sats_qids(),
            referenced_dir,
            limit=None,
            fetch_desc="earth-sat catalogs",
        )
        self._fetch_entities(
            ground_place_refs(),
            referenced_dir,
            limit=None,
            fetch_desc="telescope operators and types",
        )
        # The sky-culture export names the constellation pages from these.
        self._fetch_entities(
            set(sky_constellation_pages().values()),
            referenced_dir,
            limit=None,
            fetch_desc="sky constellations",
        )
        # The culture picker names the sky cultures from these.
        self._fetch_entities(
            sky_culture_name_qids(),
            referenced_dir,
            limit=None,
            fetch_desc="sky-culture names",
        )
        # Orbit-class group QIDs (small-body + earth-sat zones). Group bundles
        # and the Wikipedia downloader resolve group QIDs from referenced/.
        orbit_class_qids = {
            qid
            for qid in (
                *ORBIT_CLASS_QIDS.values(),
                *(c.qid for c in EarthOrbitClass),
            )
            if qid is not None
        }
        self._fetch_entities(
            orbit_class_qids, referenced_dir, limit=None, fetch_desc="orbit classes"
        )
        # Country group QIDs (SATCAT OWNER → country pivot). Most arrive via a
        # satellite's country_of_origin claim, but ~1/3 are never reached that
        # way — seed directly so every country page has a name + is searchable.
        self._fetch_entities(
            {c.wikidata_qid for c in COUNTRIES},
            referenced_dir,
            limit=None,
            fetch_desc="countries",
        )
        # Category browse-node QIDs (Solar System, Planets, … Probes). Mostly
        # reachable via object instance_of claims, but seed directly so a new
        # category isn't silently missing its name/description + Wikipedia.
        self._fetch_entities(
            {c.wikidata_qid for c in CATEGORIES},
            referenced_dir,
            limit=None,
            fetch_desc="categories",
        )
        self._fetch_entities(
            set(ROCKET_QIDS.values()),
            referenced_dir,
            limit=None,
            fetch_desc="rockets",
        )
        # IAU planetary quadrangles (Mercury/Mars/Venus). Not reachable via
        # feature claims — features carry quad_code/quad_name from the IAU
        # XML, not a P706/P276 link to the quadrangle's Wikidata entity.
        self._fetch_entities(
            quadrangle_qids(),
            referenced_dir,
            limit=None,
            fetch_desc="quadrangles",
        )
        # The same feature-type entities again, as group QIDs: the ft- page
        # bundles and the Wikipedia/Commons downloaders resolve group QIDs from
        # referenced/, not from the popover-only feature_types/ tier.
        self._fetch_entities(
            feature_type_qids,
            referenced_dir,
            limit=None,
            fetch_desc="feature types (groups)",
        )
        # Probe-mission group QIDs (primary_qid in the probe registry). Not an
        # object's own QID, so not fetched via the object tier — seed directly
        # so /g/mission-<slug> pages get a name, description, and sitelinks.
        self._fetch_entities(
            load_probe_mission_qids(),
            referenced_dir,
            limit=None,
            fetch_desc="probe missions",
        )
        # The items that name an object whose own entity names something else
        # (a rover filed against its mission). Q48485 happens to arrive as a
        # claim on Q48496 today, which is a coupling, not a guarantee.
        self._fetch_entities(
            set(NAME_ENTITIES.values()),
            referenced_dir,
            limit=None,
            fetch_desc="object names",
        )
        # Launch-vehicle family QIDs. A payload's P375 names the variant, so a
        # family none of them claim is not reached otherwise.
        self._fetch_entities(
            {lv.qid for lv in LAUNCH_VEHICLES if lv.qid},
            referenced_dir,
            limit=None,
            fetch_desc="launch-vehicle families",
        )
        # Launch-vehicle variant QIDs. GCAT-only variants (never a payload's
        # P375) aren't reached otherwise — seed so the breakdown gets a sitelink.
        self._fetch_entities(
            {v.qid for v in LAUNCH_VEHICLE_VARIANTS},
            referenced_dir,
            limit=None,
            fetch_desc="launch-vehicle variants",
        )
        # Reusable-vehicle QIDs (Shuttle orbiters) for the per-vehicle breakdown.
        self._fetch_entities(
            REUSABLE_VEHICLE_QIDS,
            referenced_dir,
            limit=None,
            fetch_desc="reusable vehicles",
        )
        # Travel-catalogue vehicle QIDs, which is where the picker's names come
        # from. Most are already here as some payload's launch-vehicle claim —
        # a coupling that would take Falcon Heavy's name with it if the claim
        # ever moved, so the catalogue seeds its own.
        self._fetch_entities(
            {c.qid for c in SPACECRAFT_CATALOGUE.values() if c.qid},
            referenced_dir,
            limit=None,
            fetch_desc="spacecraft catalogue",
        )
        # Star, planet, galaxy and nebula family pages. Type claims reach only
        # some of them.
        self._fetch_entities(
            family_page_qids(),
            referenced_dir,
            limit=None,
            fetch_desc="star, planet, galaxy and nebula families",
        )
        # Topic pages for the detail panels (atmosphere, interior, rings, and
        # the concepts the stat cards name). No object claim reaches them —
        # they describe a subject, not an entity we hold.
        self._fetch_entities(
            topic_page_qids(),
            referenced_dir,
            limit=None,
            fetch_desc="topic pages",
        )

        # Second pass: fetch referenced entities and units. Each primary tier
        # specifies its own follow set — nomenclature features add P276/P706
        # on top of the shared object refs without bloating the object scan.
        units_dir = self.out_dir / "units"
        units_dir.mkdir(exist_ok=True)
        shared_follow = tuple(c.pid for c in ENTITY_REF_CLAIMS)
        # Dedup since FEATURE_ENTITY_REF_CLAIMS overlaps with the shared set
        # (P31, P138) — extracting twice would just hit the same statements.
        feature_follow = tuple(
            dict.fromkeys(
                shared_follow + tuple(c.pid for c in FEATURE_ENTITY_REF_CLAIMS)
            )
        )
        primary_scans = [
            (objects_dir, shared_follow),
            (nomenclature_dir, feature_follow),
            (stars_dir, tuple(c.pid for c in STAR_ENTITY_REF_CLAIMS)),
        ]
        all_dirs = [objects_dir, nomenclature_dir, referenced_dir, units_dir]
        referenced_qids, unit_qids = self._collect_secondary_qids(
            primary_scans, all_dirs
        )
        if referenced_qids:
            logger.info(
                "Fetching %d referenced entities (discoverers, named-after)",
                len(referenced_qids),
            )
            self._fetch_entities(
                referenced_qids,
                referenced_dir,
                limit=None,
                fetch_desc="referenced",
            )
        unit_qids |= SEEDED_UNIT_QIDS
        if unit_qids:
            logger.info("Fetching %d unit entities", len(unit_qids))
            self._fetch_entities(unit_qids, units_dir, limit=None, fetch_desc="units")

        # Fetch property entities (P-IDs) for label localization
        properties_dir = self.out_dir / "properties"
        properties_dir.mkdir(exist_ok=True)
        all_pids = PID_TO_KEY.keys() | FEATURE_PID_TO_KEY.keys()
        property_pids = all_pids - {f.stem for f in properties_dir.glob("P*.json")}
        if property_pids:
            logger.info("Fetching %d property entities", len(property_pids))
            self._fetch_entities(
                property_pids, properties_dir, limit=None, fetch_desc="properties"
            )

        all_count = len(object_qids) + len(nomenclature_qids) + len(extrasolar_qids)
        self._save_metadata(
            API_URL,
            all_count,
            complete=False,
        )

    # -- Referenced entities --

    @staticmethod
    def _on_disk(dirs: list[Path]) -> set[str]:
        """Return QIDs already saved in any of the given directories."""
        return {f.stem for d in dirs for f in d.glob("Q*.json")}

    def _collect_secondary_qids(
        self,
        primary_scans: list[tuple[Path, tuple[str, ...]]],
        all_dirs: list[Path],
    ) -> tuple[set[str], set[str]]:
        """Scan downloaded entities and return (referenced_qids, unit_qids).

        Each primary scan is ``(dir, follow_pids)`` so different entity classes
        can follow different reference properties (e.g. nomenclature adds
        ``P276``/``P706``).
        """
        referenced: set[str] = set()
        units: set[str] = set()
        time_pids = tuple(c.pid for c in GLOBAL_CLAIMS if c.kind == "time")
        for primary_dir, follow_pids in primary_scans:
            for entity_file in primary_dir.glob("Q*.json"):
                try:
                    entity = json.loads(entity_file.read_text())
                except (json.JSONDecodeError, OSError) as exc:
                    logger.warning("Failed to read %s: %s", entity_file, exc)
                    continue
                claims = entity.get("claims", {})
                for prop in follow_pids:
                    for stmt in claims.get(prop, []):
                        dv = (
                            stmt.get("mainsnak", {})
                            .get("datavalue", {})
                            .get("value", {})
                        )
                        if isinstance(dv, dict) and "id" in dv:
                            referenced.add(dv["id"])
                # P4241 (refine date) qualifier targets an event entity whose own
                # time claim provides a more precise timestamp. It can appear on
                # any time property (e.g. P619 launch_date, P575 discovery_date).
                for prop in time_pids:
                    for stmt in claims.get(prop, []):
                        for snak in stmt.get("qualifiers", {}).get("P4241", []):
                            dv = snak.get("datavalue", {}).get("value", {})
                            if isinstance(dv, dict) and "id" in dv:
                                referenced.add(dv["id"])
                for prop_stmts in claims.values():
                    for stmt in prop_stmts:
                        dv = (
                            stmt.get("mainsnak", {})
                            .get("datavalue", {})
                            .get("value", {})
                        )
                        if isinstance(dv, dict) and "unit" in dv:
                            unit = dv["unit"]
                            if (
                                isinstance(unit, str)
                                and "wikidata.org/entity/Q" in unit
                            ):
                                units.add(unit.rsplit("/", 1)[-1])
        primary_dirs = [d for d, _ in primary_scans]
        on_disk = self._on_disk(all_dirs)
        # Unit QIDs should not be skipped just because they exist in referenced/.
        # A QID in referenced/ is not usable as a unit (localization only scans
        # units/), so we exclude only primary dirs + units/ when deduplicating.
        units_on_disk = self._on_disk(primary_dirs) | self._on_disk(
            [d for d in all_dirs if d.name == "units"]
        )
        return referenced - on_disk, units - units_on_disk

    # -- Entity fetching --

    def _fetch_entities(
        self,
        qids: Collection[str],
        entities_dir: Path,
        *,
        limit: int | None,
        fetch_desc: str = "wbgetentities",
    ) -> None:
        """Fetch full entity data via wbgetentities, saving one JSON per entity."""
        to_fetch = [qid for qid in qids if not (entities_dir / f"{qid}.json").exists()]
        if limit is not None:
            to_fetch = to_fetch[:limit]

        if not to_fetch:
            logger.info("All %s already downloaded", fetch_desc)
            return

        logger.info(
            "Fetching %s %s (%s already on disk)",
            f"{len(to_fetch):,}",
            fetch_desc,
            f"{len(qids) - len(to_fetch):,}",
        )

        batches = [
            to_fetch[i : i + ENTITY_BATCH_SIZE]
            for i in range(0, len(to_fetch), ENTITY_BATCH_SIZE)
        ]
        for batch in tqdm(batches, desc=fetch_desc, unit="batch"):
            response = self.client.get(
                API_URL,
                params={
                    "action": "wbgetentities",
                    "ids": "|".join(batch),
                    "format": "json",
                },
                timeout=60.0,
            )
            response.raise_for_status()
            data = response.json()

            entities = data.get("entities", {})
            for qid, entity in entities.items():
                if "missing" in entity:
                    logger.warning("Entity %s not found", qid)
                    continue
                out_file = entities_dir / f"{qid}.json"
                out_file.write_text(json.dumps(entity, ensure_ascii=False, indent=2))

            time.sleep(AFTER_REQUEST_DELAY_SECONDS)
