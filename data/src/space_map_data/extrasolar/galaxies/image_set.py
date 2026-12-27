"""The galaxies that get a level-2 image, their fields and the bricks they need.

The first set is every galaxy of the galaxy export (`galaxy_tree`) whose D25
is over SET_D25_ARCMIN or whose adopted distance is within SET_DISTANCE_MPC,
less the galaxy of the Sun. The whole atlas adds every other galaxy of the
export with an SGA-2020 entry at its centre. A row's D25 is its `diameter` at the ratio to
the half-light radius that the export takes for HECATE's D25
(`galaxy_tree.HALF_LIGHT_PER_RADIUS`). A galaxy's field is the square of
half-side FIELD_SHARE × R26 about it: the map reaches MAP_EDGE × R26 at
least, and the bake reads past the map for its sky. R26 is half SGA-2020's
D26 for the galaxy, else its D25 times the median ratio of the two over the
set's galaxies that have both, else NO_SIZE_R26. The field takes an R26 of
at least MIN_R26: some catalogues give a galaxy a D25 of a few arcsec or
less, and so small a field holds too little sky for the bake
(`images.MIN_SKY_PIXELS`). The bake measures the map's radius in the field,
and bakes again in the field of that radius where the map outgrows it
(`images.FieldOutgrown`): HECATE's D25 runs small for some galaxies.

A galaxy of the first set takes DR11 bricks. One that the whole atlas adds
takes the group mosaic of its SGA-2020 entry (`sga_mosaic`, under
SGA_PRODUCTS), sky subtracted around the group, except a large early type
and the members of its group (`dr11_halos`): SGA-2020's sky takes in the
outer halo of a large elliptical, so those take DR11 bricks too
(space-map-cache/galaxies-3d/plan.md, the SGA-2020 vs DR11 A/B). An early
type is one that SGA-2020's own Tractor fit and SB26 photometry call so:
HyperLEDA's MORPHTYPE is not read (the `sga-2020` catalogue entry's terms).
A group mosaic lists no bricks; the bake falls back to the DR11 bricks of
the galaxy's field where its map outgrows the mosaic.

A Legacy Surveys DR11 brick covers the sky in its primary box when its region
(north or south) has g and r exposures of it. Where both regions cover a
brick, the north's is taken. A galaxy is in the set's bake when the brick at
its centre is covered and its field is at most MAX_FIELD_ARCSEC. A field brick that no region covers
is `missing`; a field of bricks of both regions is `mixed`, two calibrations
with a risk of a seam (`image_checks`).

`from_rows` reads the set from the registry's Redshift rows. Each galaxy
keeps what the bake takes from its row (`scripts/bake_galaxy_images.py`):
its ID; its PGC number, HECATE's, else the first of PGC_LINKS; the redshift
of its adopted distance, at which the export K-corrects it; its shape row as
the export writes it (`galaxy_tree.galaxy_rows`); where the row's geometry
is from, `images.MEASURED` where the row took it from its map, else
SHAPE_ROW; and whether Salo et al. 2015 flag it near edge-on.

A galaxy with a fixed image of its own (FIXED_IMAGES: SDSS frames or a
published mosaic) takes that image's entry in place of its DR11 field, also
where DR11 does not cover it (`fixed_images`). Its files are named under the
`galaxy-structure` downloads, which the bake reads as `--structure`. The sky
fit of SDSS frames reads no sky inside the galaxy's `body`: the ellipse of
`sdss.BODY_R26` × R26 on its row's axis ratio and position angle. Its
neighbours are the set's galaxies within NEIGHBOUR_REACH_ARCSEC, each on the
ellipse of its R26 and its row's axis ratio and position angle; the bake
keeps those on its image (`images.row_neighbours`).

`write` stores the entries as the bake manifest (MANIFEST_FILE), a DR11
field with the survey of its pixels (SURVEY), a group mosaic with
SGA_SURVEY, and each with the bake's
token; beside it, the union of their bricks as a brick list of the
`legacy-dr11` manifest entry (BRICK_LIST's name): one `<region> <brick>`
line each, sorted.
"""

import gzip
import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import yaml
from astropy.io import fits
from scipy.spatial import KDTree

from space_map_data.constants.manifests.catalogues import BRICK_LIST, load_catalogues
from space_map_data.export.extrasolar import galaxy_tree, render
from space_map_data.extrasolar import sky
from space_map_data.extrasolar.galaxies import (
    cosmology,
    images,
    legacy,
    sdss,
    structure,
)
from space_map_data.extrasolar.galaxies.distance import PC_PER_MPC
from space_map_data.extrasolar.galaxies.idents import PGC
from space_map_data.extrasolar.galaxies.sources import salo
from space_map_data.extrasolar.registry import Registry
from space_map_data.extrasolar.tables import HECATE, REDSHIFT
from space_map_data.utils.arrays import floats, map_sorted

logger = logging.getLogger(__name__)

SET_D25_ARCMIN = 1.0
SET_DISTANCE_MPC = 50.0
FIELD_SHARE = 1.6 * images.MAP_EDGE
NO_SIZE_R26 = 30.0
# The largest field the bake was sized for: about 2.5 GB of worker memory
# (space-map-cache/galaxies-3d/chunk-6/plan.md, Bake cost). The fields past
# it are of the Milky Way's satellites, which DR11 resolves into stars.
MAX_FIELD_ARCSEC = 5400.0
# A field of this R26 has a sky ring (1.38 to 1.84 R26) 4.6″ wide, 3 seeing
# FWHM of 1.5″, and of 184 coarse bake pixels: over MIN_SKY_PIXELS with 45 % masked.
MIN_R26 = 10.0
REGIONS = ("north", "south")
MANIFEST_FILE = "manifest.json.gz"
# The xids whose catalogue ids are PGC numbers, in the order a row takes them.
PGC_LINKS = (("hecate", "pgc"), ("cosmicflows-4", "pgc"), PGC)
# The `geometry_source` of a row that gives the bake its geometry.
SHAPE_ROW = "shape row"
# The bytes of a shape row that the bake reads (`images.shape_geometry`).
SHAPE_COLUMNS = ("normal_u", "normal_v", "thickness", "bulge", "type", "flags")
# The pixels as the bake credits them: the `legacy-dr11` catalogue entry.
SURVEY: dict[str, Any] = {
    "survey": "legacy-dr11",
    "zero_points": dict.fromkeys(legacy.BANDS, legacy.ZERO_POINT),
    "source": "Legacy Surveys DR11",
    "credit": "Legacy Surveys / D. Lang (Perimeter Institute)",
    "license": "CC BY 4.0",
    "credit_url": "https://www.legacysurvey.org/acknowledgment/",
}
# SGA-2020's per-group products under the galaxy-structure downloads:
# <GROUP_RA, whole degrees, 3 digits>/<GROUP_NAME>/<GROUP_NAME>-largegalaxy-*.
SGA_PRODUCTS = "sga-2020-products"
# Its group mosaics are the Legacy Surveys DR9 images, in nanomaggies.
SGA_SURVEY: dict[str, Any] = {
    "survey": "sga-2020",
    "zero_points": dict.fromkeys(legacy.BANDS, legacy.ZERO_POINT),
    "source": "Siena Galaxy Atlas 2020 (Legacy Surveys DR9)",
    "credit": "Legacy Surveys / Siena Galaxy Atlas (Moustakas et al. 2023)",
    "license": "CC BY 4.0",
    "credit_url": "https://www.legacysurvey.org/sga/sga2020/",
}
# A large early type of SGA-2020: Tractor Sérsic index, observed g − r within
# SB26 and R26 (arcsec) at least these. On the A/B set the group sky took
# 0.07-0.19 mag of halo from these and their group members, about 0.01 mag
# from smaller early types.
EARLY_SERSIC = 3.0
EARLY_G_R = 0.75
HALO_R26_ARCSEC = 45.0
FIXED_IMAGES = (
    Path(__file__).parents[2] / "constants" / "galaxies" / "fixed_images.yaml"
)
# The furthest neighbour of a fixed image's entry. It is past the
# half-diagonal of each fixed image (M 31's mosaic: 20,715″); the bake refuses
# an image that reaches further.
NEIGHBOUR_REACH_ARCSEC = 21600.0


@dataclass(frozen=True)
class Selection:
    """Galaxies to field: node ID, name, PGC number (0 for none), centre
    (deg), redshift, R26 (arcsec) and where R26 is from (`sga-2020`, the
    row's shape source or `none`), SGA-2020 entry
    (GALAXY, None where none is at the centre), shape row (SHAPE_COLUMNS),
    where the row's geometry is from, whether Salo et al. 2015 flag it near
    edge-on, the row's axis ratio and position angle (deg; NaN where none),
    whether it is of the first set, and the folder of the SGA-2020 group
    mosaic it takes (under the galaxy-structure downloads; None for DR11
    bricks)."""

    id: np.ndarray
    name: np.ndarray
    pgc: np.ndarray
    ra: np.ndarray
    dec: np.ndarray
    z: np.ndarray
    r26: np.ndarray
    r26_source: np.ndarray
    sga2020: list[str | None]
    shape: dict[str, np.ndarray]
    geometry_source: np.ndarray
    edge_on: np.ndarray
    axis_ratio: np.ndarray
    position_angle: np.ndarray
    first: np.ndarray
    sga_mosaic: list[str | None]


class Bricks:
    """The bricks of a release: primary boxes, and the region that covers
    each, by index into `name` (-1 none, else into REGIONS)."""

    def __init__(self, directory: Path) -> None:
        with fits.open(directory / "survey-bricks.fits.gz") as hdus:
            table = hdus[1].data
            self.name = np.char.strip(np.asarray(table["BRICKNAME"]).astype(str))
            self.box = np.stack(
                [np.asarray(table[c], float) for c in ("RA1", "RA2", "DEC1", "DEC2")],
                1,
            )
        at = {name: k for k, name in enumerate(self.name)}
        self.region = np.full(len(self.name), -1, np.int8)
        for code in (1, 0):
            region = REGIONS[code]
            path = directory / f"survey-bricks-dr11-{region}.fits.gz"
            with fits.open(path) as hdus:
                table = hdus[1].data
                covered = (np.asarray(table["nexp_g"]) > 0) & (
                    np.asarray(table["nexp_r"]) > 0
                )
                names = np.char.strip(np.asarray(table["brickname"]).astype(str))
            self.region[[at[n] for n in names[covered]]] = code
        rows = np.unique(self.box[:, 2])
        self._row_dec = rows
        self._rows = []
        for dec in rows:
            k = np.flatnonzero(self.box[:, 2] == dec)
            self._rows.append(k[np.argsort(self.box[k, 0])])

    def centre(self, ra: float, dec: float) -> int:
        row = self._rows[int(np.searchsorted(self._row_dec, dec, "right")) - 1]
        k = int(np.searchsorted(self.box[row, 0], ra, "right")) - 1
        return int(row[k % len(row)])

    def field(self, ra: float, dec: float, half_arcsec: float) -> np.ndarray:
        """The bricks whose primary box meets the square of `half_arcsec` about
        (ra, dec)."""
        h = half_arcsec / 3600
        span = h / np.cos(np.radians(min(abs(dec) + h, 89.0)))
        lo, hi = np.searchsorted(self._row_dec, [dec - h - 0.25, dec + h])
        found = []
        for row in self._rows[max(lo, 0) : hi + 1]:
            box = self.box[row]
            if not (box[0, 3] > dec - h and box[0, 2] < dec + h):
                continue
            west = (box[:, 0] - ra + 180) % 360 - 180
            east = (box[:, 1] - ra + 180) % 360 - 180
            # A box that wraps through 180° from the centre is on the far side.
            found.append(
                row[(east > -span) & (west < span) & ~((west > 0) & (east < 0))]
            )
        return np.concatenate(found) if found else np.zeros(0, int)


def field_half(r26_arcsec: float) -> float:
    """The half-side (arcsec) of the field of a galaxy of R26 `r26_arcsec`."""
    return FIELD_SHARE * max(r26_arcsec, MIN_R26)


def field(bricks: Bricks, ra: float, dec: float, half_arcsec: float) -> dict:
    """The bricks of the square of `half_arcsec` about (ra, dec): `bricks`,
    [region, brick] of each that a region covers; `missing`, those that none
    covers; `region`, the one region of the covered bricks, `mixed` for two,
    `none` for no brick."""
    hit = bricks.field(ra, dec, half_arcsec)
    covered = hit[bricks.region[hit] >= 0]
    regions = sorted({REGIONS[c] for c in bricks.region[covered]})
    return {
        "region": regions[0] if len(regions) == 1 else ("mixed" if regions else "none"),
        "bricks": [[REGIONS[bricks.region[k]], str(bricks.name[k])] for k in covered],
        "missing": [str(n) for n in bricks.name[hit[bricks.region[hit] < 0]]],
    }


def fields(
    selection: Selection,
    bricks: Bricks,
    fixed: Mapping[int, dict] | None = None,
) -> tuple[list[dict], dict[str, int]]:
    """The bake entry of each galaxy: its fixed image's (`fixed`, by PGC
    number; `fixed_images` when None), else where DR11 covers its centre and
    its field is at most MAX_FIELD_ARCSEC, its SGA-2020 group mosaic with that
    field for the fallback, else its field's bricks. Also the counts of the
    galaxies it leaves out, of the fixed images and of the group mosaics."""
    fixed = fixed_images() if fixed is None else fixed
    out = []
    counts = {
        "outside DR11": 0,
        "field over MAX_FIELD_ARCSEC": 0,
        "fixed image": 0,
        "group mosaic": 0,
    }
    for i in range(len(selection.name)):
        ra, dec = float(selection.ra[i]), float(selection.dec[i])
        row = {
            "id": int(selection.id[i]),
            "name": str(selection.name[i]),
            "pgc": int(selection.pgc[i]),
            "ra": ra,
            "dec": dec,
            "z": float(selection.z[i]),
            "r26_arcsec": round(float(selection.r26[i]), 2),
            "r26_source": str(selection.r26_source[i]),
            "sga2020": selection.sga2020[i],
            "shape": {c: int(selection.shape[c][i]) for c in SHAPE_COLUMNS},
            "geometry_source": str(selection.geometry_source[i]),
            "edge_on": bool(selection.edge_on[i]),
        }
        if row["pgc"] in fixed:
            image = fixed[row["pgc"]]
            if "frames" in image:
                body = round(sdss.BODY_R26 * float(selection.r26[i]), 1)
                image = image | {"body": [body, *_orientation(selection, i)]}
            out.append(row | image | {"neighbours": _neighbours(selection, i)})
            counts["fixed image"] += 1
            continue
        centre = int(bricks.region[bricks.centre(ra, dec)])
        if centre < 0:
            counts["outside DR11"] += 1
            continue
        half = field_half(float(selection.r26[i]))
        if half > MAX_FIELD_ARCSEC:
            counts["field over MAX_FIELD_ARCSEC"] += 1
            continue
        row |= {"field_arcsec": round(half, 2)}
        folder = selection.sga_mosaic[i]
        if folder is None:
            out.append(row | field(bricks, ra, dec, half))
            continue
        stem = f"{folder}/{Path(folder).name}-largegalaxy-"
        out.append(
            row
            | SGA_SURVEY
            | {
                "images": {b: f"{stem}image-{b}.fits.fz" for b in legacy.BANDS},
                "maskbits": f"{stem}maskbits.fits.fz",
                "tractor": f"{stem}tractor.fits",
                "region": REGIONS[centre],
            }
        )
        counts["group mosaic"] += 1
    return out, counts


def fixed_images(path: Path = FIXED_IMAGES) -> dict[int, dict]:
    """The fixed image of each galaxy that has one (FIXED_IMAGES), by PGC
    number: the fields of its bake entry, its files named under the
    `galaxy-structure` downloads. The pixels are SDSS frames where the entry
    gives their `bin`, else its `images`, members of the catalogue's one
    archive."""
    catalogues = {c.key: c for c in load_catalogues("galaxy-structure")}
    found = {}
    for given in yaml.safe_load(path.read_text()):
        pgc = int(given["pgc"])
        pixels = catalogues[given["pixels"]]
        image = {
            "survey": pixels.key,
            "source": given["source"],
            "credit": given["credit"],
            "license": given["license"],
            "credit_url": pixels.terms_url,
            "distribution": pixels.distribution,
            "gaia_sources": [
                f"{key}/{remote.name}"
                for key in given["stars"]
                for remote in catalogues[key].urls
            ],
        }
        if ("bin" in given) == ("images" in given):
            raise ValueError(f"PGC {pgc}: give `bin` or `images`")
        if "bin" in given:
            image |= {
                "frames": pixels.key,
                "bin": int(given["bin"]),
                "zero_points": dict.fromkeys(sdss.BANDS, sdss.ZERO_POINT),
            }
        else:
            if len(pixels.urls) != 1:
                raise ValueError(f"PGC {pgc}: `{pixels.key}` is not one archive")
            image |= {
                "archive": f"{pixels.key}/{pixels.urls[0].name}",
                "images": dict(given["images"]),
                "ps1_sources": None,
                "zero_points": dict.fromkeys(given["images"], given["zero_point"]),
            }
        found[pgc] = image
    return found


def _orientation(selection: Selection, k: int) -> tuple[float, float]:
    """Galaxy `k`'s axis ratio and position angle, a circle where its row
    lacks either."""
    ratio, angle = selection.axis_ratio[k], selection.position_angle[k]
    if np.isfinite(ratio) and np.isfinite(angle):
        return round(float(ratio), 3), round(float(angle), 1)
    return 1.0, 0.0


def _neighbours(selection: Selection, i: int) -> list:
    """The galaxies of the set within NEIGHBOUR_REACH_ARCSEC of galaxy `i`,
    but it: centre (deg), D26 (arcmin), axis ratio and position angle. A
    galaxy with no size is left out."""
    apart = sky.separation(
        selection.ra, selection.dec, selection.ra[i], selection.dec[i]
    )
    near = np.flatnonzero(
        (apart < NEIGHBOUR_REACH_ARCSEC)
        & (selection.id != selection.id[i])
        & (selection.r26_source != "none")
    )
    return [
        [
            round(float(selection.ra[k]), 6),
            round(float(selection.dec[k]), 6),
            round(float(selection.r26[k]) / 30, 3),
            *_orientation(selection, k),
        ]
        for k in near
    ]


def _d25(table: pa.Table) -> np.ndarray:
    """The D25 (arcmin) of each row, NaN with no diameter."""
    source = table["shape_source"].to_numpy(zero_copy_only=False)
    per = np.array(
        [galaxy_tree.HALF_LIGHT_PER_RADIUS.get(s, np.nan) for s in source], float
    )
    return floats(table, "diameter") * galaxy_tree.HALF_LIGHT_PER_RADIUS[HECATE] / per


def dr11_halos(
    sersic: np.ndarray, g_r: np.ndarray, r26_arcsec: np.ndarray, group: np.ndarray
) -> np.ndarray:
    """Which SGA-2020 galaxies take DR11 bricks over their group mosaic: the
    large early types (EARLY_SERSIC, EARLY_G_R, HALO_R26_ARCSEC) and the
    members of their groups."""
    early = (
        (sersic >= EARLY_SERSIC) & (g_r >= EARLY_G_R) & (r26_arcsec >= HALO_R26_ARCSEC)
    )
    return np.isin(group, group[early])


@dataclass(frozen=True)
class _Atlas:
    """SGA-2020's galaxies: GALAXY, PGC, centre (deg), D26 (arcmin), the
    folder of their group's products (SGA_PRODUCTS), whether they take DR11
    bricks (`dr11_halos`, or a group with no GROUP_PRIMARY row, which has no
    products), and a tree of their centres."""

    galaxy: np.ndarray
    pgc: np.ndarray
    ra: np.ndarray
    dec: np.ndarray
    d26: np.ndarray
    folder: np.ndarray
    dr11: np.ndarray
    tree: KDTree

    @classmethod
    def read(cls, path: Path) -> _Atlas:
        with fits.open(path, memmap=True) as hdus:
            table, tractor = hdus["ELLIPSE"].data, hdus["TRACTOR"].data
            g, r = (np.asarray(table[f"{b}_MAG_SB26"], float) for b in "GR")
            group = np.char.strip(np.asarray(table["GROUP_NAME"]).astype(str))
            group_ra = np.asarray(table["GROUP_RA"], float).astype(int)
            d26 = np.asarray(table["D26"], float)
            ra, dec = np.asarray(table["RA"], float), np.asarray(table["DEC"], float)
            primary = np.asarray(table["GROUP_PRIMARY"], bool)
            return cls(
                galaxy=np.char.strip(np.asarray(table["GALAXY"]).astype(str)),
                pgc=np.asarray(table["PGC"]).astype(np.int64),
                ra=ra,
                dec=dec,
                d26=d26,
                folder=np.array(
                    [f"{SGA_PRODUCTS}/{a:03d}/{n}" for a, n in zip(group_ra, group)]
                ),
                dr11=dr11_halos(
                    np.asarray(tractor["SERSIC"], float),
                    np.where((g > 0) & (r > 0), g - r, np.nan),
                    d26 * 30,
                    group,
                )
                | ~np.isin(group, group[primary]),
                tree=KDTree(_unit(ra, dec)),
            )

    def _own(self) -> np.ndarray:
        return np.maximum(images.OWN_ARCSEC, images.OWN_SHARE * self.d26 * 30)

    def near(self, ra: np.ndarray, dec: np.ndarray) -> np.ndarray:
        """Whether an entry may be at each centre: one within the largest
        radius of `at_centres`. A row with no centre has none."""
        found = np.isfinite(ra) & np.isfinite(dec)
        apart, _ = self.tree.query(
            _unit(ra[found], dec[found]),
            distance_upper_bound=float(_chord(self._own().max())),
        )
        found[found] = np.isfinite(apart)
        return found

    def at_centres(
        self, pgc: np.ndarray, ra: np.ndarray, dec: np.ndarray
    ) -> np.ndarray:
        """The entry at each centre by its own rule (`images.atlas_field`):
        the one of the same PGC number, else the nearest; -1 where none."""
        own_radius = self._own()
        found = np.full(len(pgc), -1)
        for i, near in enumerate(
            self.tree.query_ball_point(_unit(ra, dec), _chord(own_radius.max()))
        ):
            near = np.array(near, int)
            if not near.size:
                continue
            apart = sky.separation(self.ra[near], self.dec[near], ra[i], dec[i])
            own = apart < own_radius[near]
            near, apart = near[own], apart[own]
            if not near.size:
                continue
            same = near[self.pgc[near] == pgc[i]] if pgc[i] else near[:0]
            found[i] = int(same[0]) if same.size else int(near[np.argmin(apart)])
        return found


def _unit(ra: np.ndarray, dec: np.ndarray) -> np.ndarray:
    r, d = np.radians(ra), np.radians(dec)
    return np.stack([np.cos(d) * np.cos(r), np.cos(d) * np.sin(r), np.sin(d)], -1)


def _chord(arcsec: np.ndarray | float) -> np.ndarray:
    return 2 * np.sin(np.radians(np.asarray(arcsec) / 3600) / 2)


def _edge_on(salo_file: Path, ra: np.ndarray, dec: np.ndarray) -> np.ndarray:
    """Whether Salo et al. 2015 flag each galaxy near edge-on: the galaxy
    nearest a flagged one, within its outer isophote."""
    found = np.zeros(len(ra), bool)
    if not len(ra):
        return found
    tree = KDTree(_unit(ra, dec))
    for at_ra, at_dec, outer in salo.edge_on(salo_file):
        apart, k = tree.query(_unit(np.array(at_ra), np.array(at_dec)))
        found[k] |= bool(apart < _chord(outer))
    return found


def from_rows(
    registry: Registry,
    sga2020_file: Path,
    salo_file: Path,
    home: int | None,
    maps: Mapping[str, np.ndarray] | None = None,
    whole: bool = False,
) -> Selection:
    """The first set from the Redshift rows that the galaxy export draws, less
    the galaxy of the Sun (`home`), or the whole atlas where `whole`. `maps`
    is what the maps of an image tree give the rows (`images.summaries`),
    None before the first bake."""
    atlas = _Atlas.read(sga2020_file)
    kept: dict[str, list[np.ndarray]] = {
        name: []
        for name in (
            "id",
            "first",
            "ra",
            "dec",
            "z",
            "d25",
            "shape_source",
            "geometry",
            "axis_ratio",
            "position_angle",
        )
    }
    shapes: dict[str, list[np.ndarray]] = {c: [] for c in SHAPE_COLUMNS}
    links: list[tuple[np.ndarray, np.ndarray, np.ndarray]] = []
    for region in registry.table_regions(REDSHIFT.slug):
        table = galaxy_tree.read(registry, region)
        distance = floats(table, "adopted_distance")
        first = (_d25(table) > SET_D25_ARCMIN) | (
            distance <= SET_DISTANCE_MPC * PC_PER_MPC
        )
        chosen = (
            first | atlas.near(floats(table, "ra"), floats(table, "dec"))
            if whole
            else first.copy()
        )
        if home is not None:
            chosen &= table["id"].to_numpy() != home
        first = first[chosen]
        table = table.filter(pa.array(chosen))
        rows, _ = galaxy_tree.galaxy_rows(table, maps)
        drawn = render.inside_root(galaxy_tree.TREE, rows["x"], rows["y"], rows["z"])
        ids = rows["id"]
        geometry = np.full(len(ids), SHAPE_ROW, object)
        if maps is not None:
            # The export takes a map's geometry only for a row whose tilt is guessed.
            plain, _ = galaxy_tree.galaxy_rows(table)
            guessed = (plain["flags"] & structure.TILT_GUESSED) > 0
            imaged = map_sorted(maps["id"], maps["axis_ratio"], ids, np.nan)
            geometry[guessed & np.isfinite(imaged)] = images.MEASURED
        distance = floats(table, "adopted_distance")
        for name, values in (
            ("id", ids),
            ("first", first),
            ("ra", floats(table, "ra")),
            ("dec", floats(table, "dec")),
            ("z", cosmology.redshift_of_comoving(distance / PC_PER_MPC)),
            ("d25", _d25(table)),
            ("shape_source", table["shape_source"].to_numpy(zero_copy_only=False)),
            ("geometry", geometry),
            ("axis_ratio", floats(table, "axis_ratio")),
            ("position_angle", floats(table, "position_angle")),
        ):
            kept[name].append(values[drawn])
        for c in SHAPE_COLUMNS:
            shapes[c].append(rows[c][drawn])
        xids = registry.read_xids(
            region, ["catalogue", "release", "catalogue_id", "id"]
        )
        for rank, (catalogue, release) in enumerate(PGC_LINKS):
            linked = xids.filter(
                pc.and_(
                    pc.equal(xids["catalogue"], catalogue),
                    pc.equal(xids["release"], release),
                )
            )
            links.append(
                (
                    registry.live_end(linked["id"].to_numpy()),
                    np.full(linked.num_rows, rank),
                    linked["catalogue_id"].cast(pa.int64()).to_numpy(),
                )
            )
    got = {name: np.concatenate(parts) for name, parts in kept.items()}
    got |= {f"shape.{c}": np.concatenate(parts) for c, parts in shapes.items()}
    got["pgc"] = _pgc(got["id"], links)
    got["at"] = atlas.at_centres(got["pgc"], got["ra"], got["dec"])
    # The whole atlas adds only the galaxies with an entry at the centre.
    keep = got["first"] | (got["at"] >= 0)
    got = {name: values[keep] for name, values in got.items()}
    ids, pgc, at, first = got["id"], got["pgc"], got["at"], got["first"]
    ra, dec, d25 = got["ra"], got["dec"], got["d25"]
    sga2020 = [str(atlas.galaxy[k]) if k >= 0 else None for k in at]
    d26 = np.where(at >= 0, atlas.d26[at], np.nan)
    sga_mosaic = [
        str(atlas.folder[k]) if k >= 0 and not f and not atlas.dr11[k] else None
        for k, f in zip(at, first)
    ]
    # Over the first set, so that its fields stay those of its bake.
    measured = first & np.isfinite(d26) & (d26 > 0) & (d25 > 0)
    ratio = float(np.median(d26[measured] / d25[measured]))
    from_sga = np.isfinite(d26) & (d26 > 0)
    r26 = np.where(from_sga, d26, d25 * ratio) * 30
    sized = np.isfinite(r26)
    edge_on = _edge_on(salo_file, ra, dec)
    geometry = got["geometry"]
    logger.info(
        "set: %d galaxies (%d of the first set, %d on a group mosaic),"
        " %d with a PGC number, %d with SGA-2020 at the centre;"
        " D26/D25 %.3f over %d; %d near edge-on; %d with the geometry of the map",
        len(ids),
        int(first.sum()),
        sum(1 for m in sga_mosaic if m),
        int((pgc > 0).sum()),
        int(from_sga.sum()),
        ratio,
        int(measured.sum()),
        int(edge_on.sum()),
        int((geometry == images.MEASURED).sum()),
    )
    return Selection(
        id=ids,
        name=np.array([f"PGC{p}" if p else f"ID{i}" for p, i in zip(pgc, ids)]),
        pgc=pgc,
        ra=ra,
        dec=dec,
        z=got["z"],
        r26=np.where(sized, r26, NO_SIZE_R26),
        r26_source=np.where(
            from_sga, "sga-2020", np.where(sized, got["shape_source"], "none")
        ),
        sga2020=sga2020,
        shape={c: got[f"shape.{c}"] for c in SHAPE_COLUMNS},
        geometry_source=geometry,
        edge_on=edge_on,
        axis_ratio=got["axis_ratio"],
        position_angle=got["position_angle"],
        first=first,
        sga_mosaic=sga_mosaic,
    )


def _pgc(
    ids: np.ndarray, links: list[tuple[np.ndarray, np.ndarray, np.ndarray]]
) -> np.ndarray:
    """The PGC number of each of `ids`, 0 for none: of the links (ID, rank in
    PGC_LINKS, PGC number), the first rank's, the lowest of a rank."""
    linked, rank, number = (np.concatenate(part) for part in zip(*links))
    order = np.lexsort((number, rank, linked))
    linked, number = linked[order], number[order]
    first = np.r_[True, linked[1:] != linked[:-1]]
    return map_sorted(linked[first], number[first], ids, 0).astype(np.int64)


def write(entries: list[dict], out: Path, token: str) -> int:
    """Write under `out` the bake manifest of the entries, with `token`, and
    the brick list; returns its length."""
    out.mkdir(parents=True, exist_ok=True)
    with gzip.open(out / MANIFEST_FILE, "wt", encoding="ascii") as f:
        json.dump(
            [e | ({} if "survey" in e else SURVEY) | {"token": token} for e in entries],
            f,
            separators=(",", ":"),
        )
    lines = sorted(
        {f"{region} {brick}" for e in entries for region, brick in e.get("bricks", ())}
    )
    with gzip.GzipFile(out / BRICK_LIST.name, "wb", mtime=0) as f:
        f.write(("\n".join(lines) + "\n").encode("ascii"))
    return len(lines)
