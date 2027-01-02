"""Unified catalog search index.

A single Meili index over every searchable entity — objects, surface features,
group/collection pages and exoplanets — discriminated by the root ``kind``
field. Shared fields (name, descriptions, thumbnail, diameter_km, sitelinks_count, classes,
constellation, distance_ly) live at the document root; per-kind fields nest under ``object`` / ``feature`` /
``group`` (see base.py for the primary-key scheme).

``classes`` is what the class filter reads: a document's type and the star,
galaxy (``galaxy-*`` families and ``cat-galaxies``), nebula (``nebula-*``
families and ``cat-nebulae``), planet and system pages it is on, and the
``class-*`` kind of a star cluster or a group of galaxies. The planets of
the Solar System and of other stars, two kinds of document, are then one class,
and any two classes OR in one facet. ``star_count``, ``planet_count`` and
``moon_count`` are each on one kind of system only.

Cross-kind ranking leans on ``sitelinks_count`` (Wikidata prominence) as the
sole tiebreaker after relevance, so the planet Earth outranks earth-related
groups without a blanket "objects first" rule.
"""

from collections.abc import Iterator
from itertools import chain
from pathlib import Path
from typing import Any

from space_map_data.constants.providers import LANGUAGES

from .base import Index
from .extrasolar import build_extrasolar_documents
from .features import build_feature_documents
from .groups import build_group_documents


def _catalog_settings() -> dict[str, Any]:
    name_fields = ["name"] + [f"name_{lang}" for lang in LANGUAGES]
    alias_fields = [
        f"{kind}.aliases_{lang}"
        for lang in LANGUAGES
        for kind in ("object", "planet", "feature")
    ]
    description_fields = [f"description_{lang}" for lang in LANGUAGES]
    return {
        # Order matters — earlier attributes outrank later ones via the
        # "attribute" rule: name > aliases/designations > description,
        # with the group slug last as a URL-form fallback ("starlink").
        "searchableAttributes": (
            name_fields
            + alias_fields
            + ["object.designations", "planet.designation", "planet.aliases"]
            + description_fields
            + ["group.slug"]
        ),
        "filterableAttributes": [
            "kind",
            "classes",
            "object.id",
            "object.type",
            "object.parent_id",
            "object.moon_host",
            "object.moon_class",
            "object.iau_named",
            "object.groups",
            "object.neo",
            "object.pha",
            "object.ops_status",
            "object.launch_vehicle",
            "object.render_quality",
            "object.drawable",
            "object.magnitude",
            "object.inception",
            "object.extrasolar",
            "object.system_id",
            "planet.host_id",
            "planet.system_id",
            "planet.class",
            "planet.status",
            "planet.discovery_method",
            "planet.discovery_year",
            "group.type",
            "group.types",
            "group.applies_to",
            "group.member_count",
            "group.orbit_classes",
            "feature.body_id",
            "feature.type",
            "feature.named",
            "feature.quad",
            "diameter_km",
            "star_count",
            "planet_count",
            "moon_count",
            "constellation",
            "distance_ly",
        ],
        "sortableAttributes": [
            "sitelinks_count",
            "diameter_km",
            "name",
            "object.magnitude",
            "object.inception",
            "group.member_count",
            "feature.launches",
            "planet.number",
            "planet.discovery_year",
        ],
        "localizedAttributes": [
            {
                "locales": [lang],
                "attributePatterns": [
                    f"name_{lang}",
                    f"object.aliases_{lang}",
                    f"planet.aliases_{lang}",
                    f"feature.aliases_{lang}",
                    f"description_{lang}",
                ],
            }
            for lang in LANGUAGES
        ],
        # Relevance first; Wikidata prominence breaks ties across kinds, so a
        # prominent body wins over a niche group without a hard kind rule.
        "rankingRules": [
            "words",
            "typo",
            "proximity",
            "attribute",
            "sort",
            "exactness",
            "sitelinks_count:desc",
        ],
        # `object.groups` carries hundreds of slugs (constellations/operators);
        # the default cap of 100 would truncate facet distributions.
        "faceting": {"maxValuesPerFacet": 1000},
    }


class CatalogIndex(Index):
    def build_documents(
        self, export_dir: Path, extrasolar_dir: Path
    ) -> Iterator[dict[str, Any]]:
        # The features come before the groups, which read what they leave here.
        of_groups: dict[str, dict[str, Any]] = {}
        return chain(
            build_extrasolar_documents(extrasolar_dir, export_dir),
            build_feature_documents(export_dir, of_groups),
            build_group_documents(export_dir, of_groups),
        )


CATALOG_INDEX = CatalogIndex(
    uid="catalog",
    primary_key="id",
    settings=_catalog_settings(),
)
