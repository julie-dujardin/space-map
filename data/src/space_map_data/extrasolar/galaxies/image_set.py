"""The galaxies that get a level-2 image, their fields and the bricks they need.

The set is every galaxy whose D25 is over SET_D25_ARCMIN or that is within
SET_DISTANCE_MPC. A galaxy's field is the square of half-side FIELD_SHARE ×
R26 about it: the map reaches MAP_EDGE × R26 at
least, and the bake reads past the map for its sky. R26 is half SGA-2020's
D26 for the galaxy, else its D25 times the median ratio of the two over the
set's galaxies that have both, else NO_SIZE_R26. The field takes an R26 of
at least MIN_R26: HECATE gives some galaxies a D25 of a few arcsec or less,
and so small a field holds too little sky for the bake
(`images.MIN_SKY_PIXELS`). The bake measures the map's radius in the field,
and bakes again in the field of that radius where the map outgrows it
(`images.FieldOutgrown`): HECATE's D25 runs small for some galaxies.

A Legacy Surveys DR11 brick covers the sky in its primary box when its region
(north or south) has g and r exposures of it. Where both regions cover a
brick, the north's is taken. A galaxy is in the set's bake when the brick at
its centre is covered. A field brick that no region covers
is `missing`; a field of bricks of both regions is `mixed`, two calibrations
with a risk of a seam (`image_checks`).

`from_catalogues` builds the set from the local files: HECATE for the
positions, D25 and distances. Once a galaxy export exists, the set comes from
its rows instead (the same `Selection`, `fields` and file), and the bake
manifest adds each galaxy's ID, redshift and shape row to its field.

`write` stores the fields as `set.json.gz` and the union of their bricks as
the brick list of the `legacy-dr11` manifest entry (BRICK_LIST): one
`<region> <brick>` line each, sorted.
"""

import gzip
import json
import logging
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from astropy.io import fits
from scipy.spatial import KDTree

from space_map_data.constants.manifests.catalogues import BRICK_LIST
from space_map_data.extrasolar import sky
from space_map_data.extrasolar.galaxies import images
from space_map_data.extrasolar.galaxies.sources import hecate

logger = logging.getLogger(__name__)

SET_D25_ARCMIN = 1.0
SET_DISTANCE_MPC = 50.0
FIELD_SHARE = 1.6 * images.MAP_EDGE
NO_SIZE_R26 = 30.0
# A field of this R26 has a sky ring (1.38 to 1.84 R26) 4.6″ wide, 3 seeing
# FWHM of 1.5″, and of 184 coarse bake pixels: over MIN_SKY_PIXELS with 45 % masked.
MIN_R26 = 10.0
REGIONS = ("north", "south")
SET_FILE = "set.json.gz"
# HECATE's distance column D (Mpc), bytes 286 to 293.
HECATE_DISTANCE = (286, 293)


@dataclass(frozen=True)
class Selection:
    """Galaxies to field: name, PGC number (0 for none), centre (deg), R26
    (arcsec) and where R26 is from, and their SGA-2020 entry (GALAXY, None
    where none is at the centre)."""

    name: np.ndarray
    pgc: np.ndarray
    ra: np.ndarray
    dec: np.ndarray
    r26: np.ndarray
    r26_source: np.ndarray
    sga2020: list[str | None]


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


def fields(selection: Selection, bricks: Bricks) -> tuple[list[dict], dict[str, int]]:
    """The field of each galaxy whose centre DR11 covers, and the counts of
    those it leaves out."""
    out = []
    counts = {"outside DR11": 0}
    for i in range(len(selection.name)):
        ra, dec = float(selection.ra[i]), float(selection.dec[i])
        if bricks.region[bricks.centre(ra, dec)] < 0:
            counts["outside DR11"] += 1
            continue
        half = field_half(float(selection.r26[i]))
        out.append(
            {
                "name": str(selection.name[i]),
                "pgc": int(selection.pgc[i]),
                "ra": ra,
                "dec": dec,
                "r26_arcsec": round(float(selection.r26[i]), 2),
                "r26_source": str(selection.r26_source[i]),
                "sga2020": selection.sga2020[i],
                "field_arcsec": round(half, 2),
            }
            | field(bricks, ra, dec, half)
        )
    return out, counts


def _sga2020(path: Path) -> dict[str, np.ndarray]:
    with fits.open(path, memmap=True) as hdus:
        table = hdus["ELLIPSE"].data
        return {
            c: np.asarray(table[c])
            for c in ("GALAXY", "PGC", "RA", "DEC", "D26", "D25_LEDA")
        }


def _unit(ra: np.ndarray, dec: np.ndarray) -> np.ndarray:
    r, d = np.radians(ra), np.radians(dec)
    return np.stack([np.cos(d) * np.cos(r), np.cos(d) * np.sin(r), np.sin(d)], -1)


def from_catalogues(hecate_dir: Path, sga2020_file: Path) -> Selection:
    """The set from HECATE's D25 and distances, with SGA-2020's entry at each
    centre by its own rule (`images.atlas_field`): the one of the same PGC
    number, else the nearest."""
    lines = hecate._lines(hecate_dir)

    def column(span: tuple[int, int]) -> np.ndarray:
        return np.array([hecate._number(line[span[0] - 1 : span[1]]) for line in lines])

    pgc = np.array([int(line[0:7]) for line in lines], np.int64)
    ra, dec = column(hecate.NUMBERS["ra"]), column(hecate.NUMBERS["dec"])
    d25 = 2 * column(hecate.NUMBERS["major"])
    distance = column(HECATE_DISTANCE)
    chosen = (d25 > SET_D25_ARCMIN) | (distance <= SET_DISTANCE_MPC)
    pgc, ra, dec, d25 = pgc[chosen], ra[chosen], dec[chosen], d25[chosen]

    sga = _sga2020(sga2020_file)
    sga_pgc = sga["PGC"].astype(np.int64)
    own_radius = np.maximum(images.OWN_ARCSEC, images.OWN_SHARE * sga["D26"] * 30)
    tree = KDTree(_unit(sga["RA"], sga["DEC"]))
    reach = 2 * np.sin(np.radians(own_radius.max() / 3600) / 2)
    names: list[str | None] = []
    d26 = np.full(len(pgc), np.nan)
    for i, near in enumerate(tree.query_ball_point(_unit(ra, dec), reach)):
        near = np.array(near, int)
        if near.size:
            apart = sky.separation(sga["RA"][near], sga["DEC"][near], ra[i], dec[i])
            own = apart < own_radius[near]
            near, apart = near[own], apart[own]
        if not near.size:
            names.append(None)
            continue
        same = near[sga_pgc[near] == pgc[i]]
        k = int(same[0]) if same.size else int(near[np.argmin(apart)])
        names.append(str(sga["GALAXY"][k]).strip())
        d26[i] = float(sga["D26"][k])
    measured = np.isfinite(d26) & (d26 > 0) & (d25 > 0)
    ratio = float(np.median(d26[measured] / d25[measured]))
    logger.info(
        "set: %d galaxies; D26/D25 %.3f over %d", len(pgc), ratio, measured.sum()
    )
    from_sga = np.isfinite(d26) & (d26 > 0)
    r26 = np.where(from_sga, d26, d25 * ratio) * 30
    sized = np.isfinite(r26)
    r26 = np.where(sized, r26, NO_SIZE_R26)
    return Selection(
        name=np.array([f"PGC{p}" for p in pgc]),
        pgc=pgc,
        ra=ra,
        dec=dec,
        r26=r26,
        r26_source=np.select([from_sga, sized], ["sga-2020", "hecate"], "none"),
        sga2020=names,
    )


def write(entries: list[dict], out: Path, brick_list: Path = BRICK_LIST) -> int:
    """Write the fields under `out` and the brick list; returns its length."""
    out.mkdir(parents=True, exist_ok=True)
    with gzip.open(out / SET_FILE, "wt", encoding="ascii") as f:
        json.dump(entries, f, separators=(",", ":"))
    lines = sorted(
        {f"{region} {brick}" for e in entries for region, brick in e["bricks"]}
    )
    with gzip.GzipFile(brick_list, "wb", mtime=0) as f:
        f.write(("\n".join(lines) + "\n").encode("ascii"))
    return len(lines)
