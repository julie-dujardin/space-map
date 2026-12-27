"""Which surface features a list shows, and in which order.

Shared by the ``ft-`` type pages and each body's own Features tab so both list
the same features in the same order.
"""

from collections.abc import Mapping

from space_map_data.export.names import Names, feature_item, feature_names
from space_map_data.export.notable import NotableObject
from space_map_data.export.wikidata import WikidataEntityCache
from space_map_data.models.feature import Feature, feature_id_order

# Members shown in a notable strip before the paginated list takes over.
NOTABLE_FEATURES = 20


def feature_sitelinks(feature: Feature, wikidata_entities: WikidataEntityCache) -> int:
    wd = feature_item(feature, wikidata_entities)
    return len(wd["sitelinks"]) if wd else 0


def _holders(
    feature: Feature,
    by_id: Mapping[str, Feature],
    wikidata_entities: WikidataEntityCache,
) -> tuple[Names, ...]:
    """The names of the feature's parent, of that one's parent, and so on."""
    out = []
    while parent_id := feature.parent_feature_id:
        feature = by_id[parent_id]
        out.append(feature_names(feature, wikidata_entities))
    return tuple(out)


def rank_notable_features(
    features: list[tuple[int, Feature]],
    wikidata_entities: WikidataEntityCache,
    by_id: Mapping[str, Feature] | None = None,
    limit: int = NOTABLE_FEATURES,
) -> list[NotableObject]:
    """Top features from ``(sitelinks, feature)`` pairs, most prominent first.

    Launch sites go by their launches: the Wikidata item of one can be that of
    the province it is in. Any other feature has none, and goes by its own
    sitelink count (Tycho over a bigger but anonymous crater), then the
    diameter. The search sorts a member list by the same keys.

    ``by_id`` has the parents of a feature that a group page stands in for:
    its row names them, because the page has the name of the range.
    """
    sitelinks = {f.feature_id: count for count, f in features}
    ranked = sorted(
        (f for _, f in features),
        key=lambda f: (
            -(f.launches or 0),
            -sitelinks[f.feature_id],
            -(f.diameter or 0.0),
            feature_id_order(f.feature_id),
        ),
    )
    return [
        NotableObject(
            object_id=f.object_id or "",
            wikidata_qid=f.page_qid,
            names=feature_names(f, wikidata_entities),
            diameter_km=f.diameter or None,
            first_obs=f.approval_date.isoformat() if f.approval_date else None,
            feature_id=f.public_id,
            group_slug=f.group_slug,
            holders=_holders(f, by_id or {}, wikidata_entities) if f.group_slug else (),
            sitelinks_count=sitelinks[f.feature_id] or None,
        )
        for f in ranked[:limit]
    ]
