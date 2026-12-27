"""Ingest the launch ranges, their places and their pads as features of Earth.

Three levels, each the parent of the next: a range of `LAUNCH_SITES`, the
places in it that are not the range itself under another name, and the pads.
The site and pad tables and the launchlog come first, so `launch_site` and
`launchlog` run before this.

A range or a place has the midpoint and the extent of its pads that launched,
or of every placed pad where GCAT names none per launch. Drop zones and disused
annexes hundreds of kilometres out would otherwise move the midpoint off the
site.

Every placed pad is a feature. The map labels one pad for each point, the most
launched of those that share it. A pad with no launch and a coarse position has
no label either: GCAT parks such pads on their site's own point.

None has a page of its own: the group page of the range has what there is to
show.
"""

import logging
import math
import re
from collections import defaultdict
from collections.abc import Collection

from sqlalchemy import delete, insert

from space_map_data.constants.earth_sats.featured import EARTH_ID
from space_map_data.constants.earth_sats.gcat_qids import GCAT_SITE_QIDS
from space_map_data.constants.earth_sats.launch_sites import (
    LAUNCH_SITE_SLUG_PREFIX,
    LAUNCH_SITES,
    LaunchSiteSpec,
    pad_feature_id,
    place_feature_id,
)
from space_map_data.constants.nomenclature.feature_types import LAUNCH_PAD, LAUNCH_SITE
from space_map_data.export.groups.launch_site import (
    GcatPlaces,
    load_gcat_places,
    pad_labels,
)
from space_map_data.models.feature import Feature, FeatureSource
from space_map_data.models.object import LaunchPad
from space_map_data.utils.db import get_session

logger = logging.getLogger(__name__)

# Label extent of a pad, and the least label extent of what holds pads: a range
# of one pad must still show before the pad does.
PAD_EXTENT_M = 2_000
MIN_PLACE_EXTENT_M = 8_000
MIN_RANGE_EXTENT_M = 40_000

# Past this error, about 1 km, a pad with no launch has no label.
MAX_UNUSED_PAD_ERROR_DEG = 0.01

# Pads share a label when they agree to this many decimals, about 10 m.
_SAME_POINT_DECIMALS = 4

_KM_PER_DEG = 111.195

Point = tuple[float, float]


def span(points: Collection[Point]) -> tuple[Point, float]:
    """Midpoint of ``points`` as (lat, lon), and the diameter in metres of the
    circle around it that holds them all."""
    _, lon0 = next(iter(points))
    # Longitudes relative to the first, so a site on the antimeridian holds together.
    offsets = [(lat, (lon - lon0 + 180) % 360 - 180) for lat, lon in points]
    lats, lons = zip(*offsets)
    lat = (min(lats) + max(lats)) / 2
    dlon = (min(lons) + max(lons)) / 2
    scale = math.cos(math.radians(lat))
    radius_deg = max(math.hypot(a - lat, (b - dlon) * scale) for a, b in offsets)
    lon = (lon0 + dlon + 180) % 360 - 180
    return (lat, lon), 2 * radius_deg * _KM_PER_DEG * 1000


def _point(pad: LaunchPad) -> Point:
    assert pad.latitude is not None and pad.longitude is not None
    return pad.latitude, pad.longitude


class _RangePads:
    """The placed pads of one range, by place."""

    def __init__(self, places: GcatPlaces, ucodes: list[str]) -> None:
        self.by_place: dict[str, list[LaunchPad]] = {
            ucode: [
                pad
                for pad in places.pads.get(ucode, ())
                if pad.latitude is not None and pad.longitude is not None
            ]
            for ucode in ucodes
        }
        self.launches = {
            (ucode, pad.code): len(places.pad_launches.get((ucode, pad.code), ()))
            for ucode, pads in self.by_place.items()
            for pad in pads
        }

    def _well_placed(self, ucodes: Collection[str]) -> list[tuple[str, LaunchPad]]:
        return [
            (ucode, pad)
            for ucode in ucodes
            for pad in self.by_place[ucode]
            if self.launches[ucode, pad.code]
            or (pad.error_deg or 0) <= MAX_UNUSED_PAD_ERROR_DEG
        ]

    def points(self, ucodes: Collection[str]) -> list[Point]:
        """Where the pads of ``ucodes`` that launched are, else all of them."""
        pads = self._well_placed(ucodes)
        used = [(u, pad) for u, pad in pads if self.launches[u, pad.code]]
        return [_point(pad) for _, pad in used or pads]

    def labelled(self) -> set[tuple[str, str]]:
        """The (ucode, pad code) of the pads with a label."""
        best: dict[Point, tuple[int, tuple[str, str]]] = {}
        for ucode, pad in self._well_placed(list(self.by_place)):
            lat, lon = _point(pad)
            point = (round(lat, _SAME_POINT_DECIMALS), round(lon, _SAME_POINT_DECIMALS))
            launches = self.launches[ucode, pad.code]
            if point not in best or launches > best[point][0]:
                best[point] = (launches, (ucode, pad.code))
        return {key for _, key in best.values()}


def _range_rows(spec: LaunchSiteSpec, places: GcatPlaces) -> list[dict]:
    """The features of one range, each after its parent. A range with no
    position has none."""
    group_slug = f"{LAUNCH_SITE_SLUG_PREFIX}{spec.slug}"
    ucodes = places.ucodes(spec.gcat_sites)
    pads = _RangePads(places, ucodes)

    def row(feature_id: str, name: str, point: Point, **fields: object) -> dict:
        return {
            "feature_id": feature_id,
            "source": FeatureSource.gcat,
            "object_id": EARTH_ID,
            "parent_feature_id": None,
            "group_slug": group_slug,
            "wikidata_qid": None,
            "name": name,
            "full_name": None,
            "target": "earth",
            "center_lat": round(point[0], 5),
            "center_lon": round(point[1], 5),
            "has_label": True,
            **fields,
        }

    def site(
        feature_id: str, name: str, codes: list[str], min_extent_m: int, **fields
    ) -> dict | None:
        """A range or a place, on its pads, else on GCAT's own points for it."""
        points = pads.points(codes) or [
            (known.latitude, known.longitude)
            for code in codes
            if (known := places.canonical.get(code))
            and known.latitude is not None
            and known.longitude is not None
        ]
        if not points:
            return None
        middle, extent_m = span(points)
        return row(
            feature_id,
            name,
            middle,
            feature_type_code=LAUNCH_SITE,
            label_extent_m=max(min_extent_m, round(extent_m)),
            launches=places.launch_count(codes),
            **fields,
        )

    whole = site(
        spec.slug,
        spec.name,
        ucodes,
        MIN_RANGE_EXTENT_M,
        wikidata_qid=spec.label_qid or spec.wikidata_qid,
    )
    if whole is None:
        return []
    rows = [whole]
    parents: dict[str, str] = {}
    for ucode in places.ucodes(spec.labelled_places):
        known = places.canonical.get(ucode)
        # GCAT ends a name with the state or country.
        own = ((known.name if known else None) or ucode).rpartition(", ")
        place = site(
            place_feature_id(spec, ucode),
            own[0] or own[2],
            [ucode],
            MIN_PLACE_EXTENT_M,
            wikidata_qid=GCAT_SITE_QIDS.get(ucode),
            parent_feature_id=spec.slug,
        )
        if place is not None:
            parents[ucode] = place["feature_id"]
            rows.append(place)

    labelled = pads.labelled()
    for ucode, held in pads.by_place.items():
        labels = pad_labels([p.name or p.short_name or p.code for p in held])
        for pad, label in zip(held, labels):
            rows.append(
                row(
                    pad_feature_id(spec, ucode, pad.code),
                    pad.code,
                    _point(pad),
                    feature_type_code=LAUNCH_PAD,
                    full_name=label if label and label != pad.code else None,
                    parent_feature_id=parents.get(ucode, spec.slug),
                    label_extent_m=PAD_EXTENT_M,
                    has_label=(ucode, pad.code) in labelled,
                    launches=pads.launches[ucode, pad.code],
                )
            )
    return rows


def _check_ids(rows: list[dict]) -> None:
    """Raise if an id is no slug, or if two features have the same one."""
    names: dict[str, list[str]] = defaultdict(list)
    for row in rows:
        names[row["feature_id"]].append(row["name"])
    malformed = [
        i
        for i in names
        if i.isdigit() or not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", i)
    ]
    shared = [f"{i} ({', '.join(n)})" for i, n in names.items() if len(n) > 1]
    if malformed or shared:
        raise RuntimeError(
            f"Launch feature ids: malformed {malformed}, shared {shared}. An id is"
            " in URLs, so give one of the pads another code in PAD_ID_CODES."
        )


def build_launch_features(places: GcatPlaces) -> list[dict]:
    """The rows of every range with a position."""
    rows: list[dict] = []
    unplaced: list[str] = []
    for spec in LAUNCH_SITES:
        if not spec.on_map:
            continue
        found = _range_rows(spec, places)
        rows += found
        if not found:
            unplaced.append(spec.slug)
    _check_ids(rows)
    pads = [row for row in rows if row["feature_type_code"] == LAUNCH_PAD]
    logger.info(
        "Launch features: %d, %d of them pads (%d with a label); no position for %s",
        len(rows),
        len(pads),
        sum(row["has_label"] for row in pads),
        ", ".join(unplaced) or "none",
    )
    return rows


def ingest() -> None:
    """Replace the features of GCAT."""
    session = get_session()
    rows = build_launch_features(load_gcat_places(session))
    session.execute(delete(Feature).where(Feature.source == FeatureSource.gcat))
    if rows:
        session.execute(insert(Feature), rows)
    session.commit()
