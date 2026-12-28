"""The observatories, ground stations and telescopes of
`constants.nomenclature.observatories` as features of Earth.

A site is the parent of its telescopes. The label sizes are not measured: the
label of a site shows from farther than those of the telescopes it holds.
"""

import logging
from collections import Counter

from space_map_data.constants.nomenclature.observatories import (
    SITE_TYPES,
    GroundPlace,
    ground_places,
)
from space_map_data.ingest.providers.earth_places import place_row
from space_map_data.models.feature import FeatureSource

logger = logging.getLogger(__name__)

SITE_EXTENT_M = 20_000
TELESCOPE_EXTENT_M = 1_000


def _position_credit(place: GroundPlace) -> str | None:
    """The credits key for the position, if it is not that of the item."""
    source = place.sources.get("position", "")
    if source.startswith("MPC"):
        return "mpc-observatories"
    return "openstreetmap" if source == "OpenStreetMap" else None


def build_telescope_features() -> list[dict]:
    """The rows of `ground_places`."""
    places = ground_places()
    rows = [
        {
            **place_row(
                FeatureSource.telescopes, place.slug, place.name, place.lat, place.lon
            ),
            "parent_feature_id": place.parent,
            "wikidata_qid": place.qid,
            "feature_type_code": SITE_TYPES[place.type],
            "label_extent_m": place.label_extent_m
            or (TELESCOPE_EXTENT_M if place.parent else SITE_EXTENT_M),
            "has_label": place.label,
            "kind": place.kind,
            "aperture_m": place.aperture_m,
            "first_light": place.first_light,
            "ended": place.ended,
            # Null, not false: the export leaves out what is null.
            "under_construction": place.under_construction or None,
            "position_source": _position_credit(place),
            "mpc_code": place.mpc_code,
            "operator_qids": place.operators or None,
            "types": place.types or None,
            "works": place.works or None,
        }
        for place in places
    ]
    logger.info(
        "Observatory features: %s; %d without a Wikidata item",
        ", ".join(f"{n} {t}" for t, n in Counter(p.type for p in places).items()),
        sum(place.qid is None for place in places),
    )
    return rows
