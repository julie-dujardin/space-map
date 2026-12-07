"""Galaxy family (``galaxy-``) group pages, and the Galaxies category page.

One page per family of ``constants/galaxies/families.py`` with a Wikidata
item. A row kind has no page. The extrasolar export tags the galaxies
(``extrasolar/galaxies/kinds.py``), so the counts and the galaxies that a page
lists come from its served files, as for the star families. A page lists the
galaxies with a Wikipedia article first, then the brightest other galaxies of
the family, which the extrasolar export picks.

The Galaxies category page is above every family without a parent. It counts
every galaxy and lists the galaxies with an article.
"""

import json
import logging
from collections import defaultdict
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path

from space_map_data.constants.categories import GALAXIES_SLUG
from space_map_data.constants.galaxies.families import (
    FAMILY_SLUG_PREFIX,
    GALAXY_FAMILY_PAGES,
    PARENTS,
)
from space_map_data.export.extrasolar import census, skycultures
from space_map_data.export.extrasolar.build import (
    GALAXY_FAMILIES_FILE,
    families_file,
    served,
)
from space_map_data.export.extrasolar.reader import ExportReader
from space_map_data.export.extrasolar.tiles import LISTED_GALAXIES
from space_map_data.export.groups.family_pages import (
    FamilyGroups,
    FamilyPages,
    served_metadata,
    sitelink_rank,
)
from space_map_data.export.groups.stats import GroupExtraStats
from space_map_data.export.names import Names, ObjectNames
from space_map_data.export.notable import NotableObject
from space_map_data.export.objects.stars import GALAXY_TYPE, PREFIX, StarObject
from space_map_data.extrasolar.tables import METADATA, REDSHIFT
from space_map_data.utils.content_stamp import content_stamp
from space_map_data.utils.paths import TILES_DIR

logger = logging.getLogger(__name__)

PAGES = FamilyPages(
    FAMILY_SLUG_PREFIX,
    PARENTS,
    "published_galaxy_count",
    "estimated_galaxy_count",
    root=GALAXIES_SLUG,
)


def galaxy_pages(families: Iterable[str]) -> list[str]:
    """The pages that a galaxy of `families` is on. A row kind has no page.
    The parents of a row kind are in the mask too, so the galaxy is on their
    pages."""
    return PAGES.pages_of(f for f in families if f in GALAXY_FAMILY_PAGES)


def _distribution(metadata: dict) -> str:
    """The tier of the pages. They show Metadata masks that come from Redshift
    values, so they take the stricter tier of the two tables."""
    tables = metadata["tables"]
    return skycultures.combined(
        tables[METADATA.slug]["distribution"], tables[REDSHIFT.slug]["distribution"]
    )


def _galaxy_count(metadata: dict) -> int:
    """The served galaxies. The census has no entry for a kind with no object."""
    return metadata["objects"].get(census.GALAXY, {"count": 0})["count"]


def listed_galaxy_families(metadata: dict, root: Path) -> list[dict]:
    """The `galaxy_families` of the served export's `metadata`; an export
    from before the galaxy families lacks them."""
    if "galaxy_families" not in metadata:
        raise FileNotFoundError(
            f"{root / 'metadata.json'} has no galaxy_families: run"
            " `space-map-export --only extrasolar` before the full export"
        )
    return metadata["galaxy_families"]


def served_galaxy_families_stamp(extrasolar_dir: Path = TILES_DIR) -> dict | None:
    """The family counts, the galaxy count, a stamp of the family lists, the
    tier and the Metadata token of the served extrasolar export, None with no
    export served. The pages read the families of their galaxies from the
    Metadata tiles."""
    # Under the lock, so both files come from one export.
    with served(extrasolar_dir):
        metadata = served_metadata(extrasolar_dir)
        if metadata is None:
            return None
        root = extrasolar_dir / "v1" / "x"
        return {
            "families": listed_galaxy_families(metadata, root),
            "galaxies": _galaxy_count(metadata),
            "lists": content_stamp(families_file(root, GALAXY_FAMILIES_FILE)),
            "distribution": _distribution(metadata),
            "metadata": metadata["tables"][METADATA.slug]["token"],
        }


def build_galaxy_family_groups(
    star_objects: list[StarObject],
    names: ObjectNames,
    extrasolar_dir: Path = TILES_DIR,
) -> FamilyGroups:
    """Counts, child families and listed galaxies of every galaxy- page and
    of the Galaxies page. The galaxies of `star_objects` are the galaxies
    with an entry.

    With no extrasolar export served, the pages have their text only.
    """
    out = FamilyGroups()
    root = extrasolar_dir / "v1" / "x"
    with served(extrasolar_dir):
        if not (root / "metadata.json").exists():
            logger.warning(
                "Galaxy family pages without galaxies: no export at %s", root
            )
            return out
        reader = ExportReader(root)
        listed = listed_galaxy_families(reader.metadata, root)
        galaxies = {g.id: g for g in star_objects if g.object_type == GALAXY_TYPE}
        out.notable_members = _notable_galaxies(
            reader, [entry["slug"] for entry in listed], galaxies, names
        )
        _add_brightest(reader, out.notable_members, galaxies, names)
        out.notable_members = {
            slug: members for slug, members in out.notable_members.items() if members
        }
        galaxy_count = _galaxy_count(reader.metadata)
        distribution = _distribution(reader.metadata)

    PAGES.count(
        out,
        (
            (entry["slug"], entry["published"], entry["estimated"])
            for entry in listed
            if entry["page"]
        ),
    )
    out.member_counts[GALAXIES_SLUG] = galaxy_count
    out.extra_stats[GALAXIES_SLUG] = GroupExtraStats()
    for stats in out.extra_stats.values():
        stats.distribution = distribution
    logger.info(
        "Galaxy family pages: %d families, %d with galaxies, %d with listed galaxies",
        len(GALAXY_FAMILY_PAGES),
        sum(1 for slug, n in out.member_counts.items() if n and slug != GALAXIES_SLUG),
        sum(1 for slug in out.notable_members if slug != GALAXIES_SLUG),
    )
    return out


def _member(galaxy: StarObject, names: ObjectNames, sitelinks: int) -> NotableObject:
    return NotableObject(
        object_id=galaxy.obj_id,
        wikidata_qid=galaxy.qid,
        names=names.star(galaxy),
        diameter_km=None,
        first_obs=None,
        extrasolar=True,
        sitelinks_count=sitelinks,
    )


def _notable_galaxies(
    reader: ExportReader,
    bits: list[str],
    galaxies: dict[int, StarObject],
    names: ObjectNames,
) -> dict[str, list[NotableObject]]:
    """The served galaxies with a Wikipedia article on each page, most
    sitelinks first: on the Galaxies page, and on the page of each of their
    published families. A page lists what catalogues say."""
    linked = {id_: g for id_, g in galaxies.items() if g.qid}
    rows = reader.rows(METADATA.slug, sorted(linked), ["galaxy_families"])
    if missing := len(linked) - len(rows):
        logger.info(
            "Galaxy family pages: %d galaxies with an item are not served", missing
        )
    rank = partial(sitelink_rank, names.entities)
    with ThreadPoolExecutor(8) as pool:
        ranks = dict(zip(rows, pool.map(rank, [linked[id_].qid for id_ in rows])))
    ranked = sorted(
        (
            (sitelinks, linked[id_])
            for id_, (sitelinks, article) in ranks.items()
            if article
        ),
        key=lambda each: (-each[0], each[1].obj_id),
    )
    pages = [
        (bit, PAGES.slug(f)) for bit, f in enumerate(bits) if f in GALAXY_FAMILY_PAGES
    ]
    out: dict[str, list[NotableObject]] = defaultdict(list)
    for sitelinks, galaxy in ranked:
        mask = rows[galaxy.id]["galaxy_families"]
        lists = [
            members
            for slug in (
                GALAXIES_SLUG,
                *(slug for bit, slug in pages if mask >> bit & 1),
            )
            if len(members := out[slug]) < LISTED_GALAXIES
        ]
        # Names read the item into the shared LRU, so only a listed galaxy gets them.
        if lists:
            member = _member(galaxy, names, sitelinks)
            for members in lists:
                members.append(member)
    return out


def _add_brightest(
    reader: ExportReader,
    out: dict[str, list[NotableObject]],
    galaxies: dict[int, StarObject],
    names: ObjectNames,
) -> None:
    """Fill each family list up to LISTED_GALAXIES with the brightest galaxies
    of its family in GALAXY_FAMILIES_FILE that it does not list yet. A galaxy
    with no entry takes the name of its Metadata row, as its own page does."""
    path = families_file(reader.root, GALAXY_FAMILIES_FILE)
    brightest = json.loads(path.read_text())["brightest"]
    published = {
        entry["slug"]: entry["published"]
        for entry in reader.metadata["galaxy_families"]
    }
    added = 0
    short = []
    for family, listed in brightest.items():
        members = out.setdefault(PAGES.slug(family), [])
        known = {member.object_id for member in members}
        for galaxy in listed:
            if len(members) >= LISTED_GALAXIES:
                break
            object_id = f"{PREFIX}{galaxy['id']}"
            if object_id in known:
                continue
            found = galaxies.get(galaxy["id"])
            members.append(
                NotableObject(
                    object_id=object_id,
                    wikidata_qid=found.qid if found else None,
                    names=(
                        names.star(found)
                        if found
                        else Names(galaxy["name"] or str(galaxy["id"]))
                    ),
                    diameter_km=None,
                    first_obs=None,
                    extrasolar=True,
                )
            )
            added += 1
        wanted = min(LISTED_GALAXIES, published[family])
        if len(members) < wanted:
            short.append(f"{family} {len(members)}/{wanted}")
    logger.info("Galaxy family pages: %d of the brightest galaxies added", added)
    # The export lists every published galaxy of a family, those with no
    # magnitude last. So a short list means that the two files disagree.
    if short:
        logger.warning(
            "Galaxy family pages short of their family: %s", ", ".join(short)
        )
