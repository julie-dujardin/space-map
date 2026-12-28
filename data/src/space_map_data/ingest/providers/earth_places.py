"""The features of Earth, whose ids are slugs of our own."""

import re
from collections import defaultdict

from sqlalchemy import delete, insert

from space_map_data.constants.earth_sats.featured import EARTH_ID
from space_map_data.models.feature import Feature, FeatureSource
from space_map_data.utils.db import get_session


def place_row(
    source: FeatureSource, feature_id: str, name: str, lat: float, lon: float
) -> dict:
    """The columns that every place has. The caller adds its own; all rows of
    one source must have the same ones."""
    return {
        "feature_id": feature_id,
        "source": source,
        "object_id": EARTH_ID,
        "name": name,
        "target": "earth",
        "center_lat": round(lat, 5),
        "center_lon": round(lon, 5),
    }


def replace_places(rows_by_source: dict[FeatureSource, list[dict]]) -> None:
    """Replace the features of each source. Raise if an id is no slug, or if two
    of them share one. All sources go together, so that an id can move from one
    to another."""
    names: dict[str, list[str]] = defaultdict(list)
    for rows in rows_by_source.values():
        for row in rows:
            names[row["feature_id"]].append(row["name"])
    # Digits alone are an id of the IAU.
    malformed = [
        i
        for i in names
        if i.isdigit() or not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", i)
    ]
    shared = [f"{i} ({', '.join(n)})" for i, n in names.items() if len(n) > 1]
    if malformed or shared:
        raise RuntimeError(
            f"Ids of the places of Earth: malformed {malformed}, shared {shared}."
            " An id is in URLs, so change that of the newer feature: a pad has its"
            " code in PAD_ID_CODES, a telescope its slug in observatories.yaml or places.yaml."
        )
    session = get_session()
    session.execute(delete(Feature).where(Feature.source.in_(rows_by_source)))
    for rows in rows_by_source.values():
        if rows:
            session.execute(insert(Feature), rows)
    session.commit()
