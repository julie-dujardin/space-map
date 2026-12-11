"""Star family (``star-``) group pages, and the Stars category page.

One page per family of ``constants/stars/families.py``. The extrasolar export
tags the stars, so the counts and the stars that a page lists come from its
served files, as the planets of the sitemap do: a page then tells what the
site serves. A page lists the stars with a Wikipedia article first, then the
brightest other stars of the family, which the extrasolar export picks.

The Stars category page stands for the root family. It counts every star, but
no node of a star system, and the classified ones are those of the root
family. Its diagram plots a random sample of the stars.

The root of the compact objects has a page of its own, below the Astronomical
Objects category. Each page of that tree lists every family below it, also
one with no members: the tree is the classification, not what the catalogues
hold today.
"""

import gzip
import json
import logging
import random
from collections import defaultdict
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path

import numpy as np
import orjson

from space_map_data.constants.categories import STARS_SLUG
from space_map_data.constants.stars.families import (
    COMPACT_ROOT,
    FAMILIES,
    FAMILY_SLUG_PREFIX,
    MASK_COLUMNS,
    PARENTS,
    ROOT_FAMILY,
    SUN_ABSOLUTE_G,
    SUN_BP_RP,
    SUN_SPECTRAL_TYPE,
    TREES,
)
from space_map_data.export.extrasolar.build import DISTRIBUTION, families_file, served
from space_map_data.export.extrasolar.container import Container
from space_map_data.export.extrasolar.radius import FLAME, FLAME_SPEC, GSPPHOT
from space_map_data.export.extrasolar.reader import ExportReader
from space_map_data.export.extrasolar.tiles import LISTED_STARS
from space_map_data.export.groups.family_pages import (
    FamilyGroups,
    FamilyPages,
    object_sitelink_rank,
    served_metadata,
    sitelink_rank,
)
from space_map_data.export.groups.star_lineup import RADIUS_COLUMNS, add_lineup_fields
from space_map_data.export.groups.stats import GroupExtraStats
from space_map_data.export.names import HELD_NAMES, Names, ObjectNames, held_names
from space_map_data.export.notable import NotableObject
from space_map_data.export.objects.stars import PREFIX, TYPE, StarObject
from space_map_data.extrasolar.families import of_spectral_type
from space_map_data.extrasolar.ids import table_of
from space_map_data.extrasolar.measured_radius import MEASURED_SOURCES
from space_map_data.extrasolar.sources.literature import RELATION
from space_map_data.extrasolar.systems.assemble import HELD
from space_map_data.extrasolar.tables import (
    METADATA,
    POINT_SOURCE,
    PULSAR_TIMING,
    SYSTEM,
    SYSTEM_TABLE,
)
from space_map_data.utils.content_stamp import content_stamp
from space_map_data.utils.paths import TILES_DIR

logger = logging.getLogger(__name__)

PAGES = FamilyPages(
    FAMILY_SLUG_PREFIX,
    {
        COMPACT_ROOT: (),
        **{f: parents for f, parents in PARENTS.items() if parents != (ROOT_FAMILY,)},
    },
    "published_star_count",
    "estimated_star_count",
    root=STARS_SLUG,
)


PLOT_FILE = "__star_plot__.json.gz"
# A tile holds about 400 stars of a part of the sky that the export sizes by
# star count, so random tiles are a random sample of the stars.
PLOT_TILES = 60
PLOT_SEED = 1
PLOT_DIGITS = 3
# The stage of a plotted star: the first of these that it has.
PLOT_STAGES = ("white-dwarf", "supergiant", "giant", "subgiant", "main-sequence")
# The root family of the tree of each family.
TREE_OF: dict[str, str] = {
    family: root for root, tree in TREES.items() for family in tree
}
# The published and the estimated mask columns of a tree.
SUFFIXES = ("", "_estimated")
# A card quotes a star's Metadata radius when that value is precise: a
# measurement, a planet catalogue's radius whose error is within
# CARD_PRECISION of it, or a FLAME radius or a relation estimate whose bounds
# are. A radius with no error is not precise. A GSP-Phot radius is never
# precise. Alone, it gave CM Vel 1416 ± 1 R☉ at log g −0.5, which no
# measurement backs.
RADIUS_BOUNDS = {
    FLAME: ("radius_flame_lower", "radius_flame_upper"),
    FLAME_SPEC: ("radius_flame_spec_lower", "radius_flame_spec_upper"),
    RELATION: ("radius_relation_lower", "radius_relation_upper"),
}
# As on the planet cards: a card shows no uncertainty.
CARD_PRECISION = 0.1


def served_families(metadata: dict) -> list[dict]:
    """The family entries of a served metadata.json, each with the Metadata
    `column` of its mask and its `bit` there."""
    return [
        {**entry, "column": column, "bit": bit}
        for column in MASK_COLUMNS.values()
        for bit, entry in enumerate(metadata[column])
    ]


def _has(row: dict, family: dict, suffix: str = "") -> bool:
    """Whether a Metadata `row` has the bit of a `served_families` entry in
    its mask column with `suffix`."""
    return bool(row[family["column"] + suffix] >> family["bit"] & 1)


def _compact_children(member_counts: dict[str, int]) -> dict[str, list[str]]:
    """The child families of each page of the compact tree, also those with
    no members, most members first."""
    children: dict[str, list[str]] = defaultdict(list)
    for family in TREES[COMPACT_ROOT]:
        for parent in PARENTS.get(family, ()):
            children[PAGES.slug(parent)].append(PAGES.slug(family))
    return {
        slug: sorted(kids, key=lambda kid: (-member_counts.get(kid, 0), kid))
        for slug, kids in children.items()
    }


def star_pages(families: Iterable[str]) -> list[str]:
    """The pages that a star of `families` is on. The root family has no page.
    The Stars page holds a star with no family or with a family of the
    classification tree."""
    named = [family for family in families if family != ROOT_FAMILY]
    pages = PAGES.pages_of(named)
    if named and all(TREE_OF[family] != ROOT_FAMILY for family in named):
        pages.remove(STARS_SLUG)
    return pages


@dataclass
class StarGroups(FamilyGroups):
    """The family pages and the Stars page."""

    # The names of the star that the stat card names, by object id.
    card_names: dict[str, Names] = field(default_factory=dict)
    # Columns of PLOT_FILE.
    plot: dict | None = None


def served_families_stamp(extrasolar_dir: Path = TILES_DIR) -> dict | None:
    """The family counts, the star count, a stamp of the family lists and the
    Metadata, Point source and System tokens of the served extrasolar export,
    None with no export served. The pages read the counts and the lists, the
    families and radii of their stars from the Metadata tiles, the diagram and
    the colours from the Point source tiles, and the held stars' values from
    the System tiles."""
    # Under the lock, so both files come from one export.
    with served(extrasolar_dir):
        metadata = served_metadata(extrasolar_dir)
        if metadata is None:
            return None
        return {
            "families": served_families(metadata),
            "stars": metadata["objects"]["star"]["count"],
            "lists": content_stamp(families_file(extrasolar_dir / "v1" / "x")),
            "metadata": metadata["tables"]["metadata"]["token"],
            "point_source": metadata["tables"][POINT_SOURCE.slug]["token"],
            "system": metadata["tables"][SYSTEM.slug]["token"],
        }


def build_star_family_groups(
    star_objects: list[StarObject],
    names: ObjectNames,
    extrasolar_dir: Path = TILES_DIR,
    sun: NotableObject | None = None,
) -> StarGroups:
    """Counts, child families and listed stars of every star- page and of the
    Stars page.

    With no extrasolar export served, the pages have their text only. The
    Sun is in no catalogue of that export, so `sun` adds it to the families
    of its spectral type.
    """
    out = StarGroups()
    sun_families = set(of_spectral_type(SUN_SPECTRAL_TYPE)) if sun else set()
    root = extrasolar_dir / "v1" / "x"
    with served(extrasolar_dir):
        if not (root / "metadata.json").exists():
            logger.warning("Star family pages without stars: no export at %s", root)
            out.children = _compact_children({})
            return out
        reader = ExportReader(root)
        listed = served_families(reader.metadata)
        star_count = reader.metadata["objects"]["star"]["count"]
        out.notable_members = _notable_stars(reader, listed, star_objects, names, sun)
        add_lineup_fields(reader, out.notable_members)
        largest = _largest_star(reader, star_objects, names)
        out.plot = _plot(reader, out.notable_members.get(STARS_SLUG, []))

    counts = {
        entry["slug"]: (
            entry["published"] + (entry["slug"] in sun_families),
            entry["estimated"],
        )
        for entry in listed
    }
    root_published, root_estimated = counts.pop(ROOT_FAMILY)
    PAGES.count(out, ((family, *n) for family, n in counts.items()))
    out.children |= _compact_children(out.member_counts)
    out.member_counts[STARS_SLUG] = star_count + bool(sun)
    out.extra_stats[STARS_SLUG] = GroupExtraStats(
        published_star_count=root_published,
        estimated_star_count=root_estimated,
    )
    # The pages show Gaia values, so they take the tier of the extrasolar files.
    for stats in out.extra_stats.values():
        stats.distribution = DISTRIBUTION
    if largest is not None:
        card, page = largest
        out.extra_stats[STARS_SLUG].largest_star = card
        out.card_names[card["primary_id"]] = page
    logger.info(
        "Star family pages: %d families, %d with stars, %d with listed stars",
        len(FAMILIES),
        sum(1 for n in out.member_counts.values() if n),
        len(out.notable_members),
    )
    return out


def _card_radius(size: dict, error: float | None) -> float | None:
    """The radius of a star that a card can show, in R☉, from its Metadata
    `size` and the larger error of that value."""
    value, source = size["radius"], size["radius_source"]
    if value is None or source == GSPPHOT:
        return None
    if source in MEASURED_SOURCES:
        return value
    precise = error is not None and error <= CARD_PRECISION * value
    return value if precise else None


def _radius_errors(reader: ExportReader, sizes: dict[int, dict]) -> dict[int, float]:
    """The larger error of the Metadata radius of each star of `sizes` that a
    FLAME, a relation or a planet catalogue radius has: the bounds of FLAME or
    of the relation estimate, or the catalogue's error, on the Point source
    row, else on the held star's System row. A held star's FLAME or relation
    radius is that of the point it stands for, so the bounds are on that
    point's row. FLAME stands for either FLAME run."""
    wanted = [
        id_
        for id_, size in sizes.items()
        if size["radius"] is not None
        and size["radius_source"] not in (*MEASURED_SOURCES, GSPPHOT)
    ]
    columns = [c for bounds in RADIUS_BOUNDS.values() for c in bounds]
    points = reader.rows(POINT_SOURCE.slug, wanted, [*columns, "host_radius_error"])
    held = reader.rows(
        SYSTEM.slug, [i for i in wanted if i not in points], ["parent", "star"]
    )
    fitted = {
        id_: row["parent"]
        for id_, row in held.items()
        if sizes[id_]["radius_source"] in RADIUS_BOUNDS
    }
    fits = reader.rows(POINT_SOURCE.slug, sorted(set(fitted.values())), columns)
    out: dict[int, float] = {}
    for id_ in wanted:
        value, source = sizes[id_]["radius"], sizes[id_]["radius_source"]
        if id_ in points:
            row = points[id_]
        elif id_ in fitted:
            row = fits.get(fitted[id_], {})
        elif id_ in held:
            # The tiles serve a struct as a list of at most one item.
            row = held[id_]["star"][0]
        else:
            continue
        if source not in RADIUS_BOUNDS:
            error = row.get("host_radius_error")
        elif None not in (bounds := [row.get(c) for c in RADIUS_BOUNDS[source]]):
            error = max(bounds[1] - value, value - bounds[0])
        else:
            error = None
        if error is not None:
            out[id_] = error
    return out


def _largest_star(
    reader: ExportReader, star_objects: list[StarObject], names: ObjectNames
) -> tuple[dict, Names] | None:
    """The star with an entry and the largest radius that a card can show
    (`_card_radius`), as {primary_type, primary_id, name, radius_sun}, and the
    names of its page.

    The stars with an entry only: the tiles of every star are too many to read
    here, and an unknown star on the card would say little. A system is no
    star, so it has no radius."""
    entries = {star.id: star for star in star_objects if star.object_type == TYPE}
    sizes = reader.rows(METADATA.slug, sorted(entries), RADIUS_COLUMNS)
    errors = _radius_errors(reader, sizes)
    radii = {
        id_: radius
        for id_, size in sizes.items()
        if (radius := _card_radius(size, errors.get(id_)))
    }
    if not radii:
        return None
    best = max(radii, key=lambda id_: (radii[id_], id_))
    page = names.star(entries[best])
    return {
        "primary_type": "object",
        "primary_id": f"{PREFIX}{best}",
        "name": page.name,
        "radius_sun": _round(radii[best]),
    }, page


def _round(x: float) -> float:
    return float(f"{x:.{PLOT_DIGITS + 1}g}")


def _colour_and_magnitude(tile: Container) -> tuple[np.ndarray, np.ndarray]:
    """BP−RP and absolute G of each row of a Point source tile, NaN without
    a positive parallax or a colour. No extinction is removed: Gaia's
    estimate of it is missing for one star in eight."""

    def number(name: str) -> np.ndarray:
        return tile.column(name).to_numpy(zero_copy_only=False).astype(float)

    parallax = number("parallax")
    parallax[parallax <= 0] = np.nan
    return (
        number("phot_bp_mean_mag") - number("phot_rp_mean_mag"),
        number("phot_g_mean_mag") + 5 * np.log10(parallax / 100),
    )


def _plot(reader: ExportReader, listed: list[NotableObject]) -> dict:
    """Columns of a random sample of the stars: BP−RP, absolute G and an index
    into `stages`, null with none of them. `named` holds the listed stars with
    both values, and the Sun."""
    leaves = len(reader.split(POINT_SOURCE.slug).level)
    chosen = random.Random(PLOT_SEED).sample(range(leaves), min(PLOT_TILES, leaves))
    ids, colours, magnitudes = [], [], []
    for leaf in chosen:
        tile = reader.leaf(POINT_SOURCE.slug, leaf)
        colour, magnitude = _colour_and_magnitude(tile)
        at = np.flatnonzero(np.isfinite(colour) & np.isfinite(magnitude))
        ids.append(tile.numpy("id")[at])
        colours.append(colour[at])
        magnitudes.append(magnitude[at])
    star_ids = np.concatenate(ids).tolist()
    by_slug = {entry["slug"]: entry for entry in served_families(reader.metadata)}
    stages = [by_slug[stage] for stage in PLOT_STAGES]
    columns = {entry["column"] + suffix for entry in stages for suffix in SUFFIXES}
    rows = reader.rows(METADATA.slug, star_ids, sorted(columns))

    def stage(id_: int) -> int | None:
        row = rows.get(id_)
        return next(
            (
                n
                for n, entry in enumerate(stages)
                if row and any(_has(row, entry, suffix) for suffix in SUFFIXES)
            ),
            None,
        )

    named = [{"id": "naif-10", "bp_rp": SUN_BP_RP, "abs_g": SUN_ABSOLUTE_G}]
    found = [
        int(member.object_id.removeprefix(PREFIX))
        for member in listed
        if member.object_id.startswith(PREFIX)
    ]
    for id_, values in _listed_values(reader, found).items():
        named.append({"id": f"{PREFIX}{id_}", **values})
    return {
        "bp_rp": np.round(np.concatenate(colours), PLOT_DIGITS).tolist(),
        "abs_g": np.round(np.concatenate(magnitudes), PLOT_DIGITS).tolist(),
        "stage": [stage(id_) for id_ in star_ids],
        "stages": list(PLOT_STAGES),
        "named": named,
        "distribution": DISTRIBUTION,
    }


def _listed_values(reader: ExportReader, ids: list[int]) -> dict[int, dict]:
    """BP−RP and absolute G of each of `ids` that has both. Gaia saturates on
    the brightest stars, so many have none."""
    columns = ["parallax", "phot_g_mean_mag", "phot_bp_mean_mag", "phot_rp_mean_mag"]
    out = {}
    for id_, row in reader.rows(POINT_SOURCE.slug, ids, columns).items():
        if None in row.values() or row["parallax"] <= 0:
            continue
        out[id_] = {
            "bp_rp": round(
                row["phot_bp_mean_mag"] - row["phot_rp_mean_mag"], PLOT_DIGITS
            ),
            "abs_g": round(
                row["phot_g_mean_mag"] + 5 * np.log10(row["parallax"] / 100).item(),
                PLOT_DIGITS,
            ),
        }
    return out


def write_star_plot(out_dir: Path, plot: dict) -> None:
    """Write groups/__star_plot__.json.gz."""
    path = out_dir / "groups" / PLOT_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(gzip.compress(orjson.dumps(plot)))
    logger.info("Wrote the star plot: %d stars → %s", len(plot["stage"]), path.name)


def _notable_stars(
    reader: ExportReader,
    listed: list[dict],
    star_objects: list[StarObject],
    names: ObjectNames,
    sun: NotableObject | None,
) -> dict[str, list[NotableObject]]:
    """The stars that each family lists, and the best-known stars of the
    Stars page. A published family only: a page lists what catalogues say.

    The stars with a Wikipedia article and the Sun come first, most sitelinks
    first. A held compact object with no name of its own ranks as its
    system's article (`_held_compact`). The brightest other stars of the
    family fill the rest of the list (`_add_brightest`)."""
    wikidata_entities = names.entities
    entries = {star.id: star for star in star_objects}
    stars = {id_: star for id_, star in entries.items() if star.qid}
    columns = list(MASK_COLUMNS.values())
    rows = reader.rows(METADATA.slug, sorted(stars), [*columns, "mask"])
    if missing := len(stars) - len(rows):
        logger.info("Star family pages: %d stars with an entry are not served", missing)
    nodes = [
        id_
        for id_, row in rows.items()
        if table_of(id_) == SYSTEM_TABLE or (row["mask"] or 0) & (1 << SYSTEM_TABLE)
    ]
    held = _held_compact(reader, nodes, listed)
    tagged = {id_ for id_, row in rows.items() if any(row[c] for c in columns)}
    tagged.update(node for node, _ in held.values())
    rank = partial(sitelink_rank, wikidata_entities)
    with ThreadPoolExecutor(8) as pool:
        ranks = dict(zip(tagged, pool.map(rank, [stars[id_].qid for id_ in tagged])))

    def member(id_: int, sitelinks: int) -> NotableObject:
        return NotableObject(
            object_id=f"{PREFIX}{id_}",
            wikidata_qid=stars[id_].qid,
            names=names.star(stars[id_]),
            diameter_km=None,
            first_obs=None,
            extrasolar=True,
            sitelinks_count=sitelinks,
        )

    # A star gets its names only when a list takes it: the names read its
    # item into the shared LRU, and most tagged stars are in no list.
    ranked: list[tuple[int, set[str], str, Callable[[], NotableObject]]] = [
        (
            sitelinks,
            {entry["slug"] for entry in listed if _has(rows[id_], entry)},
            f"{PREFIX}{id_}",
            partial(member, id_, sitelinks),
        )
        for id_, (sitelinks, article) in ranks.items()
        if article
    ]
    articled = {
        id_: sitelinks for id_, (sitelinks, article) in ranks.items() if article
    }
    pulsars = [
        node
        for node, found in held.values()
        if node in articled and found["class"] == "pulsar"
    ]
    timing = (
        reader.rows(PULSAR_TIMING.slug, pulsars, ["pulsar_b_name", "pulsar_name"])
        if pulsars
        else {}
    )

    def compact_member(id_: str, cls: str, node: int) -> NotableObject:
        system = stars[node]
        history = timing.get(node, {})
        designation = history.get("pulsar_b_name") or history.get("pulsar_name")
        return NotableObject(
            object_id=id_,
            wikidata_qid=None,
            names=held_names(cls, names.star(system), designation),
            diameter_km=None,
            first_obs=None,
            extrasolar=True,
            sitelinks_count=articled[node],
            image_qid=system.qid,
        )

    for member_id, (node, found) in held.items():
        if node in articled:
            object_id = f"{PREFIX}{member_id}"
            families = {entry["slug"] for entry in listed if _has(found, entry)}
            make = partial(compact_member, object_id, found["class"], node)
            ranked.append((articled[node], families, object_id, make))
    if sun is not None:
        sitelinks, _ = object_sitelink_rank(wikidata_entities, sun.wikidata_qid)
        families = set(of_spectral_type(SUN_SPECTRAL_TYPE))
        listed_sun = replace(sun, sitelinks_count=sitelinks)
        ranked.append((sitelinks, families, sun.object_id, lambda: listed_sun))
    ranked.sort(key=lambda each: (-each[0], each[2]))
    out: dict[str, list[NotableObject]] = defaultdict(list)
    for _, has_families, _, make in ranked:
        found = None
        for family in (entry["slug"] for entry in listed):
            members = out[STARS_SLUG if family == ROOT_FAMILY else PAGES.slug(family)]
            if family in has_families and len(members) < LISTED_STARS:
                if found is None:
                    found = make()
                members.append(found)
    _add_brightest(reader, out, entries, names)
    return {slug: members for slug, members in out.items() if members}


def _held_compact(
    reader: ExportReader, nodes: list[int], listed: list[dict]
) -> dict[int, tuple[int, dict]]:
    """Unlabelled compact members can borrow their immediate system's name."""
    compact = [
        entry for entry in listed if entry["column"] == MASK_COLUMNS[COMPACT_ROOT]
    ]
    if not nodes or not compact:
        return {}
    systems = reader.rows(SYSTEM.slug, nodes, ["members"])
    node_of = {
        entry["id"]: node
        for node, row in systems.items()
        for entry in row["members"] or ()
        if entry["kind"] == HELD and entry["id"] is not None
    }
    if not node_of:
        return {}
    columns = [*MASK_COLUMNS.values(), "name", "class"]
    rows = reader.rows(METADATA.slug, sorted(node_of), columns)
    return {
        id_: (node_of[id_], row)
        for id_, row in rows.items()
        if row["name"] is None
        and row["class"] in HELD_NAMES
        and any(_has(row, entry) for entry in compact)
    }


def _add_brightest(
    reader: ExportReader,
    out: dict[str, list[NotableObject]],
    entries: dict[int, StarObject],
    names: ObjectNames,
) -> None:
    """Fill each list up to LISTED_STARS with the brightest stars of its
    family in FAMILIES_FILE that it does not list yet. A star with no entry
    takes the name of its Metadata row, as its own page does."""
    brightest = json.loads(families_file(reader.root).read_text())["brightest"]
    published = {
        entry["slug"]: entry["published"] for entry in served_families(reader.metadata)
    }
    added = 0
    short = []
    for family, stars in brightest.items():
        members = out[PAGES.slug(family)]
        known = {member.object_id for member in members}
        for star in stars:
            if len(members) >= LISTED_STARS:
                break
            object_id = f"{PREFIX}{star['id']}"
            if object_id in known:
                continue
            found = entries.get(star["id"])
            members.append(
                NotableObject(
                    object_id=object_id,
                    wikidata_qid=found.qid if found else None,
                    names=(
                        names.star(found)
                        if found
                        else Names(star["name"] or str(star["id"]))
                    ),
                    diameter_km=None,
                    first_obs=None,
                    extrasolar=True,
                )
            )
            added += 1
        wanted = min(LISTED_STARS, published[family])
        if len(members) < wanted:
            short.append(f"{family} {len(members)}/{wanted}")
    logger.info("Star family pages: %d of the brightest stars added", added)
    # The export fills each list, but leaves out held stars with no magnitude.
    # So a short list means that, or that the two files disagree.
    if short:
        logger.warning("Star family pages short of their family: %s", ", ".join(short))
