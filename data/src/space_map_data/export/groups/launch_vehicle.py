"""Launchlog-derived stats for launch-vehicle (``lv-``) group pages.

The GCAT launchlog has one row per *payload*; a single launch carries many
(a Falcon 9 Starlink flight is ~60 rows sharing one ``launch_tag``). Launch
counts and the per-year histogram therefore dedupe by ``launch_tag`` — the
launch-level fields (vehicle, date, outcome) are identical across a launch's
payloads — while ``payload_count`` keeps the raw row tally.

Outcome comes from GCAT ``Launch_Code``: char 1 is the regime (O orbital, D
deep-space, S suborbital), char 2 the result (S success, F failure).
"""

import logging
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from space_map_data.constants.countries import COUNTRY_BY_CODE, COUNTRY_SLUG_PREFIX
from space_map_data.constants.earth_sats.gcat_states import countries_for_state
from space_map_data.constants.earth_sats.launch_sites import (
    LAUNCH_SITE_SLUG_PREFIX,
    LAUNCH_SITES,
)
from space_map_data.constants.earth_sats.launch_vehicles import (
    LAUNCH_VEHICLE_SLUG_PREFIX,
    match_launch_vehicle_slug,
)
from space_map_data.constants.earth_sats.reusable_vehicles import (
    REUSABLE_VEHICLE_EXTRACTORS,
)
from space_map_data.export.groups.launch_site import LaunchSiteStats
from space_map_data.export.groups.membership import NotableCandidate, rank_notable
from space_map_data.export.names import ObjectNames
from space_map_data.export.notable import NotableObject
from space_map_data.models.object import Launchlog, LaunchVehicle, Object, ObjectType

logger = logging.getLogger(__name__)

# Paginated in the frontend at 8 rows a page, so these are sized to a few pages
# of tail rather than to what fits on screen at once.
_TOP_VARIANTS = 48
_TOP_REUSABLE = 40
_TOP_CAPACITIES = 24
# Spec fields copied from the LaunchVehicle row onto each variant entry.
_VARIANT_SPECS = (
    "launch_mass_t",
    "leo_capacity_kg",
    "gto_capacity_kg",
    "thrust_kn",
    "length_m",
    "diameter_m",
)


@dataclass
class LaunchVehicleStats:
    """Per-vehicle launchlog roll-up consumed by the lv- group bundle."""

    launch_histogram: dict[int, int] = field(default_factory=dict)
    failure_histogram: dict[int, int] = field(default_factory=dict)
    launch_count: int = 0
    payload_count: int = 0
    success_count: int = 0
    failure_count: int = 0
    first_launch_date: str | None = None
    last_launch_date: str | None = None
    # lv_type → distinct-launch count, for the per-variant breakdown.
    variant_launches: dict[str, int] = field(default_factory=dict)
    # Resolved top-variant entries (name, launches, lv.tsv specs); built last.
    variants: list[dict] = field(default_factory=list)
    # vehicle id → {n, first, last, qid}, for the reusable-vehicle breakdown.
    reusable: dict[str, dict] = field(default_factory=dict)
    # Top reusable vehicles (built last) + their sitelink QIDs.
    reusable_vehicles: list[dict] = field(default_factory=list)
    reusable_vehicle_qids: dict[str, str] = field(default_factory=dict)

    def add_launch(self, date_iso: str | None, code: str | None) -> None:
        self.launch_count += 1
        outcome = code[1] if code and len(code) >= 2 else None
        self.success_count += outcome == "S"
        self.failure_count += outcome == "F"
        if not date_iso:
            return
        year = int(date_iso[:4])
        self.launch_histogram[year] = self.launch_histogram.get(year, 0) + 1
        if outcome == "F":
            self.failure_histogram[year] = self.failure_histogram.get(year, 0) + 1
        if self.first_launch_date is None or date_iso < self.first_launch_date:
            self.first_launch_date = date_iso
        if self.last_launch_date is None or date_iso > self.last_launch_date:
            self.last_launch_date = date_iso


def build_launch_vehicle_stats(session: Session) -> dict[str, LaunchVehicleStats]:
    """Aggregate launchlog into ``{lv- group slug: LaunchVehicleStats}``.

    Unmatched ``lv_type`` rows (experimental / suborbital one-offs that map to
    no vehicle) are tallied and logged rather than silently dropped.
    """
    specs = {lv.lv_name: lv for lv in session.execute(select(LaunchVehicle)).scalars()}
    by_slug: dict[str, LaunchVehicleStats] = defaultdict(LaunchVehicleStats)
    # launch_tags already counted at launch level; later payloads of the same
    # launch only bump payload_count.
    seen_launch: set[str] = set()
    unmatched_payloads = 0
    unmatched_types: set[str] = set()

    rows = session.execute(
        select(
            Launchlog.lv_type,
            Launchlog.launch_tag,
            Launchlog.launch_date_iso,
            Launchlog.launch_code,
            Launchlog.flight_id,
            Launchlog.name,
        )
    ).all()
    for lv_type, tag, date_iso, code, flight_id, pl_name in rows:
        slug = match_launch_vehicle_slug(lv_type)
        if slug is None:
            unmatched_payloads += 1
            if lv_type:
                unmatched_types.add(lv_type)
            continue
        group_slug = f"{LAUNCH_VEHICLE_SLUG_PREFIX}{slug}"
        stats = by_slug[group_slug]
        stats.payload_count += 1
        if tag is None or tag in seen_launch:
            continue  # already counted this launch's launch-level fields
        seen_launch.add(tag)
        stats.add_launch(date_iso, code)
        if lv_type:
            stats.variant_launches[lv_type] = stats.variant_launches.get(lv_type, 0) + 1
        extractor = REUSABLE_VEHICLE_EXTRACTORS.get(slug)
        if extractor:
            for rv in extractor(flight_id, pl_name):
                acc = stats.reusable.setdefault(
                    rv.id, {"n": 0, "first": None, "last": None, "qid": rv.qid}
                )
                acc["n"] += 1
                if date_iso:
                    if acc["first"] is None or date_iso < acc["first"]:
                        acc["first"] = date_iso
                    if acc["last"] is None or date_iso > acc["last"]:
                        acc["last"] = date_iso

    for stats in by_slug.values():
        stats.variants = _variant_entries(stats.variant_launches, specs)
        stats.reusable_vehicles = _reusable_entries(stats.reusable)
        stats.reusable_vehicle_qids = {
            e["name"]: stats.reusable[e["name"]]["qid"]
            for e in stats.reusable_vehicles
            if stats.reusable[e["name"]]["qid"]
        }

    if unmatched_payloads:
        logger.info(
            "Launch-vehicle stats: %d payload rows across %d lv_type(s) matched no "
            "vehicle (experimental/suborbital one-offs): %s",
            unmatched_payloads,
            len(unmatched_types),
            ", ".join(sorted(unmatched_types)),
        )
    logger.info(
        "Built launch-vehicle stats for %d vehicles (%d launches)",
        len(by_slug),
        sum(s.launch_count for s in by_slug.values()),
    )
    return dict(by_slug)


@dataclass
class RocketsPage:
    """The Rockets category: every launch, also of a vehicle with no family."""

    total: LaunchVehicleStats
    # lv- group slug → launches, the most first.
    families: dict[str, int]
    # The families that flew in the last two calendar years of the launch log.
    active_count: int
    # Group slug → launches, the most first.
    countries: dict[str, int]
    sites: dict[str, int]
    # (lv_type, kg to LEO) of the strongest flown version of each family, the
    # strongest first.
    capacities: list[tuple[str, float]]


def build_rockets_page(
    session: Session,
    families: dict[str, LaunchVehicleStats],
    site_stats: dict[str, LaunchSiteStats],
) -> RocketsPage:
    total = LaunchVehicleStats()
    countries: Counter[str] = Counter()
    unplaced: Counter[str | None] = Counter()
    launches = session.execute(
        select(
            Launchlog.launch_date_iso, Launchlog.launch_code, Launchlog.lv_state
        ).group_by(Launchlog.launch_tag)
    ).all()
    for date_iso, code, state in launches:
        total.add_launch(date_iso, code)
        found = countries_for_state(state)
        countries.update(
            f"{COUNTRY_SLUG_PREFIX}{COUNTRY_BY_CODE[c].slug}" for c in found
        )
        if not found:
            unplaced[state] += 1
    if unplaced:
        logger.warning("Launches whose state has no country: %s", dict(unplaced))

    capacity = {
        lv.lv_name: lv.leo_capacity_kg
        for lv in session.scalars(select(LaunchVehicle))
        if lv.leo_capacity_kg
    }
    # Of equal versions, the one without an added stage has the shortest name.
    strongest = [
        min(flown, key=lambda name: (-capacity[name], len(name), name))
        for stats in families.values()
        if (flown := [v for v in stats.variant_launches if v in capacity])
    ]
    recent = max(total.launch_histogram, default=0) - 1
    return RocketsPage(
        total=total,
        families=_ranked({slug: s.launch_count for slug, s in families.items()}),
        active_count=sum(
            max(s.launch_histogram, default=0) >= recent for s in families.values()
        ),
        countries=_ranked(countries),
        sites=_ranked(
            {
                slug: site_stats[slug].launch_count
                for spec in LAUNCH_SITES
                # Two sites can be one place, whose launches count once.
                if spec.on_map
                and (slug := f"{LAUNCH_SITE_SLUG_PREFIX}{spec.slug}") in site_stats
            }
        ),
        capacities=sorted(
            ((name, capacity[name]) for name in strongest),
            key=lambda row: (-row[1], row[0]),
        )[:_TOP_CAPACITIES],
    )


def _ranked(counts: dict[str, int]) -> dict[str, int]:
    rows = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return {slug: n for slug, n in rows if n}


@dataclass
class PayloadPages:
    """The payloads that have a page, probes included, by lv- group slug."""

    notable: dict[str, list[NotableObject]]
    counts: dict[str, int]


def build_payload_pages(session: Session, names: ObjectNames) -> PayloadPages:
    rows = session.execute(
        select(
            Launchlog.lv_type,
            Object.id,
            Object.wikidata_qid,
            Object.sitelinks_count,
            Object.image_available,
        )
        .join(Object.launchlog)
        .where(Object.object_type == ObjectType.spacecraft)
    ).all()
    pool: dict[str, list[NotableCandidate]] = defaultdict(list)
    for lv_type, object_id, qid, sitelinks, image in rows:
        if (slug := match_launch_vehicle_slug(lv_type)) is not None:
            pool[f"{LAUNCH_VEHICLE_SLUG_PREFIX}{slug}"].append(
                NotableCandidate(object_id, qid, sitelinks or 0, bool(image))
            )
    return PayloadPages(
        rank_notable(pool, names), {slug: len(craft) for slug, craft in pool.items()}
    )


def _reusable_entries(reusable: dict[str, dict]) -> list[dict]:
    """Top reusable vehicles by flight count, with first/last flight dates."""
    top = sorted(reusable.items(), key=lambda kv: kv[1]["n"], reverse=True)
    if len(top) > _TOP_REUSABLE:
        logger.debug(
            "Reusable vehicles: charting the top %d of %d", _TOP_REUSABLE, len(top)
        )
    out: list[dict] = []
    for name, acc in top[:_TOP_REUSABLE]:
        entry: dict = {"name": name, "n": acc["n"]}
        if acc["first"]:
            entry["first_flight"] = acc["first"]
        if acc["last"]:
            entry["last_flight"] = acc["last"]
        out.append(entry)
    return out


def _variant_entries(
    variant_launches: dict[str, int], specs_by_name: dict[str, LaunchVehicle]
) -> list[dict]:
    """Top variants by launch count, each with its launchlog tally + lv.tsv specs."""
    top = sorted(variant_launches.items(), key=lambda kv: kv[1], reverse=True)
    if len(top) > _TOP_VARIANTS:
        logger.debug("Variants: charting the top %d of %d", _TOP_VARIANTS, len(top))
    out: list[dict] = []
    for name, n in top[:_TOP_VARIANTS]:
        entry: dict = {"name": name, "n": n}
        spec = specs_by_name.get(name)
        if spec is not None:
            for f in _VARIANT_SPECS:
                val = getattr(spec, f)
                if val is not None:
                    entry[f] = val
        out.append(entry)
    return out
