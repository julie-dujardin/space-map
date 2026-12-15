"""Nebula family (``nebula-``) group pages, and the Nebulae category page.

One page per family of ``constants/nebulae/families.py``. The extrasolar
export tags the nebulae in their Extended rows and counts each family, so a
page tells what the site serves. A page shows its member count and lists the
nebulae with a Wikipedia article, most sitelinks first.

The Nebulae category page is above every family without a parent. It counts
every nebula.
"""

import logging
from pathlib import Path

from space_map_data.constants.categories import NEBULAE_SLUG
from space_map_data.constants.nebulae.families import FAMILY_SLUG_PREFIX, PARENTS
from space_map_data.export.extrasolar import census
from space_map_data.export.extrasolar.build import served
from space_map_data.export.extrasolar.nebulae import FAMILY_MASKS
from space_map_data.export.extrasolar.reader import ExportReader
from space_map_data.export.extrasolar.tiles import LISTED_STARS
from space_map_data.export.groups.family_pages import (
    FamilyGroups,
    FamilyPages,
    ranked_members,
    served_metadata,
)
from space_map_data.export.groups.stats import GroupExtraStats
from space_map_data.export.names import ObjectNames
from space_map_data.export.objects.stars import NEBULA_TYPE, StarObject
from space_map_data.extrasolar.tables import EXTENDED, METADATA
from space_map_data.skycultures.licences import combined
from space_map_data.utils.paths import TILES_DIR

logger = logging.getLogger(__name__)

PAGES = FamilyPages(FAMILY_SLUG_PREFIX, PARENTS, root=NEBULAE_SLUG)


def nebula_pages(mask: int, listed: list[dict]) -> list[str]:
    """The pages that a nebula of the Extended family `mask` is on: bit n is
    the family of `listed[n]`, an entry of `listed_nebula_families`."""
    return PAGES.pages_of(
        entry["slug"] for bit, entry in enumerate(listed) if mask >> bit & 1
    )


def _distribution(metadata: dict) -> str:
    """The tier of the pages. Their masks come from the Metadata class and
    the Extended morphology, so they take the stricter tier of the two."""
    tables = metadata["tables"]
    return combined(
        tables[METADATA.slug]["distribution"], tables[EXTENDED.slug]["distribution"]
    )


def _nebula_count(metadata: dict) -> int:
    """The served nebulae. The census has no entry for a kind with no object."""
    return metadata["objects"].get(census.NEBULA, {"count": 0})["count"]


def listed_nebula_families(metadata: dict, root: Path) -> list[dict]:
    """The `nebula_families` of the served export's `metadata`; an export
    from before the nebula families lacks them."""
    if "nebula_families" not in metadata:
        raise FileNotFoundError(
            f"{root / 'metadata.json'} has no nebula_families: run"
            " `space-map-export --only extrasolar` before the full export"
        )
    return metadata["nebula_families"]


def served_nebula_families_stamp(extrasolar_dir: Path = TILES_DIR) -> dict | None:
    """The family counts, the nebula count, the tier and the Extended token
    of the served extrasolar export, None with no export served. The pages
    read the families of their nebulae from the Extended tiles."""
    with served(extrasolar_dir):
        metadata = served_metadata(extrasolar_dir)
        if metadata is None:
            return None
        return {
            "families": listed_nebula_families(metadata, extrasolar_dir / "v1" / "x"),
            "nebulae": _nebula_count(metadata),
            "distribution": _distribution(metadata),
            "extended": metadata["tables"][EXTENDED.slug]["token"],
        }


def build_nebula_family_groups(
    star_objects: list[StarObject],
    names: ObjectNames,
    extrasolar_dir: Path = TILES_DIR,
) -> FamilyGroups:
    """Counts, child families and listed nebulae of every nebula- page and of
    the Nebulae page. The nebulae of `star_objects` are the nebulae with an
    entry.

    With no extrasolar export served, the pages have their text only.
    """
    out = FamilyGroups()
    root = extrasolar_dir / "v1" / "x"
    with served(extrasolar_dir):
        if not (root / "metadata.json").exists():
            logger.warning("Nebula family pages without nebulae: no export at %s", root)
            return out
        reader = ExportReader(root)
        listed = listed_nebula_families(reader.metadata, root)
        linked = {
            entry.id: entry
            for entry in star_objects
            if entry.object_type == NEBULA_TYPE and entry.qid
        }
        rows = reader.rows(EXTENDED.slug, sorted(linked), [FAMILY_MASKS.name])
        out.notable_members = ranked_members(
            {
                id_: nebula_pages(row[FAMILY_MASKS.name] or 0, listed)
                for id_, row in rows.items()
            },
            linked,
            names,
            LISTED_STARS,
        )
        nebula_count = _nebula_count(reader.metadata)
        distribution = _distribution(reader.metadata)

    PAGES.count(
        out,
        ((entry["slug"], entry["published"], entry["estimated"]) for entry in listed),
    )
    out.member_counts[NEBULAE_SLUG] = nebula_count
    out.extra_stats[NEBULAE_SLUG] = GroupExtraStats()
    for stats in out.extra_stats.values():
        stats.distribution = distribution
    logger.info(
        "Nebula family pages: %d with nebulae, %d with listed nebulae",
        sum(1 for slug, n in out.member_counts.items() if n and slug != NEBULAE_SLUG),
        sum(1 for slug in out.notable_members if slug != NEBULAE_SLUG),
    )
    return out
