"""Per-orbit-class and per-flag stats for small-body groups.

No membership inverted index ships for small bodies — orbit class is the
selector and the export already partitions positions by class under
``small_bodies/<class>/``. NEO/PHA flags ride on the per-point ``flags`` byte
of the elements tiles and are filtered render-time on the frontend. Only
aggregate stats are needed in the group bundle.

The filter mirrors ``_iter_sbdb_zone_snapshots`` so stats match the rows
that ship. Aggregations run server-side (GROUP BY) to keep the ~1.3M-row
scan out of the ORM.
"""

import gzip
import logging
import math
import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import orjson
from sqlalchemy import Integer, cast, func, or_
from sqlalchemy.orm import Session

from space_map_data.constants.categories import (
    COMET_ORBIT_CLASSES,
    COMETS_SLUG,
    SOLAR_SYSTEM_SLUG,
)
from space_map_data.export.groups.registry import (
    CLASS_SLUG_PREFIX,
    SMALL_BODY_FLAG_SLUG_PREFIX,
)
from space_map_data.export.names import Names, ObjectNames
from space_map_data.export.notable import NotableObject, render_geometry
from space_map_data.export.objects.body_radius import BodyRadii
from space_map_data.export.small_body_color import (
    albedo_beyond_hex,
    resolve_small_body_color,
)
from space_map_data.models.object.main import Object, OrbitalSource
from space_map_data.models.object.sbdb import SBDB, CometPrefix, OrbitClass

logger = logging.getLogger(__name__)

# Target sample count for the orbit-class scatter plot. Allocation is
# sqrt-weighted by population with a per-class floor so even tiny classes
# (a few dozen rows) stay visible. No upper cap — MBA dominates the chart
# the same way it dominates the real population.
SCATTER_TARGET = 1000
SCATTER_FLOOR = 5

# Statically-picked "notable members" per group, embedded in the group bundle
# so the frontend renders the strip + members list without per-object fetches.
NOTABLE_MEMBER_COUNT = 20

# When a small body was found, as on its own page: SBDB's first observation
# stands in where no discovery is known.
DISCOVERED = func.coalesce(Object.discovery_date, SBDB.first_obs)
# SQLite casts the leading integer of a text, so -466 for "-0466-01-01".
DISCOVERED_YEAR = cast(DISCOVERED, Integer)


@dataclass
class OrbitClassSample:
    """One scatter-plot point for the orbit-class chart."""

    slug: str  # class-<OrbitClass.name>
    names: Names  # the names of the body's page
    a: float | None  # AU; None for parabolic comets (e = 1)
    e: float
    q: float  # AU; perihelion, always defined
    i: float | None  # deg
    neo: bool
    pha: bool


@dataclass
class LargestBody:
    """The biggest member of a group, by diameter. Small-body groups measure
    SBDB diameters, the solar-system categories rank PCK radii."""

    names: Names
    diameter_km: float
    # The page id of the body: the card links it, and it keys the localized
    # names.
    object_id: str


@dataclass
class SmallBodyGroupStats:
    """Per-slug counts, histograms, scatter samples, PHA counts, largest body."""

    member_counts: dict[str, int] = field(default_factory=dict)
    # Members with an IAU name, per asteroid class slug. Comets are omitted:
    # they all carry a designation, so their named/total split is meaningless.
    named_counts: dict[str, int] = field(default_factory=dict)
    discovery_histograms: dict[str, dict[int, int]] = field(default_factory=dict)
    # Page slug -> the comets its timeline lists below it, as (object id,
    # discovery year, names), earliest first.
    listed_discoveries: dict[str, list[tuple[str, int, Names]]] = field(
        default_factory=dict
    )
    orbit_samples: list[OrbitClassSample] = field(default_factory=list)
    # NEO is omitted on purpose: 100 % on IEO/ATE/APO/AMO, 0 % elsewhere.
    pha_counts: dict[str, int] = field(default_factory=dict)
    largest_bodies: dict[str, LargestBody] = field(default_factory=dict)
    notable_members: dict[str, list[NotableObject]] = field(default_factory=dict)
    # Typical Earth MOID, flag groups only — how close the population comes.
    median_moids: dict[str, float] = field(default_factory=dict)


def _exported_sbdb_filter():
    """The row-level filter shared with `_iter_sbdb_zone_snapshots`."""
    return (
        SBDB.prefix.is_distinct_from(CometPrefix.D),
        or_(
            Object.orbital_source.is_(None),
            Object.orbital_source == OrbitalSource.sbdb,
        ),
    )


def _allocate_samples(
    class_counts: dict[OrbitClass, int],
    target: int = SCATTER_TARGET,
    floor: int = SCATTER_FLOOR,
) -> dict[OrbitClass, int]:
    """sqrt-weighted allocation with a per-class floor capped by population.

    Classes with 0 members get 0. No upper cap — MBA naturally dominates.
    """
    weights = {cls: math.sqrt(n) for cls, n in class_counts.items() if n > 0}
    total_w = sum(weights.values())
    out: dict[OrbitClass, int] = {}
    for cls, n in class_counts.items():
        if n == 0:
            out[cls] = 0
            continue
        raw = round(target * weights[cls] / total_w)
        out[cls] = min(max(raw, floor), n)
    return out


def _sample_orbit_class(
    session: Session, names: ObjectNames, cls: OrbitClass, n: int
) -> list[OrbitClassSample]:
    """Pick ``n`` deterministic samples from one orbit class.

    Ordered by ``Object.random_int`` — that's a hash of the PK populated at
    insert, so the same rows come back across export runs as long as the DB
    is the same. Skips rows missing the elements we plot.
    """
    rows = (
        session.query(
            SBDB.object_id,
            SBDB.a,
            SBDB.e,
            SBDB.q,
            SBDB.i,
            SBDB.neo,
            SBDB.pha,
        )
        .join(Object, Object.id == SBDB.object_id)
        .filter(*_exported_sbdb_filter())
        .filter(SBDB.class_ == cls)
        .filter(SBDB.e.is_not(None), SBDB.q.is_not(None))
        .order_by(Object.random_int)
        .limit(n)
        .all()
    )
    slug = f"{CLASS_SLUG_PREFIX}{cls.name}"
    found = names.objects(row.object_id for row in rows)
    return [
        OrbitClassSample(
            slug=slug,
            names=found[object_id],
            a=a,
            e=e,
            q=q,
            i=i,
            neo=bool(neo),
            pha=bool(pha),
        )
        for (object_id, a, e, q, i, neo, pha) in rows
    ]


def build_orbit_class_samples(
    session: Session, names: ObjectNames, class_counts: dict[OrbitClass, int]
) -> list[OrbitClassSample]:
    """Pick a representative scatter sample for every non-empty orbit class.
    Each dot has the names of its body's page."""
    allocation = _allocate_samples(class_counts)
    samples: list[OrbitClassSample] = []
    short_falls: list[tuple[str, int, int]] = []
    for cls, n in allocation.items():
        if n == 0:
            continue
        class_samples = _sample_orbit_class(session, names, cls, n)
        samples.extend(class_samples)
        if len(class_samples) < n:
            short_falls.append((cls.name, n, len(class_samples)))
    if short_falls:
        logger.info(
            "Orbit class sampling shortfall (missing a/e/q in DB): %s",
            ", ".join(f"{c}: {got}/{want}" for c, want, got in short_falls),
        )
    logger.info(
        "Built %d orbit-class scatter samples across %d classes (target=%d, floor=%d)",
        len(samples),
        sum(1 for n in allocation.values() if n > 0),
        SCATTER_TARGET,
        SCATTER_FLOOR,
    )
    return samples


def _largest_body(
    session: Session, names: ObjectNames, *filter_clauses
) -> LargestBody | None:
    """Largest ``diameter`` matching the filters; ``None`` if nothing has one.

    Skips the orbital-source clause so SPICE-routed dwarf planets (Ceres,
    Pluto, …) still count.
    """
    row = (
        session.query(SBDB.object_id, SBDB.diameter)
        .join(Object, Object.id == SBDB.object_id)
        .filter(SBDB.prefix.is_distinct_from(CometPrefix.D))
        .filter(SBDB.diameter.is_not(None))
        .filter(*filter_clauses)
        .order_by(SBDB.diameter.desc())
        .limit(1)
        .one_or_none()
    )
    if row is None:
        return None
    object_id, diameter = row
    return LargestBody(
        names=names.object(object_id), diameter_km=diameter, object_id=object_id
    )


def _notable_members(
    session: Session,
    names: ObjectNames,
    *filter_clauses,
    radii: BodyRadii | None = None,
    poles: dict[int, dict] | None = None,
) -> list[NotableObject]:
    """Top members by (has image, sitelinks, diameter, brightness).

    Sitelinks dominate in practice — image availability mostly promotes the
    photogenic famous few into the strip's leading slots. Diameter then H
    degrade gracefully for groups with no Wikidata coverage at all. Like
    ``_largest_body``, skips the orbital-source clause so SPICE-routed dwarf
    planets (Ceres, Pluto, …) still rank. spkid tiebreak keeps the selection
    deterministic across exports.

    ``radii`` gives each member the render size the 3D scene draws. ``poles``
    gives the PCK dwarfs (Ceres in MBA, Pluto in TNO) the axial tilt they get
    on the dwarf-planet page.
    """
    rows = (
        session.query(
            Object.id,
            Object.naif_id,
            Object.wikidata_qid,
            Object.object_type,
            SBDB.spkid,
            SBDB.diameter,
            DISCOVERED,
            SBDB.albedo,
            SBDB.spec_B,
            SBDB.spec_T,
        )
        .join(Object, Object.id == SBDB.object_id)
        .filter(SBDB.prefix.is_distinct_from(CometPrefix.D))
        .filter(SBDB.spkid.is_not(None))
        .filter(*filter_clauses)
        .order_by(
            Object.image_available.desc(),
            Object.sitelinks_count.desc(),
            SBDB.diameter.desc().nullslast(),
            SBDB.H.asc().nullslast(),
            SBDB.spkid,
        )
        .limit(NOTABLE_MEMBER_COUNT)
        .all()
    )
    radii = radii or BodyRadii()
    members: list[NotableObject] = []
    for row in rows:
        (
            object_id,
            naif_id,
            qid,
            object_type,
            spkid,
            diameter,
            discovered,
            albedo,
            spec_b,
            spec_t,
        ) = row
        size = radii.pick(object_id, naif_id, qid, object_type)
        geo = render_geometry(size, naif_id, poles)
        surface = resolve_small_body_color(object_id, spkid, spec_b or spec_t, albedo)
        members.append(
            NotableObject(
                object_id=object_id,
                wikidata_qid=qid,
                names=names.object(object_id),
                diameter_km=diameter,
                date=discovered,
                radii=geo.radii,
                pole=geo.pole,
                albedo=albedo,
                # SMASS (spec_B) preferred over Tholen (spec_T).
                spec=spec_b or spec_t,
                # Lineup needs only the colour, not its derivation method.
                color=surface.color,
                geometric_albedo=albedo_beyond_hex(surface),
            )
        )
    return members


def build_small_body_group_stats(
    session: Session,
    names: ObjectNames,
    radii: BodyRadii | None = None,
    poles: dict[int, dict] | None = None,
) -> SmallBodyGroupStats:
    """Return member counts and discovery-year histograms per small-body group.

    All aggregation runs in SQL — the function pulls only summary rows
    (~5k for class×year histograms, ~200 each for NEO/PHA). Rows without a
    date are excluded from histograms but still count toward
    ``member_counts``. ``radii``/``poles`` give notable members
    their render size + tilt for the lineup hero.
    """
    base = (
        session.query(SBDB)
        .join(Object, Object.id == SBDB.object_id)
        .filter(*_exported_sbdb_filter())
    )

    class_counts_rows = (
        base.with_entities(SBDB.class_, func.count(SBDB.spkid))
        .group_by(SBDB.class_)
        .all()
    )
    class_counts: dict[OrbitClass, int] = {cls: n for cls, n in class_counts_rows}
    member_counts: dict[str, int] = {
        f"{CLASS_SLUG_PREFIX}{cls.name}": n for cls, n in class_counts.items()
    }
    neo_count = base.filter(SBDB.neo.is_(True)).count()
    pha_count = base.filter(SBDB.pha.is_(True)).count()
    member_counts[f"{SMALL_BODY_FLAG_SLUG_PREFIX}neo"] = neo_count
    member_counts[f"{SMALL_BODY_FLAG_SLUG_PREFIX}pha"] = pha_count

    # Named (IAU-named) counts per asteroid class. Asteroids are overwhelmingly
    # designation-only (~1.7 % named), so the frontend pairs this with the total.
    # Comet classes are excluded — every comet shows a designation regardless.
    named_counts_rows = (
        base.with_entities(SBDB.class_, func.count(SBDB.spkid))
        .filter(SBDB.name.is_not(None), SBDB.name != "")
        .filter(SBDB.class_.not_in(COMET_ORBIT_CLASSES))
        .group_by(SBDB.class_)
        .all()
    )
    named_counts = {
        f"{CLASS_SLUG_PREFIX}{cls.name}": n for cls, n in named_counts_rows if n
    }

    discovery_histograms: dict[str, dict[int, int]] = defaultdict(dict)

    class_year_rows = (
        base.with_entities(SBDB.class_, DISCOVERED_YEAR, func.count(SBDB.spkid))
        .filter(DISCOVERED_YEAR > 0)
        .group_by(SBDB.class_, DISCOVERED_YEAR)
        .all()
    )
    for cls, year, n in class_year_rows:
        discovery_histograms[f"{CLASS_SLUG_PREFIX}{cls.name}"][year] = n

    for flag, column in (("neo", SBDB.neo), ("pha", SBDB.pha)):
        flag_year_rows = (
            base.with_entities(DISCOVERED_YEAR, func.count(SBDB.spkid))
            .filter(column.is_(True), DISCOVERED_YEAR > 0)
            .group_by(DISCOVERED_YEAR)
            .all()
        )
        for year, n in flag_year_rows:
            discovery_histograms[f"{SMALL_BODY_FLAG_SLUG_PREFIX}{flag}"][year] = n

    # The few comets seen before the Common Era would stretch the axis of a
    # timeline over 2,000 empty years.
    listed_discoveries: dict[str, list[tuple[str, int, Names]]] = defaultdict(list)
    ancient_rows = (
        base.with_entities(
            SBDB.object_id, DISCOVERED_YEAR, SBDB.class_, SBDB.neo, SBDB.pha
        )
        .filter(DISCOVERED_YEAR < 0)
        .order_by(DISCOVERED_YEAR)
    )
    for object_id, year, cls, neo, pha in ancient_rows:
        slugs = [SOLAR_SYSTEM_SLUG, COMETS_SLUG, f"{CLASS_SLUG_PREFIX}{cls.name}"]
        slugs += [
            f"{SMALL_BODY_FLAG_SLUG_PREFIX}{flag}"
            for flag, is_member in (("neo", neo), ("pha", pha))
            if is_member
        ]
        for slug in slugs:
            listed_discoveries[slug].append((object_id, year, names.object(object_id)))

    undated = (
        base.with_entities(func.count(SBDB.spkid)).filter(DISCOVERED.is_(None)).scalar()
        or 0
    )
    if undated:
        logger.info(
            "Small-body discovery histograms: %d rows without a date excluded", undated
        )

    pha_per_class_rows = (
        base.with_entities(SBDB.class_, func.count(SBDB.spkid))
        .filter(SBDB.pha.is_(True))
        .group_by(SBDB.class_)
        .all()
    )
    pha_counts = {
        f"{CLASS_SLUG_PREFIX}{cls.name}": n for cls, n in pha_per_class_rows if n
    }

    largest_bodies: dict[str, LargestBody] = {}
    for cls in class_counts:
        body = _largest_body(session, names, SBDB.class_ == cls)
        if body is not None:
            largest_bodies[f"{CLASS_SLUG_PREFIX}{cls.name}"] = body
    neo_largest = _largest_body(session, names, SBDB.neo.is_(True))
    if neo_largest is not None:
        largest_bodies[f"{SMALL_BODY_FLAG_SLUG_PREFIX}neo"] = neo_largest
    pha_largest = _largest_body(session, names, SBDB.pha.is_(True))
    if pha_largest is not None:
        largest_bodies[f"{SMALL_BODY_FLAG_SLUG_PREFIX}pha"] = pha_largest

    # Flag groups only: the classes already headline named/largest/hazardous,
    # and a class-wide MOID says little when the class is defined by its orbit.
    median_moids: dict[str, float] = {}
    for slug, flag_clause in (
        (f"{SMALL_BODY_FLAG_SLUG_PREFIX}neo", SBDB.neo.is_(True)),
        (f"{SMALL_BODY_FLAG_SLUG_PREFIX}pha", SBDB.pha.is_(True)),
    ):
        moids = [
            moid
            for (moid,) in base.with_entities(SBDB.moid)
            .filter(flag_clause, SBDB.moid.is_not(None))
            .all()
        ]
        total = member_counts[slug]
        if moids:
            median_moids[slug] = statistics.median(moids)
        if len(moids) < total:
            logger.info(
                "%s median MOID computed over %d of %d members (%d lack a moid)",
                slug,
                len(moids),
                total,
                total - len(moids),
            )

    notable_members: dict[str, list[NotableObject]] = {}
    for cls in class_counts:
        members = _notable_members(
            session,
            names,
            SBDB.class_ == cls,
            radii=radii,
            poles=poles,
        )
        if members:
            notable_members[f"{CLASS_SLUG_PREFIX}{cls.name}"] = members
    neo_notable = _notable_members(
        session,
        names,
        SBDB.neo.is_(True),
        radii=radii,
        poles=poles,
    )
    if neo_notable:
        notable_members[f"{SMALL_BODY_FLAG_SLUG_PREFIX}neo"] = neo_notable
    pha_notable = _notable_members(
        session,
        names,
        SBDB.pha.is_(True),
        radii=radii,
        poles=poles,
    )
    if pha_notable:
        notable_members[f"{SMALL_BODY_FLAG_SLUG_PREFIX}pha"] = pha_notable

    logger.info(
        "Built small-body group stats: %d classes, NEO=%d, PHA=%d, "
        "%d named (asteroid classes only), histograms for %d slugs, "
        "largest body for %d slugs, notable members for %d slugs",
        len(class_counts),
        neo_count,
        pha_count,
        sum(named_counts.values()),
        len(discovery_histograms),
        len(largest_bodies),
        len(notable_members),
    )
    orbit_samples = build_orbit_class_samples(session, names, class_counts)
    return SmallBodyGroupStats(
        member_counts=member_counts,
        named_counts=named_counts,
        discovery_histograms=discovery_histograms,
        listed_discoveries=listed_discoveries,
        orbit_samples=orbit_samples,
        pha_counts=pha_counts,
        largest_bodies=largest_bodies,
        notable_members=notable_members,
        median_moids=median_moids,
    )


def write_orbit_samples(out_dir: Path, samples: list[OrbitClassSample]) -> None:
    """Write the shared scatter-plot sample file at groups/__orbit_samples__.json.gz.

    Shape: ``{"samples": [...]}``. Per-class real counts live in the existing
    groups __index__.json — no need to duplicate them here.
    """
    payload = {
        "samples": [
            {
                "slug": s.slug,
                "name": s.names.name,
                "a": s.a,
                "e": s.e,
                "q": s.q,
                "i": s.i,
                "neo": s.neo,
                "pha": s.pha,
            }
            | ({"names": names} if (names := s.names.overrides()) else {})
            for s in samples
        ],
    }
    path = out_dir / "groups" / "__orbit_samples__.json.gz"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(gzip.compress(orjson.dumps(payload)))
    logger.info(
        "Wrote orbit-class scatter samples: %d points → %s",
        len(samples),
        path.name,
    )
