"""Object-groups search index.

Source files:

    v1/groups/__global__/{bucket}.json.gz   — slug + type + member_count
    v1/groups/{lang}/{bucket}.json.gz       — per-language name/description

One document per group, all language variants on the same document. The
index is small (~hundreds of constellations), so we slurp every bundle.

`group.types` is what the Collections filter reads: the type, and for a
satellite constellation whether it is a fleet or a breakup cloud, since the
browse tree puts the two under Satellites and Space Debris. `group.parents`
holds the families above a family, which are the rows of its filter tree. The
Planetary Systems page lists the Solar System by its page, so `classes` of that
document files it there, and it has the `planet_count` of a planetary system.
"""

import gzip
import json
import logging
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

from space_map_data.constants.categories import (
    DEBRIS_SLUG,
    PLANETARY_SYSTEMS_SLUG,
    PLANETS_SLUG,
    SOLAR_SYSTEM_SLUG,
)
from space_map_data.constants.providers import BASE_LOCALE, LANGUAGES
from space_map_data.constants.stars.cultures import SKY_CULTURE_SLUG_PREFIX
from space_map_data.export.groups.registry import GroupType
from space_map_data.export.images import pick_thumbnail
from space_map_data.export.objects.stars import has_description

from .base import group_pk

logger = logging.getLogger(__name__)


def _load_bundles(
    groups_dir: Path,
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, dict[str, Any]]]]:
    """Return ``(global_by_slug, localized_by_lang_by_slug)`` from the export."""
    global_dir = groups_dir / "__global__"
    global_by_slug: dict[str, dict[str, Any]] = {}
    if global_dir.exists():
        for bundle in sorted(global_dir.glob("*.json.gz")):
            global_by_slug.update(json.loads(gzip.decompress(bundle.read_bytes())))

    localized: dict[str, dict[str, dict[str, Any]]] = {}
    for lang in LANGUAGES:
        lang_dir = groups_dir / lang
        merged: dict[str, dict[str, Any]] = {}
        if lang_dir.exists():
            for bundle in sorted(lang_dir.glob("*.json.gz")):
                merged.update(json.loads(gzip.decompress(bundle.read_bytes())))
        localized[lang] = merged
    return global_by_slug, localized


_NEED_A_BLURB = frozenset({GroupType.SKY_CONSTELLATION})

FLEET = "fleet"
BREAKUP_CLOUD = "breakup_cloud"


def _types(group: dict[str, Any]) -> list[str]:
    if group["type"] != GroupType.CONSTELLATION:
        return [group["type"]]
    breakup = group.get("parent_category") == DEBRIS_SLUG
    return [group["type"], BREAKUP_CLOUD if breakup else FLEET]


def build_group_documents(
    export_dir: Path, features: Mapping[str, dict[str, Any]]
) -> Iterator[dict[str, Any]]:
    """``features`` has the surface feature that a group is the page of, by slug,
    so that a list of features finds the group."""
    groups_dir = export_dir / "v1" / "groups"
    if not groups_dir.exists():
        logger.warning("No group bundles at %s — nothing to index", groups_dir)
        return

    global_by_slug, localized = _load_bundles(groups_dir)
    logger.info("Indexing %d groups", len(global_by_slug))

    for slug, g in global_by_slug.items():
        # A blurb says that readers care for a constellation, as for a star. A
        # culture is a category: it is worth finding as it is.
        if g["type"] in _NEED_A_BLURB and not has_description(
            localized.get(BASE_LOCALE, {}).get(slug)
        ):
            continue
        # A constellation key has no URL: its document opens its home figure.
        home = g.get("home_figure")
        if g["type"] in _NEED_A_BLURB and home is None:
            continue
        # Canonical name = English wikidata label, falling back to slug so
        # the doc is always renderable.
        canonical = (localized.get("en", {}).get(slug, {}) or {}).get("name") or slug
        doc: dict[str, Any] = {
            "id": group_pk(slug),
            "kind": "group",
            "name": canonical,
            # Group-specific fields nest under `group`; the natural slug rides
            # along for frontend routing.
            "group": {
                "slug": slug,
                **(
                    {
                        "culture": f"{SKY_CULTURE_SLUG_PREFIX}{home['culture']}",
                        "figure": home["figure"],
                    }
                    if home
                    else {}
                ),
                "type": g["type"],
                "types": _types(g),
                "applies_to": g["applies_to"],
                # What the page lists: of a rocket, its payloads.
                "member_count": g.get("payload_page_count") or g.get("member_count", 0),
            },
        }
        if feature := features.get(slug):
            doc["feature"] = feature
        # Constellations list among their orbit zone's members (zone member query
        # ORs this against object.groups).
        if g.get("orbit_classes"):
            doc["group"]["orbit_classes"] = g["orbit_classes"]
        if g.get("parent_families"):
            doc["group"]["parents"] = g["parent_families"]
        if slug == SOLAR_SYSTEM_SLUG:
            doc["classes"] = [PLANETARY_SYSTEMS_SLUG]
            doc["planet_count"] = global_by_slug[PLANETS_SLUG]["solar_member_count"]
        # Prominence ranking key — groups don't carry sitelinks_count yet
        # (they have a wikidata_qid for a future backfill); root when present.
        if g.get("sitelinks_count"):
            doc["sitelinks_count"] = g["sitelinks_count"]
        thumb = pick_thumbnail(g.get("images"))
        if thumb:
            doc["thumbnail"] = thumb
        for lang in LANGUAGES:
            entry = localized[lang].get(slug)
            if not entry:
                continue
            name = entry.get("name")
            if name:
                doc[f"name_{lang}"] = name
            description = entry.get("description")
            if description:
                doc[f"description_{lang}"] = description
        yield doc
