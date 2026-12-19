"""Map labels of the launch sites: ranges, the places in them, and their pads.

The three levels are one flat list. Each label has the midpoint and the extent
of the ground it names, and the map shows the level that fits the zoom.

A range spans the pads that launched, or every placed pad where GCAT names
none per launch. Drop zones and disused annexes hundreds of kilometres out
would otherwise move its midpoint off the site.
"""

import gzip
import logging
import math
from collections.abc import Collection
from pathlib import Path

import orjson

from space_map_data.constants.earth_sats.gcat_qids import GCAT_SITE_QIDS
from space_map_data.constants.earth_sats.launch_sites import (
    LAUNCH_SITE_SLUG_PREFIX,
    LAUNCH_SITES,
    LaunchSiteSpec,
)
from space_map_data.export.groups.launch_site import GcatPlaces
from space_map_data.export.names import Names, entity_names
from space_map_data.export.wikidata import WikidataEntityCache
from space_map_data.models.object import LaunchPad

logger = logging.getLogger(__name__)

# Extent of a pad, and the least extent of what holds pads: a range of one pad
# must still show before the pad does.
PAD_DIAMETER_M = 2_000  # mirrored in the frontend's launch-labels.ts
MIN_PLACE_DIAMETER_M = 8_000
MIN_RANGE_DIAMETER_M = 40_000

# A pad with no launch is left out past this error, about 1 km: GCAT parks such
# pads on their site's own point.
MAX_UNUSED_PAD_ERROR_DEG = 0.01

# Pads are one label when they agree to this many decimals, about 10 m.
_SAME_POINT_DECIMALS = 4

_KM_PER_DEG = 111.195

Point = tuple[float, float]


def _span(points: Collection[Point]) -> tuple[Point, float]:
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


def _label(
    slug: str, names: Names, points: Collection[Point], min_diameter_m: int
) -> dict:
    (lat, lon), diameter_m = _span(points)
    entry: dict = {
        "slug": slug,
        "name": names.name,
        "lat": round(lat, 5),
        "lon": round(lon, 5),
        "diameter_m": max(min_diameter_m, round(diameter_m)),
    }
    if overrides := names.overrides():
        entry["names"] = overrides
    return entry


def _entity_names(
    qid: str | None, fallback: str, entities: WikidataEntityCache
) -> Names:
    names = entity_names(entities.get_referenced(qid), fallback)
    # French labels are common nouns: "centre spatial guyanais".
    return Names(
        names.name[:1].upper() + names.name[1:],
        {lang: name[:1].upper() + name[1:] for lang, name in names.langs.items()},
    )


class _RangePads:
    """The placed pads of one range, by place."""

    def __init__(self, places: GcatPlaces, ucodes: list[str]) -> None:
        self._launches = {
            (ucode, pad.code): len(places.pad_launches.get((ucode, pad.code), ()))
            for ucode in ucodes
            for pad in places.pads.get(ucode, ())
        }
        self.by_place: dict[str, list[LaunchPad]] = {}
        self.skipped = 0
        for ucode in ucodes:
            kept = self.by_place.setdefault(ucode, [])
            for pad in places.pads.get(ucode, ()):
                if pad.latitude is None or pad.longitude is None:
                    continue
                if (
                    not self._launches[ucode, pad.code]
                    and (pad.error_deg or 0) > MAX_UNUSED_PAD_ERROR_DEG
                ):
                    self.skipped += 1
                    continue
                kept.append(pad)

    def points(self, ucodes: Collection[str]) -> list[Point]:
        """Where the pads of ``ucodes`` that launched are, else all of them."""
        pads = [(u, pad) for u in ucodes for pad in self.by_place[u]]
        used = [(u, pad) for u, pad in pads if self._launches[u, pad.code]]
        return [_point(pad) for _, pad in used or pads]

    def labelled(self) -> list[LaunchPad]:
        """One pad per point, the most launched of those that share it."""
        best: dict[Point, tuple[int, LaunchPad]] = {}
        for ucode, pads in self.by_place.items():
            for pad in pads:
                lat, lon = _point(pad)
                key = (
                    round(lat, _SAME_POINT_DECIMALS),
                    round(lon, _SAME_POINT_DECIMALS),
                )
                launches = self._launches[ucode, pad.code]
                if key not in best or launches > best[key][0]:
                    best[key] = (launches, pad)
        return [pad for _, pad in best.values()]


def _point(pad: LaunchPad) -> Point:
    assert pad.latitude is not None and pad.longitude is not None
    return pad.latitude, pad.longitude


def _range_labels(
    spec: LaunchSiteSpec, places: GcatPlaces, entities: WikidataEntityCache
) -> tuple[list[dict], int]:
    """The labels of one range, and the count of pads left out."""
    slug = f"{LAUNCH_SITE_SLUG_PREFIX}{spec.slug}"
    ucodes = places.ucodes(spec.gcat_sites)
    pads = _RangePads(places, ucodes)

    def located(codes: list[str]) -> list[Point]:
        """The pads of ``codes``, else GCAT's own points for the places."""
        return pads.points(codes) or [
            (row.latitude, row.longitude)
            for code in codes
            if (row := places.canonical.get(code))
            and row.latitude is not None
            and row.longitude is not None
        ]

    points = located(ucodes)
    if not points:
        return [], pads.skipped
    names = _entity_names(spec.label_qid or spec.wikidata_qid, spec.name, entities)
    labels = [_label(slug, names, points, MIN_RANGE_DIAMETER_M)]
    for ucode in places.ucodes(spec.labelled_places):
        if not (points := located([ucode])):
            continue
        row = places.canonical.get(ucode)
        # GCAT ends a name with the state or country.
        own = ((row.name if row else None) or ucode).rpartition(", ")
        names = _entity_names(GCAT_SITE_QIDS.get(ucode), own[0] or own[2], entities)
        labels.append(_label(slug, names, points, MIN_PLACE_DIAMETER_M))
    labels += [
        _label(slug, Names(pad.code), [_point(pad)], PAD_DIAMETER_M)
        for pad in pads.labelled()
    ]
    return labels, pads.skipped


def build_launch_labels(
    places: GcatPlaces, entities: WikidataEntityCache
) -> list[dict]:
    """The labels of every range with a position."""
    labels: list[dict] = []
    skipped = 0
    unplaced: list[str] = []
    for spec in LAUNCH_SITES:
        if not spec.on_map:
            continue
        found, left_out = _range_labels(spec, places, entities)
        labels += found
        skipped += left_out
        if not found:
            unplaced.append(spec.slug)
    logger.info(
        "Launch labels: %d; %d unused pads with a coarse position left out; "
        "no position for %s",
        len(labels),
        skipped,
        ", ".join(unplaced) or "none",
    )
    return labels


def write_launch_labels(out_dir: Path, labels: list[dict]) -> None:
    """Write groups/__launch_labels__.json.gz."""
    path = out_dir / "groups" / "__launch_labels__.json.gz"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(gzip.compress(orjson.dumps(labels)))
    logger.info("Wrote %d launch labels → %s", len(labels), path.name)
