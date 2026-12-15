"""The galaxies that get a level-2 image, their fields and the bricks they need.

The set is every galaxy of the galaxy export (`galaxy_tree`) whose D25 is
over SET_D25_ARCMIN or whose adopted distance is within SET_DISTANCE_MPC,
less the galaxy of the Sun. A row's D25 is its `diameter` at the ratio to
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
field with the survey of its pixels (SURVEY), and each with the bake's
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
SURVEY = {
    "survey": "legacy-dr11",
    "zero_points": dict.fromkeys(legacy.BANDS, legacy.ZERO_POINT),
    "source": "Legacy Surveys DR11",
    "credit": "Legacy Surveys / D. Lang (Perimeter Institute)",
    "license": "CC BY 4.0",
    "credit_url": "https://www.legacysurvey.org/acknowledgment/",
}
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
    edge-on, and the row's axis ratio and position angle (deg; NaN where
    none)."""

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
    number; `fixed_images` when None), else its field where DR11 covers its
    centre and the field is at most MAX_FIELD_ARCSEC. Also the counts of the
    galaxies it leaves out and of the fixed images."""
    fixed = fixed_images() if fixed is None else fixed
    out = []
    counts = {"outside DR11": 0, "field over MAX_FIELD_ARCSEC": 0, "fixed image": 0}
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
        if bricks.region[bricks.centre(ra, dec)] < 0:
            counts["outside DR11"] += 1
            continue
        half = field_half(float(selection.r26[i]))
        if half > MAX_FIELD_ARCSEC:
            counts["field over MAX_FIELD_ARCSEC"] += 1
            continue
        out.append(
            row | {"field_arcsec": round(half, 2)} | field(bricks, ra, dec, half)
        )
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


def _sga2020(path: Path) -> dict[str, np.ndarray]:
    with fits.open(path, memmap=True) as hdus:
        table = hdus["ELLIPSE"].data
        return {c: np.asarray(table[c]) for c in ("GALAXY", "PGC", "RA", "DEC", "D26")}


def _unit(ra: np.ndarray, dec: np.ndarray) -> np.ndarray:
    r, d = np.radians(ra), np.radians(dec)
    return np.stack([np.cos(d) * np.cos(r), np.cos(d) * np.sin(r), np.sin(d)], -1)


def _chord(arcsec: np.ndarray | float) -> np.ndarray:
    return 2 * np.sin(np.radians(np.asarray(arcsec) / 3600) / 2)


def _at_centres(
    sga2020_file: Path, pgc: np.ndarray, ra: np.ndarray, dec: np.ndarray
) -> tuple[list[str | None], np.ndarray]:
    """The SGA-2020 entry at each centre by its own rule (`images.atlas_field`):
    the one of the same PGC number, else the nearest. Its GALAXY and D26
    (arcmin), None and NaN where none."""
    sga = _sga2020(sga2020_file)
    sga_pgc = sga["PGC"].astype(np.int64)
    own_radius = np.maximum(images.OWN_ARCSEC, images.OWN_SHARE * sga["D26"] * 30)
    tree = KDTree(_unit(sga["RA"], sga["DEC"]))
    names: list[str | None] = []
    d26 = np.full(len(pgc), np.nan)
    for i, near in enumerate(
        tree.query_ball_point(_unit(ra, dec), _chord(own_radius.max()))
    ):
        near = np.array(near, int)
        if near.size:
            apart = sky.separation(sga["RA"][near], sga["DEC"][near], ra[i], dec[i])
            own = apart < own_radius[near]
            near, apart = near[own], apart[own]
        if not near.size:
            names.append(None)
            continue
        same = near[sga_pgc[near] == pgc[i]] if pgc[i] else near[:0]
        k = int(same[0]) if same.size else int(near[np.argmin(apart)])
        names.append(str(sga["GALAXY"][k]).strip())
        d26[i] = float(sga["D26"][k])
    return names, d26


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
) -> Selection:
    """The set from the Redshift rows that the galaxy export draws, less the
    galaxy of the Sun (`home`). `maps` is what the maps of an image tree
    give the rows (`images.summaries`), None before the first bake."""
    kept: dict[str, list[np.ndarray]] = {
        name: []
        for name in (
            "id",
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
        chosen = (_d25(table) > SET_D25_ARCMIN) | (
            distance <= SET_DISTANCE_MPC * PC_PER_MPC
        )
        if home is not None:
            chosen &= table["id"].to_numpy() != home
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
    ids = got["id"]
    pgc = _pgc(ids, links)
    ra, dec, d25 = got["ra"], got["dec"], got["d25"]
    sga2020, d26 = _at_centres(sga2020_file, pgc, ra, dec)
    measured = np.isfinite(d26) & (d26 > 0) & (d25 > 0)
    ratio = float(np.median(d26[measured] / d25[measured]))
    from_sga = np.isfinite(d26) & (d26 > 0)
    r26 = np.where(from_sga, d26, d25 * ratio) * 30
    sized = np.isfinite(r26)
    edge_on = _edge_on(salo_file, ra, dec)
    geometry = got["geometry"]
    logger.info(
        "set: %d galaxies, %d with a PGC number, %d with SGA-2020 at the centre;"
        " D26/D25 %.3f over %d; %d near edge-on; %d with the geometry of the map",
        len(ids),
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
        shape={c: np.concatenate(parts) for c, parts in shapes.items()},
        geometry_source=geometry,
        edge_on=edge_on,
        axis_ratio=got["axis_ratio"],
        position_angle=got["position_angle"],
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
