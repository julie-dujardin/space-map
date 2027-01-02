"""Group membership inverted index: per-zone {slug: [object_id, ...]}.

Static across snapshots — keyed by stable object id, not row position — so
one file per zone suffices. Frontend fetches it only when a /g/<slug> page
is active, then intersects with whatever positions are currently loaded.
A single SATCAT scan emits the constellation, operator and launch-site
groupings together to keep the export cheap.
"""

import gzip
import heapq
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

import orjson
from sqlalchemy.orm import Session

from space_map_data.constants.countries import COUNTRY_BY_CODE
from space_map_data.constants.earth_sats.constellations import CONSTELLATION_SLUG_PREFIX
from space_map_data.constants.earth_sats.launch_sites import LAUNCH_SITE_BY_CODE
from space_map_data.constants.earth_sats.launch_vehicles import (
    LAUNCH_VEHICLE_BY_CONSTELLATION,
    LAUNCH_VEHICLE_SLUG_PREFIX,
    match_launch_vehicle_slug,
)
from space_map_data.constants.earth_sats.manufacturers import MANUFACTURER_BY_QID
from space_map_data.constants.earth_sats.operators import OPERATOR_BY_QID
from space_map_data.constants.earth_sats.organizations import (
    OPERATOR_ONLY_MEMBERSHIP_SLUGS,
    ORGANIZATION_SLUG_PREFIX,
)
from space_map_data.constants.earth_sats.satcat import OpsStatus
from space_map_data.export.groups.registry import (
    BUS_SLUG_PREFIX,
    COUNTRY_SLUG_PREFIX,
    LAUNCH_SITE_SLUG_PREFIX,
    GroupType,
)
from space_map_data.export.names import ObjectNames
from space_map_data.export.notable import NotableObject
from space_map_data.models.object import Launchlog, Object, ObjectType
from space_map_data.models.object.satcat import Satcat

logger = logging.getLogger(__name__)

_EARTH_OBJECT_ID = "naif-399"
_SAT_TYPE_VALUES = [ObjectType.spacecraft.value, ObjectType.debris.value]
_ACTIVE_OPS_STATUSES = {
    OpsStatus.OPERATIONAL.value,
    OpsStatus.PARTIAL.value,
    OpsStatus.EXTENDED_MISSION.value,
}

# Members baked per group for the strip + members-tab fallback; the rest
# paginate from Meili.
NOTABLE_MEMBER_COUNT = 20


class NotableCandidate(NamedTuple):
    """A member that a group's notable list can pick."""

    object_id: str
    wikidata_qid: str | None
    sitelinks_count: int
    image_available: bool


@dataclass
class GroupSatcatStats:
    """Per-group SATCAT roll-up consumed by the group bundle.

    ``decayed`` and ``active`` are mutually exclusive: ``decay_date`` wins
    even if ``ops_status`` still says operational (data lag).
    """

    launch_histogram: dict[int, int] = field(default_factory=dict)
    active: int = 0
    decayed: int = 0
    launch_sites: dict[str, int] = field(default_factory=dict)
    constellations: dict[str, int] = field(default_factory=dict)
    orbit_classes: dict[str, int] = field(default_factory=dict)
    first_launch_date: str | None = None


@dataclass
class GroupTierBuild:
    """Per-type membership + stats produced from a single SATCAT scan."""

    membership: dict[GroupType, dict[str, list[str]]] = field(default_factory=dict)
    stats: dict[GroupType, dict[str, GroupSatcatStats]] = field(default_factory=dict)
    notable_members: dict[str, list[NotableObject]] = field(default_factory=dict)
    # {const- group slug: {bus or rocket group slug: # of this constellation's sats}}
    constellation_bus_counts: dict[str, dict[str, int]] = field(default_factory=dict)
    constellation_rocket_counts: dict[str, dict[str, int]] = field(default_factory=dict)

    def add(self, group_type: GroupType, slug: str, obj_id: str) -> GroupSatcatStats:
        self.membership.setdefault(group_type, {}).setdefault(slug, []).append(obj_id)
        return self.stats.setdefault(group_type, {}).setdefault(
            slug, GroupSatcatStats()
        )


def build_earth_groups_data(session: Session, names: ObjectNames) -> GroupTierBuild:
    """Build membership, stats and notable members for every earth-sat group type in one scan.

    Mirrors the ``_run_earth_zones`` filter so the row set matches the
    positions shipped in the earth zone. Skips malformed launch dates with
    a warning rather than crashing.
    """
    rows = (
        session.query(
            Object.id,
            Object.wikidata_qid,
            Object.sitelinks_count,
            Object.image_available,
            Satcat.constellation_slug,
            Satcat.operator_qids,
            Satcat.manufacturer_qids,
            Satcat.bus_slug,
            Satcat.launch_site_code,
            Satcat.country_codes,
            Satcat.launch_date,
            Satcat.ops_status,
            Satcat.decay_date,
            Object.object_type,
            Launchlog.lv_type,
        )
        .join(Object.satcat)
        .outerjoin(Object.launchlog)
        .filter(
            Object.spkid.is_(None),
            Object.object_type.in_(_SAT_TYPE_VALUES),
            Object.parent_id == _EARTH_OBJECT_ID,
        )
        .all()
    )

    build = GroupTierBuild()
    notable_pool: dict[str, list[NotableCandidate]] = {}
    unknown_operator_qids: set[str] = set()
    unknown_manufacturer_qids: set[str] = set()
    unknown_country_codes: set[str] = set()
    # Sats dropped from an org's fleet because it's a disjoint dual shown as a
    # pure operator (CNES); {org slug: # of manufactured-only sats dropped}.
    operator_only_dropped: dict[str, int] = {}
    for (
        obj_id,
        wikidata_qid,
        sitelinks_count,
        image_available,
        c_slug,
        op_qids,
        mfr_qids,
        bus_slug,
        site_code,
        country_codes,
        launch_date,
        ops_status,
        decay_date,
        object_type,
        lv_type,
    ) in rows:
        slugs: list[tuple[GroupType, str]] = []
        # ROCKET constellations surface as lv- launch-vehicle pages; everything
        # else stays a const- constellation. `const_only_slug` is the bare slug
        # only when it's a true constellation (drives bus/site/org chips).
        const_group_slug = None
        const_only_slug = None
        if c_slug:
            lv = LAUNCH_VEHICLE_BY_CONSTELLATION.get(c_slug)
            if lv is not None:
                slugs.append(
                    (GroupType.LAUNCH_VEHICLE, f"{LAUNCH_VEHICLE_SLUG_PREFIX}{lv.slug}")
                )
            else:
                const_group_slug = f"{CONSTELLATION_SLUG_PREFIX}{c_slug}"
                const_only_slug = c_slug
                slugs.append((GroupType.CONSTELLATION, const_group_slug))
        if bus_slug:
            bus_group_slug = f"{BUS_SLUG_PREFIX}{bus_slug}"
            slugs.append((GroupType.BUS, bus_group_slug))
            if const_group_slug:
                per_bus = build.constellation_bus_counts.setdefault(
                    const_group_slug, {}
                )
                per_bus[bus_group_slug] = per_bus.get(bus_group_slug, 0) + 1
        # A stage shares the launchlog row of a payload; only the payload counts.
        if (
            const_group_slug
            and object_type == ObjectType.spacecraft
            and (rocket := match_launch_vehicle_slug(lv_type))
        ):
            per_rocket = build.constellation_rocket_counts.setdefault(
                const_group_slug, {}
            )
            rocket_group_slug = f"{LAUNCH_VEHICLE_SLUG_PREFIX}{rocket}"
            per_rocket[rocket_group_slug] = per_rocket.get(rocket_group_slug, 0) + 1
        # Operator + manufacturer roles collapse onto one org slug; dedup so a
        # sat both built and flown by the same org counts once for its fleet.
        org_slugs: set[str] = set()
        for qid in op_qids or ():
            op = OPERATOR_BY_QID.get(qid)
            if op is None:
                unknown_operator_qids.add(qid)
                continue
            org_slugs.add(f"{ORGANIZATION_SLUG_PREFIX}{op.slug}")
        for qid in mfr_qids or ():
            mfr = MANUFACTURER_BY_QID.get(qid)
            if mfr is None:
                unknown_manufacturer_qids.add(qid)
                continue
            org_slug = f"{ORGANIZATION_SLUG_PREFIX}{mfr.slug}"
            if mfr.slug in OPERATOR_ONLY_MEMBERSHIP_SLUGS and org_slug not in org_slugs:
                operator_only_dropped[org_slug] = (
                    operator_only_dropped.get(org_slug, 0) + 1
                )
                continue
            org_slugs.add(org_slug)
        slugs.extend((GroupType.ORGANIZATION, s) for s in org_slugs)
        if site_code:
            site = LAUNCH_SITE_BY_CODE.get(site_code)
            if site is not None:
                slugs.append(
                    (GroupType.LAUNCH_SITE, f"{LAUNCH_SITE_SLUG_PREFIX}{site.slug}")
                )
        for code in country_codes or ():
            country = COUNTRY_BY_CODE.get(code)
            if country is None:
                unknown_country_codes.add(code)
                continue
            slugs.append((GroupType.COUNTRY, f"{COUNTRY_SLUG_PREFIX}{country.slug}"))

        candidate = NotableCandidate(
            obj_id, wikidata_qid, sitelinks_count or 0, bool(image_available)
        )
        for group_type, group_slug in slugs:
            notable_pool.setdefault(group_slug, []).append(candidate)
            stats = build.add(group_type, group_slug, obj_id)
            _accumulate(
                stats, launch_date, ops_status, decay_date, site_code, const_only_slug
            )

    build.notable_members = rank_notable(notable_pool, names)
    for group_type, mem in build.membership.items():
        for ids in mem.values():
            ids.sort()
        logger.info(
            "Built %s membership: %d groups, %d tags",
            group_type.value,
            len(mem),
            sum(len(ids) for ids in mem.values()),
        )
    if unknown_operator_qids:
        logger.warning(
            "Dropped %d unknown operator QID(s) during group build: %s",
            len(unknown_operator_qids),
            sorted(unknown_operator_qids),
        )
    if unknown_manufacturer_qids:
        logger.warning(
            "Dropped %d unknown manufacturer QID(s) during group build: %s",
            len(unknown_manufacturer_qids),
            sorted(unknown_manufacturer_qids),
        )
    if unknown_country_codes:
        logger.warning(
            "Dropped %d unknown country code(s) during group build: %s",
            len(unknown_country_codes),
            sorted(unknown_country_codes),
        )
    for org_slug, n in sorted(operator_only_dropped.items()):
        logger.info(
            "Org %s shown as operator-only: dropped %d manufactured-only sat(s) "
            "(disjoint dual; they remain under their operators)",
            org_slug,
            n,
        )
    return build


def rank_notable(
    pool: dict[str, list[NotableCandidate]], names: ObjectNames
) -> dict[str, list[NotableObject]]:
    """Top members per group: most-photogenic, then most-notable. The id
    tiebreak keeps the pick deterministic across runs."""

    def rank(c: NotableCandidate) -> tuple[bool, int, str]:
        return (not c.image_available, -c.sitelinks_count, c.object_id)

    return {
        slug: [
            NotableObject(
                object_id=c.object_id,
                wikidata_qid=c.wikidata_qid,
                names=names.object(c.object_id),
                diameter_km=None,
                date=None,
                sitelinks_count=c.sitelinks_count,
            )
            for c in heapq.nsmallest(NOTABLE_MEMBER_COUNT, candidates, key=rank)
        ]
        for slug, candidates in pool.items()
    }


def _accumulate(
    stats: GroupSatcatStats,
    launch_date: str | None,
    ops_status: str | None,
    decay_date: str | None,
    site_code: str | None,
    constellation_slug: str | None,
) -> None:
    if launch_date:
        try:
            year = int(launch_date[:4])
        except ValueError:
            logger.warning("Malformed launch_date %r", launch_date)
        else:
            stats.launch_histogram[year] = stats.launch_histogram.get(year, 0) + 1
            if stats.first_launch_date is None or launch_date < stats.first_launch_date:
                stats.first_launch_date = launch_date
    if decay_date:
        stats.decayed += 1
    elif ops_status in _ACTIVE_OPS_STATUSES:
        stats.active += 1
    if site_code:
        stats.launch_sites[site_code] = stats.launch_sites.get(site_code, 0) + 1
    if constellation_slug:
        stats.constellations[constellation_slug] = (
            stats.constellations.get(constellation_slug, 0) + 1
        )


def write_earth_membership(
    out_dir: Path, membership_by_type: dict[GroupType, dict[str, list[str]]]
) -> None:
    """Write one gzipped inverted index merging all earth-sat group types.

    Group slugs are globally unique across types (every type carries a prefix:
    ``const-``, ``org-``, ``site-``, ``bus-``, ``country-``) so a single flat
    file resolves any /g/<slug> page.
    """
    merged: dict[str, list[str]] = {
        slug: ids for mem in membership_by_type.values() for slug, ids in mem.items()
    }

    path = out_dir / "membership" / "earth.json.gz"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(gzip.compress(orjson.dumps(merged)))
    total = sum(len(ids) for ids in merged.values())
    logger.info(
        "Wrote earth membership: %d groups, %d sat-tags, %d bytes gzipped",
        len(merged),
        total,
        path.stat().st_size,
    )
