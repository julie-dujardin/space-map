"""A small registry with real Metadata, Point source, Binary orbit, System,
Redshift, Population, Galaxy group, Pulsar timing, X-ray binary, White-dwarf
fit, Extended and planets tables, written directly in the layout of
`extrasolar.registry`."""

import json
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow as pa

from space_map_data.extrasolar import ids, sky
from space_map_data.extrasolar.exoplanets.table import SCHEMA as PLANETS_TABLE
from space_map_data.extrasolar.registry import (
    ALIAS,
    IDS,
    LIVE,
    MERGES,
    MERGES_FILE,
    PLANETS,
    RETIRED,
    XIDS,
    ingest_name,
    sort_by_cell,
)
from space_map_data.extrasolar.sources.gaia import MAX_RUWE
from space_map_data.extrasolar.store import region_file
from space_map_data.extrasolar.tables import (
    ATNF_PSRCAT,
    BINARY_ORBIT,
    COSMICFLOWS_4_GROUPS,
    EXTENDED,
    EXTENDED_TABLE,
    GALAXY_CATALOGUE,
    GALAXY_GROUP,
    GALAXY_GROUP_TABLE,
    GALAXY_LITERATURE,
    LVDB,
    METADATA,
    POINT_SOURCE,
    POPULATION,
    POPULATION_TABLE,
    PULSAR_TABLE,
    PULSAR_TIMING,
    REDSHIFT,
    REDSHIFT_TABLE,
    SYSTEM,
    SYSTEM_TABLE,
    WHITE_DWARF_FIT,
    X_RAY_BINARY,
)
from space_map_data.utils.files import write_parquet

HOST = "test-host"


def star(
    ra: float,
    dec: float,
    parallax: float = 10.0,
    g: float | None = 8.0,
    *,
    hipparcos: bool = False,
    gaia: bool = True,
    flagged: bool = False,
    snr: float = 50.0,
    v_i: float | None = None,
    name: str | None = None,
    simbad: bool = False,
    distance: float | None = None,
) -> dict:
    """A Point source row. `simbad` adds SIMBAD photometry, with `g` as its
    G. A row without `gaia` takes its astrometry from SIMBAD when `simbad`,
    else it is a Hipparcos-only star. A `flagged` Gaia row fails the DR4 cut.
    `distance` fills the distance group."""
    if gaia:
        epoch, astrometry = sky.GAIA_EPOCH, "gaia-dr4"
    elif simbad:
        epoch, astrometry = 2000.0, "simbad"
    else:
        epoch, astrometry = 1991.25, "hipparcos-2007"
    row: dict = {
        "ra": ra,
        "dec": dec,
        "parallax": parallax,
        "parallax_error": parallax / snr,
        "pmra": 100.0,
        "pmdec": -50.0,
        "epoch": epoch,
        "astrometry_source": astrometry,
    }
    if gaia:
        row |= {
            "phot_g_mean_mag": g,
            "phot_bp_mean_mag": None if g is None else g + 0.5,
            "phot_rp_mean_mag": None if g is None else g - 0.4,
            "gaia_photometry_source": "gaia-dr4",
            "ruwe": 2 * MAX_RUWE if flagged else 1.0,
            "unreliable_astrometry": False,
        }
    if hipparcos or not (gaia or simbad):
        row |= {
            "hp_mag": 6.0,
            "v_mag": 5.9,
            "b_v": 0.6,
            "v_i": v_i,
            "hipparcos_photometry_source": "hipparcos-2007",
        }
    if simbad:
        row |= {
            "simbad_b_mag": 9.0,
            "simbad_v_mag": 8.4,
            "simbad_g_mag": g,
            "simbad_sp_type": "K0V",
            "simbad_photometry_source": "simbad",
        }
    if distance is not None:
        row |= {
            "distance": distance,
            "distance_lower": 0.9 * distance,
            "distance_upper": 1.1 * distance,
            "distance_method": "cluster",
            "distance_source": "hunt-reffert-2024",
        }
    row["_name"] = name
    return row


def galaxy(
    ra: float,
    dec: float,
    distance: float = 8000.0,
    *,
    key: str = "galaxy",
    name: str = "Galaxy",
    qid: str | None = None,
    morphology: str | None = "SBbc",
    w1: float | None = None,
    v: float | None = None,
    g_r: tuple[float, float] | None = None,
    parent: tuple[str, int] | None = None,
    shape: dict | None = None,
) -> dict:
    """A Redshift row of a galaxy of the galaxy list, with its key, its name
    and its Wikidata item. Its adopted distance is `distance`. `w1` and `v`
    are apparent magnitudes, `g_r` the g and r magnitudes. `parent` is
    ("galaxy", n) or ("group", n), the Metadata parent. `shape` replaces the
    shape columns."""
    return {
        "ra": ra,
        "dec": dec,
        "position_source": GALAXY_LITERATURE,
        "distance": distance,
        "distance_lower": 0.99 * distance,
        "distance_upper": 1.01 * distance,
        "distance_method": "dynamical",
        "distance_source": GALAXY_LITERATURE,
        "diameter": 30000.0,
        "shape_source": GALAXY_LITERATURE,
        "morphological_type": morphology,
        "morphology_source": None if morphology is None else GALAXY_LITERATURE,
        "w1_mag": w1,
        "w1_source": None if w1 is None else GALAXY_LITERATURE,
        "v_mag": v,
        "v_source": None if v is None else LVDB,
        "g_mag": None if g_r is None else g_r[0],
        "r_mag": None if g_r is None else g_r[1],
        "adopted_distance": distance,
        "adopted_distance_error": 0.01 * distance,
        "adopted_method": "dynamical",
        "_key": key,
        "_name": name,
        "_qid": qid,
        "_parent": parent,
    } | (shape or {})


def cluster(
    ra: float,
    dec: float,
    distance: float,
    *,
    v: float | None = None,
    parent: int | None = None,
    r50: float | None = None,
    half_light: float | None = None,
    class_: str = "star cluster",
) -> dict:
    """A Population row of a star cluster at an adopted `distance` (pc) with
    an integrated `v` and radii in pc. `parent` is the index of its host
    galaxy, `class_` its Metadata class."""
    return {
        "ra": ra,
        "dec": dec,
        "distance": distance,
        "distance_error": 0.05 * distance,
        "distance_method": "host",
        "integrated_v_mag": v,
        "radius_50": r50,
        "radius_half_light": half_light,
        "adopted_distance": distance,
        "adopted_distance_error": 0.05 * distance,
        "adopted_method": "host",
        "_parent": None if parent is None else ("galaxy", parent),
        "_class": class_,
    }


def nebula(
    ra: float,
    dec: float,
    distance: float | None,
    *,
    class_: str = "H II region",
    axes: tuple[float, float] | None = None,
    angle: float | None = None,
    frew: tuple[float, float, float, float] | None = None,
    parent: int | None = None,
    xids: Sequence[tuple[str, str, str]] = (),
) -> dict:
    """An Extended row of a nebula of `class_` at an adopted `distance` (pc),
    with its major and minor `axes` (arcsec), position `angle` (deg) and
    Frew 2016's log H-alpha surface brightness with the axes (arcsec) and
    E(B-V) it rests on, `frew`. `parent` is the index of its host galaxy,
    `xids` its (catalogue, release, id) claims."""
    major, minor = axes or (None, None)
    surface, surface_major, surface_minor, ebv = frew or (None,) * 4
    return {
        "ra": ra,
        "dec": dec,
        "major_axis": major,
        "minor_axis": minor,
        "position_angle": angle,
        "log_halpha_surface_brightness": surface,
        "halpha_surface_major_axis": surface_major,
        "halpha_surface_minor_axis": surface_minor,
        "halpha_surface_ebv": ebv,
        "adopted_distance": distance,
        "adopted_distance_error": None if distance is None else 0.1 * distance,
        "adopted_method": None if distance is None else "test",
        "_parent": None if parent is None else ("galaxy", parent),
        "_class": class_,
        "_xids": xids,
    }


def group(ra: float, dec: float, distance: float) -> dict:
    """A Galaxy group row of Cosmicflows-4 at an adopted `distance` (pc)."""
    return {
        "ra": ra,
        "dec": dec,
        "centre_source": COSMICFLOWS_4_GROUPS,
        "member_count": 2,
        "member_count_source": COSMICFLOWS_4_GROUPS,
        "adopted_distance": distance,
        "adopted_distance_error": 0.05 * distance,
        "adopted_method": "group",
    }


def pulsar(
    ra: float, dec: float, distance: float = 1000.0, name: str = "J0000+00"
) -> dict:
    """A Pulsar timing row of ATNF at a DM `distance` (pc)."""
    return {
        "pulsar_name": name,
        "ra": ra,
        "dec": dec,
        "period": 0.5,
        "period_derivative": 1e-15,
        "dm": 20.0,
        "distance": distance,
        "distance_lower": 0.8 * distance,
        "distance_upper": 1.2 * distance,
        "distance_method": "dm",
        "distance_catalogue": ATNF_PSRCAT,
        "type_atnf": None,
        "radio": True,
    }


def planet(
    host: int | tuple[str, int],
    number: int,
    system: int | tuple[str, int] | None = None,
    **values,
) -> dict:
    """A planets table row of star index `host`, in the file of star index
    `system` (the host by default), with a 10-day circular orbit unless
    `values` say otherwise. ("node", n) stands for node n of the systems, and
    `_star` names the star index that the record also is."""
    row: dict = {
        "_host": host,
        "_system": host if system is None else system,
        "number": number,
        "name": f"Planet {host} {number}",
        "name_source": "nasa-exoplanet-archive",
        "designation": f"Planet {host} {number}",
        "letter": "b",
        "aliases": [f"Planet {host} {number}"],
        "cross_ids": [
            {
                "catalogue": "nasa-exoplanet-archive",
                "release": "pscomppars",
                "catalogue_id": f"3.{host}{number}",
            }
        ],
        "class": "planet",
        "class_basis": "true mass",
        "status": "confirmed",
        "status_source": "nasa-exoplanet-archive",
        "discovery_method": "Radial Velocity",
        "discovery_year": 2000,
        "discovery_source": "nasa-exoplanet-archive",
        "period": 10.0,
        "semi_major_axis": 0.09,
        "eccentricity": 0.0,
        "inclination": 90.0,
        "omega": 90.0,
        "periastron_time": 2451545.0,
        "orbit_source": "nasa-exoplanet-archive",
        "node": 30.0,
        "mass": 1.0,
        "mass_kind": "true",
        "mass_source": "nasa-exoplanet-archive",
        "assumed": ["node", "periastron_time"],
        "estimated": [],
        "computed": [],
        "limits": [],
    }
    return row | values


@dataclass(frozen=True)
class Held:
    """A held star: its name, its System `star` value, its Wikidata item,
    the magnitudes of its member, its Metadata class and its System
    `sources`."""

    name: str | None = None
    star: Mapping[str, Any] | None = None
    qid: str | None = None
    g_mag: float | None = None
    v_mag: float | None = None
    class_: str = "star"
    sources: tuple[str, ...] = ("msc",)


def _star_values(held: Held) -> Mapping[str, Any] | None:
    if held.star is None:
        return None
    return {**held.star, "g_mag": held.g_mag, "v_mag": held.v_mag}


@dataclass(frozen=True)
class Basis:
    """What the shared distance of a root rests on: its `distance_method`,
    its `distance_sources` and the star index of its paper."""

    method: str
    sources: tuple[str, ...]
    paper: int | None = None


@dataclass(frozen=True)
class Node:
    """A node of a star system. A member is ("star", star index, letter),
    ("system", node index, letter), ("held", None, letter) or ("entry",
    None, letter). A point node holds the star `point`, whose ID it keeps,
    and its members are entries or held stars. A resolved node and a held
    star get an ID of table 3 in the cell of the node's primary star. `held`
    gives a held star by its letter, `orbit` the System `orbit` value, and
    `basis` what a root's distance rests on. `place` (ra, dec, distance) is
    the catalogue place of an X-ray binary that is no point: such a node has
    no primary."""

    members: tuple[tuple[str, int | None, str], ...]
    point: int | None = None
    label: str = "AB"
    name: str | None = None
    qid: str | None = None
    orbit: Mapping[str, Any] | None = None
    held: Mapping[str, Held] = field(default_factory=dict)
    basis: Basis | None = None
    place: tuple[float, float, float] | None = None


@dataclass
class Built:
    root: Path
    ids: list[int]
    aliases: dict[int, int] = field(default_factory=dict)
    retired: list[int] = field(default_factory=list)
    # The ID of each node of `systems`.
    nodes: list[int] = field(default_factory=list)
    # The ID of each held star, by node index and letter.
    held: dict[tuple[int, str], int] = field(default_factory=dict)
    # The ID of each row of `galaxies`, `clusters`, `groups`, `pulsars` and
    # `nebulae`.
    galaxies: list[int] = field(default_factory=list)
    clusters: list[int] = field(default_factory=list)
    groups: list[int] = field(default_factory=list)
    pulsars: list[int] = field(default_factory=list)
    nebulae: list[int] = field(default_factory=list)


def _primary(nodes: Sequence[Node], at: int) -> int | None:
    """The star index of a node's primary: its point, else its first
    member's. A node with a `place` has none."""
    node = nodes[at]
    if node.place is not None:
        return None
    if node.point is not None:
        return node.point
    kind, index, _ = node.members[0]
    assert index is not None
    return index if kind == "star" else _primary(nodes, index)


def _distance(star: dict) -> float:
    return star.get("distance") or 1000 / star["parallax"]


def _place(nodes: Sequence[Node], at: int, stars: list[dict]) -> tuple[float, ...]:
    """The ra, dec and distance of a node: its `place`, else its primary's."""
    node = nodes[at]
    if node.place is not None:
        return node.place
    primary = _primary(nodes, at)
    assert primary is not None
    star = stars[primary]
    return star["ra"], star["dec"], _distance(star)


def _basis_columns(basis: Basis | None, minted: list[int]) -> dict[str, Any]:
    """The System columns of a root's `basis`."""
    if basis is None:
        return {}
    return {
        "distance_method": basis.method,
        "distance_paper": None if basis.paper is None else minted[basis.paper],
        "distance_sources": list(basis.sources),
    }


def _system_rows(
    nodes: Sequence[Node], stars: list[dict], minted: list[int]
) -> tuple[list[int], list[dict], dict[int, dict], dict[tuple[int, str], int]]:
    """The ID and System row of each node, then the rows of the held stars,
    the Metadata values of the IDs that the trees hold (`system`, and for a
    node or a held star its class and mask bit) and the ID of each held
    star."""
    serials: dict[int, int] = defaultdict(int)
    node_ids = []
    for at, node in enumerate(nodes):
        if node.point is not None:
            node_ids.append(minted[node.point])
            continue
        cell = _cell(*_place(nodes, at, stars)[:2])
        node_ids.append(ids.encode(serials[cell], SYSTEM_TABLE, cell))
        serials[cell] += 1
    held_ids: dict[tuple[int, str], int] = {}
    for at, node in enumerate(nodes):
        cell = _cell(*_place(nodes, at, stars)[:2])
        for kind, _, letter in node.members:
            if kind == "held":
                held_ids[at, letter] = ids.encode(serials[cell], SYSTEM_TABLE, cell)
                serials[cell] += 1
    parent: dict[int, int] = {}
    for at, node in enumerate(nodes):
        for kind, index, _ in node.members:
            if kind == "system":
                assert index is not None
                parent[index] = at

    def root(at: int) -> int:
        return root(parent[at]) if at in parent else at

    def depth(at: int) -> int:
        return depth(parent[at]) + 1 if at in parent else 0

    def count(at: int) -> int:
        return sum(
            count(index) if kind == "system" and index is not None else 1
            for kind, index, _ in nodes[at].members
        )

    meta: dict[int, dict] = {}
    rows: list[dict[str, Any]] = []
    for at, node in enumerate(nodes):
        ra, dec, distance = _place(nodes, at, stars)
        primary = _primary(nodes, at)
        top = node_ids[root(at)]
        members = []
        for kind, index, letter in node.members:
            if kind == "star":
                assert index is not None
                member = minted[index]
                meta[member] = {"system": top}
            elif kind == "system":
                assert index is not None
                member = node_ids[index]
            elif kind == "held":
                member = held_ids[at, letter]
            else:
                member = None
            members.append(
                {
                    "id": member,
                    "kind": "held star" if kind == "held" else kind,
                    "letter": letter,
                    "source": "msc",
                    "separation": 2.5,
                    "known": ["visual"],
                    **(
                        {
                            "g_mag": node.held.get(letter, Held()).g_mag,
                            "v_mag": node.held.get(letter, Held()).v_mag,
                        }
                        if kind == "held"
                        else {}
                    ),
                }
            )
        stars_below = count(at)
        meta[node_ids[at]] = {
            "system": None if at not in parent else top,
            "class": "binary star" if stars_below == 2 else "multiple star",
        }
        rows.append(
            {
                "id": node_ids[at],
                "point": node.point is not None,
                "depth": depth(at),
                "stars": stars_below,
                "ra": ra,
                "dec": dec,
                "label": node.label,
                "evidence": "msc" if node.point is not None else None,
                "sources": ["msc"],
                "tree_source": "star-systems",
                "parent": node_ids[parent[at]] if at in parent else None,
                "root": top,
                "primary": None if primary is None else minted[primary],
                "distance": distance,
                **_basis_columns(node.basis, minted),
                "members": members,
                "orbit": node.orbit,
            }
        )
    for (at, letter), held_id in held_ids.items():
        node_row = rows[at]
        held = nodes[at].held.get(letter, Held())
        meta[held_id] = {"system": node_row["root"], "class": held.class_}
        rows.append(
            {
                "id": held_id,
                "point": False,
                "depth": node_row["depth"] + 1,
                "stars": 1,
                "ra": node_row["ra"],
                "dec": node_row["dec"],
                "label": letter,
                "sources": list(held.sources),
                "tree_source": "star-systems",
                "parent": node_row["id"],
                "root": node_row["root"],
                "distance": node_row["distance"],
                "members": [],
                "star": _star_values(held),
            }
        )
    for at, row in enumerate(rows):
        if at in parent or at >= len(nodes):
            row["tree"] = None
            continue
        row["tree"] = sorted(
            (
                {
                    "id": other["id"],
                    "parent": other["parent"],
                    "point": other["point"],
                    "stars": other["stars"],
                    "class": meta[other["id"]]["class"],
                    "label": other["label"],
                }
                for other in rows
                if other["root"] == row["id"]
            ),
            key=lambda entry: entry["id"],
        )
    return node_ids, rows, meta, held_ids


def _cell(ra: float, dec: float) -> int:
    return int(sky.cells(np.array([ra]), np.array([dec]))[0])


def _deep_ids(rows: Sequence[dict], table: int) -> list[int]:
    """The IDs of `rows` with home `table`, in the cells of their positions."""
    serials: dict[int, int] = defaultdict(int)
    out = []
    for row in rows:
        cell = _cell(row["ra"], row["dec"])
        out.append(ids.encode(serials[cell], table, cell))
        serials[cell] += 1
    return out


def write_registry(
    root: Path,
    stars: list[dict],
    aliases: Sequence[tuple[int, int]] = (),
    retired: Sequence[int] = (),
    reviewed: bool = True,
    extra_table_ids: Sequence[int] = (),
    missing: Sequence[int] = (),
    orbits: Mapping[int, dict] | None = None,
    planets: Sequence[dict] = (),
    planet_status: Sequence[tuple[int, int, str, tuple[int, int] | None]] = (),
    systems: Sequence[Node] = (),
    tamper: Callable[[list[dict], list[dict]], None] | None = None,
    galaxies: Sequence[dict] = (),
    clusters: Sequence[dict] = (),
    groups: Sequence[dict] = (),
    pulsars: Sequence[dict] = (),
    xray_binaries: Mapping[int | tuple[str, int], dict] | None = None,
    white_dwarf_fits: Mapping[int, dict] | None = None,
    nebulae: Sequence[dict] = (),
) -> Built:
    """Write a registry of one ingest. `aliases` are (loser, survivor) pairs of
    star indexes: the loser's ID is an alias and has no data rows. A `retired`
    star index has a retired record and no rows. A `missing` star index takes
    its serial but has no record and no rows, as in a registry rolled back.
    `extra_table_ids` get rows but no registry record. A star row's
    `_minted_at` (ra, dec) mints its ID at another place than its position,
    as a star minted at an older position. `orbits` gives the
    Binary orbit row of a star index; without it the registry has no table 2.
    `planets` are rows of `planet`, each with a link record of its first
    cross-id in the Planets part; `planet_status` are (star index, number,
    status, alias target) status records there, the target a (star index,
    number). `systems` are the nodes of star systems, with System rows, and
    Metadata rows for the resolved ones. `tamper` may change the System rows
    and the Metadata rows before they are written. `galaxies` are rows of
    `galaxy`, each with an ID of table 4 and the xids of its `_xids`,
    `clusters` rows of `cluster` with IDs of table 5, `groups` rows of
    `group` with IDs of table 6, and `pulsars` rows of `pulsar` with IDs of
    table 7. `xray_binaries` gives the
    X-ray binary row of a star index or ("node", n), `white_dwarf_fits` the
    White-dwarf fit row of a star index. `nebulae` are rows of `nebula` with
    IDs of table 10."""
    serials: dict[int, int] = defaultdict(int)
    minted = []
    for row in stars:
        cell = _cell(*row.get("_minted_at", (row["ra"], row["dec"])))
        minted.append(ids.encode(serials[cell], 1, cell))
        serials[cell] += 1

    node_ids, system_rows, system_meta, held_ids = _system_rows(systems, stars, minted)
    deep_ids = {
        name: _deep_ids(rows, table)
        for name, rows, table in (
            ("galaxy", galaxies, REDSHIFT_TABLE),
            ("cluster", clusters, POPULATION_TABLE),
            ("group", groups, GALAXY_GROUP_TABLE),
            ("pulsar", pulsars, PULSAR_TABLE),
            ("nebula", nebulae, EXTENDED_TABLE),
        )
    }
    galaxy_ids = deep_ids["galaxy"]
    records = [(id_, LIVE, None) for found in deep_ids.values() for id_ in found]
    for index, id_ in enumerate(minted):
        if index not in missing:
            records.append((id_, RETIRED if index in retired else LIVE, None))
    records += [(row["id"], LIVE, None) for row in system_rows if not row["point"]]
    alias_map = {}
    for loser, survivor in aliases:
        alias_map[minted[loser]] = minted[survivor]
    for loser, target in alias_map.items():
        records = [r for r in records if r[0] != loser]
        records.append((loser, ALIAS, target))

    def by_region(table: pa.Table) -> dict[int, pa.Table]:
        region = sky.region_of(table["id"].to_numpy() & ids.CELL_MASK)
        return {
            int(r): sort_by_cell(table.filter(pa.array(region == r)))
            for r in np.unique(region)
        }

    id_table = pa.table(
        {
            "id": pa.array([r[0] for r in records], pa.int64()),
            "status": [r[1] for r in records],
            "alias_target": pa.array([r[2] for r in records], pa.int64()),
            "ingest": pa.array([1] * len(records), pa.uint32()),
        },
        schema=IDS,
    )
    segment = root / "registry" / "segments" / ingest_name(1)
    for region, part in by_region(id_table).items():
        write_parquet(part, region_file(segment / "ids", region))
    claims = [
        {"catalogue": c, "release": r, "catalogue_id": i, "id": id_, "ingest": 1}
        for id_, row in zip([*deep_ids["nebula"], *galaxy_ids], [*nebulae, *galaxies])
        for c, r, i in row.get("_xids", ())
    ]
    if claims:
        for region, part in by_region(pa.Table.from_pylist(claims, XIDS)).items():
            write_parquet(part, region_file(segment / "xids", region))
    if alias_map:
        write_parquet(
            pa.table(
                {
                    "survivor": list(alias_map.values()),
                    "loser": list(alias_map),
                    "evidence": ["test"] * len(alias_map),
                },
                schema=MERGES,
            ),
            segment / MERGES_FILE,
        )

    data = [
        (minted[i], row)
        for i, row in enumerate(stars)
        if i not in retired and i not in missing and minted[i] not in alias_map
    ]
    data += [(id_, stars[0]) for id_ in extra_table_ids]
    point = {f.name: [] for f in POINT_SOURCE.schema}
    for id_, row in data:
        for name, column in point.items():
            column.append(id_ if name == "id" else row.get(name))
    point_table = pa.table(point, schema=POINT_SOURCE.schema)
    orbit_of = {minted[i]: values for i, values in (orbits or {}).items()}
    orbit = {f.name: [] for f in BINARY_ORBIT.schema}
    for id_, _ in data:
        if id_ in orbit_of:
            for name, column in orbit.items():
                column.append(id_ if name == "id" else orbit_of[id_].get(name))
    orbit_table = pa.table(orbit, schema=BINARY_ORBIT.schema)
    meta_rows: list[dict[str, Any]] = []
    for id_, row in data:
        meta_rows.append(
            {
                "id": id_,
                "name": row["_name"] or f"Star {id_}",
                "name_source": row.get("_name_source", "gaia-dr4"),
                "class": "star",
                "class_source": "gaia-dr4",
                "cross_ids": [
                    {
                        "catalogue": "gaia",
                        "release": "dr3",
                        "catalogue_id": row.get("_xid") or str(id_ * 7),
                    }
                ]
                + (
                    [{"catalogue": "wikidata", "release": "qid", "catalogue_id": qid}]
                    if (qid := row.get("_qid"))
                    else []
                ),
                "mask": 2 | (4 if id_ in orbit_of else 0),
                "object": bool(row.get("_qid")),
                "alias_target": None,
            }
        )
    for row in meta_rows:
        values = system_meta.get(row["id"], {})
        row["system"] = values.get("system")
        if "class" in values:
            row |= {"class": values["class"], "class_source": "star-systems"}
            row["mask"] |= 1 << SYSTEM_TABLE
    for at, (node, row) in enumerate(zip(systems, system_rows)):
        if node.point is not None:
            continue
        meta_rows.append(
            {
                "id": row["id"],
                "name": node.name or f"System {at}",
                "name_source": "star-systems",
                "class": system_meta[row["id"]]["class"],
                "class_source": "star-systems",
                "cross_ids": [
                    {
                        "catalogue": "star-system",
                        "release": "msc",
                        "catalogue_id": f"S{at}",
                    }
                ]
                + (
                    [{"catalogue": "wikidata", "release": "qid", "catalogue_id": qid}]
                    if (qid := node.qid)
                    else []
                ),
                "mask": 1 << SYSTEM_TABLE,
                "object": node.qid is not None,
                "alias_target": None,
                "system": system_meta[row["id"]]["system"],
            }
        )
    for (at, letter), held_id in held_ids.items():
        held = systems[at].held.get(letter, Held())
        meta_rows.append(
            {
                "id": held_id,
                "name": held.name,
                "name_source": "star-systems",
                "class": held.class_,
                "class_source": "star-systems",
                "cross_ids": [
                    {
                        "catalogue": "star-system",
                        "release": "member",
                        "catalogue_id": f"S{at} {letter}",
                    }
                ]
                + (
                    [{"catalogue": "wikidata", "release": "qid", "catalogue_id": qid}]
                    if (qid := held.qid)
                    else []
                ),
                "mask": 1 << SYSTEM_TABLE,
                "object": held.qid is not None,
                "alias_target": None,
                "system": system_meta[held_id]["system"],
            }
        )

    def parent_id(row: dict) -> int | None:
        parent = row.get("_parent")
        return None if parent is None else deep_ids[parent[0]][parent[1]]

    for id_, row in zip(galaxy_ids, galaxies):
        meta_rows.append(
            {
                "id": id_,
                "name": row["_name"],
                "name_source": GALAXY_LITERATURE,
                "class": "galaxy",
                "class_source": GALAXY_LITERATURE,
                "cross_ids": [
                    {
                        "catalogue": GALAXY_CATALOGUE,
                        "release": "key",
                        "catalogue_id": row["_key"],
                    }
                ]
                + (
                    [{"catalogue": "wikidata", "release": "qid", "catalogue_id": qid}]
                    if (qid := row["_qid"])
                    else []
                ),
                "mask": 1 << REDSHIFT_TABLE,
                "object": True,
                "alias_target": None,
                "system": None,
                "parent": parent_id(row),
            }
        )
    for kind, rows, table, class_ in (
        ("cluster", clusters, POPULATION_TABLE, "star cluster"),
        ("group", groups, GALAXY_GROUP_TABLE, "galaxy group"),
        ("pulsar", pulsars, PULSAR_TABLE, "pulsar"),
        ("nebula", nebulae, EXTENDED_TABLE, "nebula"),
    ):
        for at, (id_, row) in enumerate(zip(deep_ids[kind], rows)):
            meta_rows.append(
                {
                    "id": id_,
                    "name": f"{class_} {at}",
                    "name_source": None,
                    "class": row.get("_class", class_),
                    "class_source": None,
                    "cross_ids": [
                        {"catalogue": kind, "release": "test", "catalogue_id": str(at)},
                        *(
                            {"catalogue": c, "release": r, "catalogue_id": i}
                            for c, r, i in row.get("_xids", ())
                        ),
                        *(
                            [
                                {
                                    "catalogue": "wikidata",
                                    "release": "qid",
                                    "catalogue_id": qid,
                                }
                            ]
                            if (qid := row.get("_qid"))
                            else []
                        ),
                    ],
                    "mask": 1 << table,
                    "object": bool(row.get("_qid")),
                    "alias_target": None,
                    "system": None,
                    "parent": parent_id(row),
                }
            )

    def object_id(index: int | tuple[str, int]) -> int:
        """A star index, or ("node", n) for node n of `systems`."""
        return node_ids[index[1]] if isinstance(index, tuple) else minted[index]

    extra = {
        table: {object_id(index): values for index, values in found.items()}
        for table, found in (
            (X_RAY_BINARY, xray_binaries or {}),
            (WHITE_DWARF_FIT, white_dwarf_fits or {}),
        )
    }
    for row in meta_rows:
        for table, found in extra.items():
            if row["id"] in found:
                assert table.number is not None
                row["mask"] |= 1 << table.number
    for loser, target in alias_map.items():
        meta_rows.append(
            {"id": loser, "mask": 0, "alias_target": target}
            | {name: None for name in ("name", "name_source", "class", "class_source")}
            | {"cross_ids": None, "object": None}
        )
    if tamper is not None:
        tamper(system_rows, meta_rows)
    meta_table = pa.Table.from_pylist(meta_rows, schema=METADATA.schema)
    tables = {"point-source": point_table, "metadata": meta_table}
    if orbits is not None:
        tables["binary-orbit"] = orbit_table
    if systems:
        tables["system"] = pa.Table.from_pylist(
            [
                {name: row.get(name) for name in SYSTEM.schema.names}
                for row in system_rows
            ],
            schema=SYSTEM.schema,
        )
    for table, rows, found in (
        (REDSHIFT, galaxies, galaxy_ids),
        (POPULATION, clusters, deep_ids["cluster"]),
        (GALAXY_GROUP, groups, deep_ids["group"]),
        (PULSAR_TIMING, pulsars, deep_ids["pulsar"]),
        *((table, list(by_id.values()), list(by_id)) for table, by_id in extra.items()),
        (EXTENDED, nebulae, deep_ids["nebula"]),
    ):
        if rows:
            tables[table.slug] = pa.Table.from_pylist(
                [
                    {"id": id_}
                    | {name: row.get(name) for name in table.schema.names[1:]}
                    for id_, row in zip(found, rows)
                ],
                schema=table.schema,
            )
    for slug, table in tables.items():
        for region, part in by_region(table).items():
            write_parquet(part, region_file(root / "tables" / slug / "000001", region))

    versions = dict.fromkeys(tables, 1)

    if planets:
        rows = []
        for row in planets:
            values = {k: v for k, v in row.items() if not k.startswith("_")}
            values |= {
                "host": object_id(row["_host"]),
                "system": object_id(row["_system"]),
            }
            if "_star" in row:
                values["star"] = object_id(row["_star"])
            rows.append(values)
        table = pa.Table.from_pylist(
            [{name: r.get(name) for name in PLANETS_TABLE.names} for r in rows],
            schema=PLANETS_TABLE,
        )
        region = sky.region_of(table["host"].to_numpy() & ids.CELL_MASK)
        for r in np.unique(region):
            part = table.filter(pa.array(region == r))
            write_parquet(part, region_file(root / "tables" / "planets" / "000001", r))
        versions["planets"] = 1
    part = [
        {
            "host": object_id(row["_host"]),
            "number": row["number"],
            "status": LIVE,
            **row["cross_ids"][0],
            "ingest": 1,
        }
        for row in planets
    ]
    part += [
        {
            "host": minted[host],
            "number": number,
            "status": status,
            "alias_host": None if target is None else minted[target[0]],
            "alias_target": None if target is None else target[1],
            "ingest": 1,
        }
        for host, number, status, target in planet_status
    ]
    if part:
        records = pa.Table.from_pylist(part, schema=PLANETS)
        region = sky.region_of(records["host"].to_numpy() & ids.CELL_MASK)
        for r in np.unique(region):
            piece = records.filter(pa.array(region == r))
            write_parquet(piece, region_file(segment / "planets", r))

    entry = {
        "ingest": 1,
        "date": "2026-10-23T00:00:00+00:00",
        "commit": "test",
        "dirty": False,
        "complete": True,
        "sources": [
            {
                "source": "wikidata",
                "catalogue": "wikidata",
                "release": "qid",
                "permanent": False,
                "complete": True,
            }
        ],
        "counts": {"merged": len(alias_map), "live": len(data)},
        "deletes": True,
        "reviewed": "2026-10-23T00:00:00+00:00" if reviewed or not alias_map else None,
    }
    manifest = {
        "host": HOST,
        "created": entry["date"],
        "region_level": sky.REGION_LEVEL,
        "ingests": [entry],
        "tables": versions,
    }
    (root / "registry").mkdir(parents=True, exist_ok=True)
    (root / "registry" / "manifest.json").write_text(json.dumps(manifest))
    return Built(
        root,
        minted,
        alias_map,
        [minted[i] for i in retired],
        node_ids,
        held_ids,
        galaxy_ids,
        deep_ids["cluster"],
        deep_ids["group"],
        deep_ids["pulsar"],
        deep_ids["nebula"],
    )


def random_stars(count: int, seed: int = 1, around: tuple[float, float] | None = None):
    """Gaia stars spread over the sky, or within a few degrees of `around`."""
    rng = np.random.default_rng(seed)
    if around is None:
        ra = rng.uniform(0, 360, count)
        dec = np.degrees(np.arcsin(rng.uniform(-1, 1, count)))
    else:
        ra = (around[0] + rng.normal(0, 2, count)) % 360
        dec = np.clip(around[1] + rng.normal(0, 2, count), -89, 89)
    parallax = 10 ** rng.uniform(-0.5, 2.5, count)
    g = rng.uniform(3, 18, count)
    return [
        star(float(a), float(d), float(p), float(m))
        for a, d, p, m in zip(ra, dec, parallax, g)
    ]
