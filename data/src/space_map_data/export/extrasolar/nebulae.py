"""The nebulae of Extended in the nebula render trees.

The nebulae have trees of their own, `mw/nebula` in pc and `gx/nebula` in
Mpc, with the root and the keys of `mw` and `gx` (`render.py`). So a client
that draws the stars loads no nebula, and a client that draws the nebulae
walks their tree alone. A nebula draws in one tree, as a star cluster draws
in `mw` or `gx` (`population.py`): in `gx/nebula` when its Metadata parent is
a galaxy other than the galaxy of the Sun (the nebulae of the Magellanic
Clouds), else in `mw/nebula`. Only a nebula with an adopted distance has a
row. Its point is its ICRS centre at that distance; a nebula does not move.
A node keeps NODE_ROWS rows. Its ID file gives each row its Metadata name,
for the label.

`size` and `minor` are the semi-axes on the sky at the adopted distance, in
the tree's unit: half the catalogue's axes (a single axis is a circle), else
its radius, else the radius of a circle of its area. `angle` is the position
angle of the major axis east of north (deg), NaN where the catalogue gives
none. `class` is the nebula's class (CLASSES).

`mag` is the render brightness: the absolute magnitude of the display flux of
the nebula's lines, its H-alpha with the glow's ratio of all lines to H-alpha
(`emission/lines.py`). So 10^(-0.4 mag) is the light at 10 pc in the unit of
the glow's sprites, before the dust. NaN where none; callers round it to
MAG_STEP. It comes only from a measured optical flux corrected for extinction:
our H-alpha flux S0 π θ² from Frew et al. 2016's surface brightness S0 and
the geometric radius θ of their axes, which S0 was computed from. Their eq. 2
divides by 4π θ², but the tabulated S0 behaves as F / π θ². That is our check,
not a claim of the paper: with Frew's E(B-V), S0 · 4π θ² is 3.99 times the
dereddened HASH H-alpha flux (median of 913 rows of Table A4, 0.01 dex
scatter) and 4.3 times Acker's H-beta × 2.86. An observed flux (HASH's
H-alpha, Acker's H-beta) has no extinction in the table, so it gives none, and
brightness classes and radio fluxes never do.

`range` is in pc, or Mpc in `gx`, and a client does not scale it with its
limit magnitude: it is the larger of two distances that follow from the
nebula alone. One is where a client shows its label, where the major
semi-axis spans LABEL_RADIUS_DEG. The other is where its light leaves the
glow's exposure. Its sprite is a Gaussian with sigma half the semi-axes, as
the glow's regions are. Resolved, it keeps its surface brightness; unresolved,
it fades as a point. So a nebula whose resolved peak is under the glow's least
visible light never shows, and else it shows to where a point of its light
has the apparent magnitude LIGHT_LIMIT_MAG. A nebula with neither distance has
FLOOR_RANGE_PC, so it loads only near.

`parts` lists the nebulae whose Metadata parent a nebula is, `cited` the
works that its reference columns name, and `family_masks` the families
(`constants/nebulae/families.py`) of its class and morphology, none for a
part, for the Extended tiles.
"""

import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
import pyarrow as pa

from space_map_data.constants.nebulae import literature
from space_map_data.constants.nebulae.families import FAMILIES, PARENTS
from space_map_data.emission import lines
from space_map_data.export.extrasolar import citations, galaxy_tree, population, render
from space_map_data.export.extrasolar.census import NEBULA
from space_map_data.export.extrasolar.render import TreeShape
from space_map_data.extrasolar.galaxies import cosmology
from space_map_data.extrasolar.galaxies.distance import PC_PER_MPC
from space_map_data.extrasolar.ids import table_of
from space_map_data.extrasolar.nebulae import green, match
from space_map_data.extrasolar.registry import Registry
from space_map_data.extrasolar.tables import EXTENDED, EXTENDED_TABLE
from space_map_data.utils.arrays import floats

# The render class of each Metadata class of a nebula.
CLASSES = {
    match.PLANETARY: 4,
    match.REMNANT: 5,
    match.HII: 6,
    match.REFLECTION: 7,
    match.DARK: 8,
    match.MOLECULAR: 9,
    match.HERBIG_HARO: 10,
    match.NEBULA: 11,
    match.PROTOPLANETARY: 12,
    match.SYMBIOTIC: 13,
}
# The family of each Metadata class of a nebula. A bright nebula whose
# catalogue names no kind is a diffuse nebula. A symbiotic nebula has no
# family: Wikidata has no topic of it, only of its binary.
CLASS_FAMILIES = {
    match.PLANETARY: "planetary",
    match.PROTOPLANETARY: "protoplanetary",
    match.REMNANT: "supernova-remnant",
    match.HII: "h-ii-region",
    match.REFLECTION: "reflection",
    match.DARK: "dark",
    match.MOLECULAR: "molecular-cloud",
    match.HERBIG_HARO: "herbig-haro-object",
    match.NEBULA: "diffuse",
}
# The family below its class that a nebula's morphology gives: HASH's main
# class B, and Green's filled-centre and composite remnants, sure or not.
MORPHOLOGY_FAMILIES = {
    (match.PLANETARY, "B"): "bipolar",
    **{
        (match.REMNANT, green.TYPES[code] + sure): "pulsar-wind"
        for code in "FC"
        for sure in ("", "?")
    },
}
# The computed column of the Extended tiles with a nebula's families: bit n is
# FAMILIES[n].
FAMILY_MASKS = pa.field("nebula_families", pa.uint64())
# The columns of Frew et al. 2016 that `frew_halpha` takes its flux from.
FREW_HALPHA = [
    "log_halpha_surface_brightness",
    "halpha_surface_major_axis",
    "halpha_surface_minor_axis",
]
COLUMNS = [
    "id",
    "ra",
    "dec",
    "major_axis",
    "minor_axis",
    "position_angle",
    "radius",
    "area",
    *FREW_HALPHA,
    "adopted_distance",
]
# The computed column of the Extended tiles with the IDs of a nebula's parts.
PARTS = pa.field("parts", pa.list_(pa.int64()))
# The computed column of the Extended tiles with the works of a nebula's
# references, each once.
CITATIONS = pa.field("citations", pa.list_(citations.CITATION))
# Each column of Extended that names works, with the column of its source.
REFERENCE_COLUMNS = {
    **{
        field.name: group.source_column
        for group in EXTENDED.groups
        for field in group.columns
        if field.name.endswith("_reference")
    },
    "adopted_reference": "adopted_source",
}
CITED_COLUMNS = list(
    dict.fromkeys(c for pair in REFERENCE_COLUMNS.items() for c in pair)
)
# A bibcode: year, 14 characters of journal, volume and page, the initial.
_BIBCODE = re.compile(r"\d{4}[\w&.]{14}[A-Z.]")
# The Metadata columns that `population.read` joins to COLUMNS.
METADATA = [*population.METADATA_COLUMNS, "name"]
# About two pixels of a 1080-pixel view 50° high: where a label shows.
LABEL_RADIUS_DEG = 0.05
# The glow shows a point to about 8.4 mag at the Sun's exposure (one CSS
# pixel, `glow/regions.ts`), and to about 10 with its gain deep in the disc.
LIGHT_LIMIT_MAG = 10.0
# The glow's reference pixel (rad): 60° over 900 CSS pixels.
PIXEL_RAD = 2 * np.tan(np.pi / 6) / 900
FLOOR_RANGE_PC = 1.0
ARCSEC = np.pi / 180 / 3600
# About 7,600 nebulae have a distance: in 1,000-row nodes, `mw/nebula` is about
# 20 nodes of at most 25 kB, so a walk nearest first loads only the near ones.
NODE_ROWS = 1_000
NODE_COLUMNS = (
    ("x", "float32"),
    ("y", "float32"),
    ("z", "float32"),
    ("range", "float32"),
    ("mag", "float32"),
    ("class", "uint8"),
    ("size", "float32"),
    ("minor", "float32"),
    ("angle", "float32"),
)
ID_COLUMNS = (("id", "id"), ("name", "string"))
MW_TREE = replace(
    render.MW,
    name="mw/nebula",
    rows_per_node=NODE_ROWS,
    columns=NODE_COLUMNS,
    id_columns=ID_COLUMNS,
)
# The frame, root and keys of `gx`, without its galaxies' shapes.
GX_TREE = replace(
    galaxy_tree.TREE,
    name="gx/nebula",
    shape_columns=(),
    shape_pixel=0.0,
    rows_per_node=NODE_ROWS,
    columns=NODE_COLUMNS,
    id_columns=ID_COLUMNS,
)
# The names of the classes in the trees' metadata. The census kind `nebula` is
# every nebula, so the class of the rest is `other_nebula`.
CLASS_NAMES = {
    "other_nebula"
    if cls == match.NEBULA
    else cls.lower().replace(" ", "_").replace("-", "_"): code
    for cls, code in CLASSES.items()
}


def semi_axes(table: pa.Table) -> tuple[np.ndarray, np.ndarray]:
    """The major and minor semi-axes on the sky (rad), NaN for no size."""
    major, minor = floats(table, "major_axis") / 2, floats(table, "minor_axis") / 2
    minor = np.where(np.isfinite(minor), minor, major)
    radius = floats(table, "radius")
    area = np.sqrt(floats(table, "area") / np.pi) * 3600
    disc = np.where(np.isfinite(radius), radius, area)
    sized = np.isfinite(major)
    return (
        np.where(sized, major, disc) * ARCSEC,
        np.where(sized, minor, disc) * ARCSEC,
    )


def frew_halpha(table: pa.Table) -> np.ndarray:
    """Our H-alpha flux of each row (erg cm-2 s-1) from Frew et al. 2016's surface
    brightness and axes, corrected for extinction (module docstring), NaN for
    none. It needs FREW_HALPHA."""
    # Frew's axes are diameters.
    theta2 = (
        floats(table, "halpha_surface_major_axis")
        * floats(table, "halpha_surface_minor_axis")
        * (ARCSEC / 2) ** 2
    )
    return 10.0 ** floats(table, "log_halpha_surface_brightness") * np.pi * theta2


def magnitude(table: pa.Table) -> np.ndarray:
    """The render brightness of each row (module docstring), NaN for none."""
    distance_cm = floats(table, "adopted_distance") * lines.PC_CM
    light = lines.luminosity_to_display(4 * np.pi * distance_cm**2 * frew_halpha(table))
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(light > 0, -2.5 * np.log10(light), np.nan)


def lit_range(
    mag: np.ndarray, major_pc: np.ndarray, minor_pc: np.ndarray
) -> np.ndarray:
    """The distance (pc) out to which the light shows (module docstring), NaN
    for none."""
    # The resolved peak against a point's on one pixel: (pixel · d / sigma)².
    sigma = np.sqrt(major_pc * minor_pc) / 2
    with np.errstate(divide="ignore", invalid="ignore"):
        peak_mag = mag + 5 * np.log10(sigma / (10.0 * PIXEL_RAD))
    shows = ~(peak_mag > LIGHT_LIMIT_MAG)
    return np.where(shows, 10.0 ** ((LIGHT_LIMIT_MAG - mag) / 5 + 1), np.nan)


def rows(table: pa.Table, mpc: bool) -> tuple[dict[str, np.ndarray], pa.Array, Counter]:
    """The render rows of Extended rows (COLUMNS, with their Metadata class,
    parent and name, as `population.read` gives them) with a distance, without
    the key, in pc or, for `gx`, in Mpc, and their names."""
    distance = floats(table, "adopted_distance")
    placed = np.isfinite(distance)
    counts = Counter({"dropped: nebula with no distance": int((~placed).sum())})
    table = table.filter(pa.array(placed))
    distance = distance[placed]
    scale = 1 / PC_PER_MPC if mpc else 1.0
    major, minor = semi_axes(table)
    mag = magnitude(table)
    size, minor_size = major * distance, minor * distance
    label_range = size / np.tan(np.radians(LABEL_RADIUS_DEG))
    found = np.fmax(
        np.nan_to_num(lit_range(mag, size, minor_size)), np.nan_to_num(label_range)
    )
    x, y, z = (
        cosmology.unit_vectors(floats(table, "ra"), floats(table, "dec")).T
        * distance
        * scale
    )
    classes = np.array(
        [CLASSES.get(c, CLASSES[match.NEBULA]) for c in table["class"].to_pylist()],
        np.uint8,
    )
    counts["nebula with no size"] = int((~np.isfinite(size)).sum())
    counts["nebula with light"] = int(np.isfinite(mag).sum())
    return (
        {
            "id": table["id"].to_numpy(),
            "x": x,
            "y": y,
            "z": z,
            "range": (np.where(found > 0, found, FLOOR_RANGE_PC) * scale).astype(
                np.float32
            ),
            "mag": mag.astype(np.float32),
            "class": classes,
            "size": (size * scale).astype(np.float32),
            "minor": (minor_size * scale).astype(np.float32),
            "angle": floats(table, "position_angle").astype(np.float32),
        },
        table["name"].combine_chunks(),
        counts,
    )


def cited(table: pa.Table) -> tuple[list[list[dict] | None], Counter]:
    """The CITATIONS of each row of `table`, which holds CITED_COLUMNS: one per
    bibcode with a work in the constants, None for a row with none. A text that
    is no bibcode is the catalogue's own name of the work, so a client shows it
    as it is. Also the rows of each bibcode with no work, which credit only
    their catalogue."""
    values = {name: table[name].to_pylist() for name in CITED_COLUMNS}
    found = []
    unresolved: Counter = Counter()
    for k in range(table.num_rows):
        works: dict[str, dict] = {}
        missing = set()
        for column, source in REFERENCE_COLUMNS.items():
            for part in (values[column][k] or "").split(";"):
                work = literature.REFERENCES.get(part)
                if work is None:
                    if _BIBCODE.fullmatch(part):
                        missing.add(part)
                elif part not in works:
                    works[part] = {
                        "source": values[source][k],
                        "reference": part,
                        **work._asdict(),
                    }
        unresolved.update(missing)
        found.append(list(works.values()) or None)
    return found, unresolved


def _with_parents(family: str) -> int:
    mask = 1 << FAMILIES.index(family)
    for parent in PARENTS.get(family, ()):
        mask |= _with_parents(parent)
    return mask


_MASKS = {family: _with_parents(family) for family in FAMILIES}


def _wholes(rows: pa.Table) -> np.ndarray:
    """The whole of each of `rows` that is a part of a nebula, 0 for the
    others."""
    parent = rows["parent"].fill_null(0).to_numpy()
    return np.where(table_of(parent) == EXTENDED_TABLE, parent, 0)


def family_masks(rows: pa.Table) -> np.ndarray:
    """The family mask of each Extended row of `population.read` with its
    `morphology`: the families of its Metadata class and morphology, and those
    above them. A part of a nebula is in none, so a family counts its whole
    alone."""
    masks = np.array(
        [
            _MASKS.get(CLASS_FAMILIES.get(cls), 0)
            | _MASKS.get(MORPHOLOGY_FAMILIES.get((cls, morphology)), 0)
            for cls, morphology in zip(
                rows["class"].to_pylist(), rows["morphology"].to_pylist(), strict=True
            )
        ],
        np.uint64,
    )
    masks[_wholes(rows) != 0] = 0
    return masks


def family_counts(masks: np.ndarray) -> np.ndarray:
    """The nebulae of each family, in FAMILIES order."""
    bits = np.arange(len(FAMILIES), dtype=np.uint64)
    return ((masks[:, None] >> bits) & np.uint64(1)).sum(axis=0).astype(np.int64)


def parts(tables: Iterable[pa.Table]) -> dict[int, list[int]]:
    """The IDs of the parts of each nebula that has some, in ID order, from
    the Extended rows of every region as `population.read` gives them."""
    found: dict[int, list[int]] = {}
    for rows in tables:
        whole = _wholes(rows)
        part = whole != 0
        for id_, of in zip(
            rows["id"].to_numpy()[part].tolist(), whole[part].tolist(), strict=True
        ):
            found.setdefault(of, []).append(id_)
    return {whole: sorted(ids) for whole, ids in found.items()}


def tree_rows(
    table: pa.Table, home: int | None, tree: TreeShape
) -> tuple[dict[str, np.ndarray], pa.Array, Counter]:
    """The render rows of `tree` (MW_TREE or GX_TREE) from Extended rows as
    `population.read` gives them, with their key, and their names."""
    other = population.hosted(table, home)
    # By name: a job runs in a worker, where the tree is an unpickled copy.
    gx = tree.name == GX_TREE.name
    found, names, counts = rows(table.filter(pa.array(other if gx else ~other)), gx)
    left = "the galaxy of the Sun, in mw" if gx else "another galaxy, in gx"
    counts[f"left out: nebulae of {left}"] = int((~other if gx else other).sum())
    found["mag"] = render.round_mag(found["mag"]).astype(np.float32)
    inside = render.inside_root(tree, found["x"], found["y"], found["z"])
    counts["dropped: nebula outside the root cube"] = int((~inside).sum())
    counts[f"rendered: {NEBULA}"] = int(inside.sum())
    found = {name: values[inside] for name, values in found.items()}
    found["key"] = render.morton_keys(tree, found["x"], found["y"], found["z"])
    return found, names.filter(pa.array(inside)), counts


@dataclass(frozen=True)
class RowsJob:
    registry: Registry
    region: int
    scratch: Path
    # The galaxy of the Sun.
    home: int | None
    tree: TreeShape


def region_rows(job: RowsJob) -> tuple[int, Counter]:
    """Write the render rows of one region's nebulae and their names to the
    scratch directory of `job.tree`."""
    table = population.read(job.registry, job.region, EXTENDED, COLUMNS, METADATA)
    found, names, counts = tree_rows(table, job.home, job.tree)
    render.save_names(job.scratch, job.region, found["id"], names)
    render.save_rows(job.scratch, job.region, found)
    return job.region, counts
