"""The AllWISE W1 of the SDSS galaxies that no other catalogue gives a W1.

`upload_list` chooses the galaxies: the SDSS DR17 galaxies with no DESI DR1
galaxy and no HECATE or NED-LVS galaxy with a W1 within TWIN_RADIUS. A
NED-LVS row that its reader leaves out gives no W1, so it excludes no galaxy. The
provider `allwise` matches them against the AllWISE source catalogue at
IRSA. A DESI galaxy has the Tractor W1 of the deeper unWISE images, so a
DESI W1 under `desi.MIN_SNR` stays empty: in the dry run, 4.6% of such
galaxies had an AllWISE source within 2″ against 1.4% of positions moved 1°.

Each galaxy takes its nearest source within MATCH_RADIUS, when the source
has no nearer galaxy of the list (`nearest`). The W1 is the profile fit
(`w1mpro`). Against the Tractor W1 of 5,395 DESI galaxies, it misses 0.07 mag
of a galaxy under 4″ across, 0.27 at 4–6″, 0.40 at 6–8″, 0.56 at 8–12″ and
0.71 at 12–20″; the 2MASS elliptical aperture (`w1gmag`) misses 0.48 (n 53).
So a W1 is partial where AllWISE resolves the source: `ext_flg` above 0
(0.38 to 0.71 mag missed) or a profile fit with w1rchi2 of RESOLVED_RCHI2 or
more (0.30 at 2–3, 0.47 above 3).

The rows add the W1 to the galaxies of the SDSS spectra that they claim.

Licence: none stated. AllWISE is a NASA mission's catalogue at IRSA
(Caltech/IPAC, United States).
"""

import json
import logging
from dataclasses import dataclass
from itertools import chain
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
from scipy.spatial import KDTree

from space_map_data.extrasolar import sky
from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.galaxies import batches
from space_map_data.extrasolar.galaxies.cosmology import unit_vectors
from space_map_data.extrasolar.galaxies.idents import GALAXY_FAMILIES, Idents
from space_map_data.extrasolar.galaxies.sources import desi, hecate, ned_lvs, rows, sdss
from space_map_data.extrasolar.galaxies.sources.surveys import TWIN_RADIUS, FitsTable
from space_map_data.extrasolar.galaxies.tree import Parents
from space_map_data.extrasolar.tables import ALLWISE, CROSS_ID, REDSHIFT_TABLE
from space_map_data.utils.arrays import floats
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

logger = logging.getLogger(__name__)

# The provider's files (`download/providers/catalogues/allwise.py`).
DIRECTORY = SOURCES_CATALOGUES_DIR / "galaxies" / "allwise"
POSITIONS_FILE = "positions.parquet"
MATCHES_DIR = "matches"
METADATA_FILE = "metadata.json"
# Rows of a survey file read at a time. A step's records stay in the page cache
# while its columns are read.
STEP = 250_000
UPLOAD_SCHEMA = pa.schema(
    [
        pa.field("catalogue", pa.string()),
        pa.field("release", pa.string()),
        pa.field("catalogue_id", pa.string()),
        pa.field("ra", pa.float64()),
        pa.field("dec", pa.float64()),
    ]
)
_CHORD = 2 * np.sin(np.radians(TWIN_RADIUS / 3600) / 2)
# arcsec. The nearest source of 15,000 SDSS galaxies: 80% within 1″, 87% within
# 2″, 88.4% within 2.5″. Past 2.5″ its density per 0.25″ stays at 0.002–0.003
# of the galaxies (neighbours); moved 1°, 2.3% of positions find a source
# within 2.5″, so about 0.3% of the galaxies take a source by chance.
MATCH_RADIUS = 2.5
# The S/N under which an AllWISE W1 is an upper limit.
MIN_SNR = 3.0
# The first letter of `cc_flags` (band 1) of a source that is likely an
# artefact: a diffraction spike, persistence, a halo or a ghost.
ARTEFACTS = frozenset("DPHO")
# The reduced χ² of the profile fit from which the source is resolved.
RESOLVED_RCHI2 = 2.0
SOURCE = Source(
    name=ALLWISE,
    catalogue="allwise",
    release="designation",
    home=REDSHIFT_TABLE,
    permanent=False,
    labels=True,
)
MATCH_COLUMNS = (
    "n",
    "designation",
    "ra",
    "dec",
    "w1mpro",
    "w1sigmpro",
    "w1snr",
    "w1rchi2",
    "ext_flg",
    "cc_flags",
)


def _near(tree: KDTree, ra: np.ndarray, dec: np.ndarray, step: int) -> np.ndarray:
    """The points of `tree` within TWIN_RADIUS of a position of `ra`, `dec`."""
    found = [np.zeros(0, np.int64)]
    for start in range(0, ra.size, step):
        hits = tree.query_ball_point(
            unit_vectors(ra[start : start + step], dec[start : start + step]), _CHORD
        )
        found.append(np.fromiter(chain.from_iterable(hits), np.int64))
    return np.unique(np.concatenate(found))


def _sdss(path: Path, step: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    table = FitsTable.open(path)
    select = sdss.Selection()
    ids, ra, dec = [], [], []
    for start in range(0, len(table), step):
        at = start + np.flatnonzero(
            select(table, slice(start, min(start + step, len(table))))
        )
        ids.append(sdss.specobjids(table.read("SPECOBJID", at)).astype(str))
        ra.append(table.read(sdss.LAYOUT.ra, at).astype(float))
        dec.append(table.read(sdss.LAYOUT.dec, at).astype(float))
    select.log()
    return np.concatenate(ids), np.concatenate(ra), np.concatenate(dec)


def _desi_positions(path: Path, step: int) -> tuple[np.ndarray, np.ndarray]:
    table = FitsTable.open(path)
    select = desi.Selection()
    ra, dec = [], []
    for start in range(0, len(table), step):
        at = start + np.flatnonzero(
            select(table, slice(start, min(start + step, len(table))))
        )
        ra.append(table.read(desi.LAYOUT.ra, at).astype(float))
        dec.append(table.read(desi.LAYOUT.dec, at).astype(float))
    select.log()
    return np.concatenate(ra), np.concatenate(dec)


def _w1_positions(ned_path: Path, hecate_dir: Path) -> tuple[np.ndarray, np.ndarray]:
    """The positions of the HECATE galaxies and the kept NED-LVS rows with a W1."""
    ned = ned_lvs.read(ned_path)
    with_w1 = np.isfinite(ned["m_W1"])
    ned_ra, ned_dec = ned["ra"][with_w1], ned["dec"][with_w1]
    del ned
    lines = rows.read_lines(hecate_dir / "hecate.dat.gz")
    w1 = rows.numbers(lines, *hecate.NUMBERS["w1"])
    found = np.isfinite(w1)
    return (
        np.concatenate([ned_ra, rows.numbers(lines, *hecate.NUMBERS["ra"])[found]]),
        np.concatenate([ned_dec, rows.numbers(lines, *hecate.NUMBERS["dec"])[found]]),
    )


def upload_list(
    sdss_path: Path = sdss.PATH,
    desi_path: Path = desi.PATH,
    ned_path: Path = ned_lvs.PATH,
    hecate_dir: Path = hecate.DIRECTORY,
    step: int = STEP,
) -> pa.Table:
    """The galaxies to match, as UPLOAD_SCHEMA rows in sky-region order."""
    ids, ra, dec = _sdss(sdss_path, step)
    tree = KDTree(unit_vectors(ra, dec))
    held = np.zeros(ids.size, bool)
    for name, (other_ra, other_dec) in (
        ("DESI galaxy", _desi_positions(desi_path, step)),
        ("HECATE or NED-LVS galaxy with a W1", _w1_positions(ned_path, hecate_dir)),
    ):
        near = _near(tree, other_ra, other_dec, step)
        logger.info(
            "AllWISE upload: %d of %d SDSS galaxies are within %g″ of a %s",
            near.size,
            ids.size,
            TWIN_RADIUS,
            name,
        )
        held[near] = True
    del tree
    logger.info(
        "AllWISE upload: %d of %d SDSS galaxies have no W1 from another catalogue",
        int((~held).sum()),
        ids.size,
    )
    keep = ~held
    order, _ = batches.region_order(ra[keep], dec[keep])
    return pa.table(
        {
            "catalogue": [sdss.SOURCE.catalogue] * order.size,
            "release": [sdss.SOURCE.release] * order.size,
            "catalogue_id": ids[keep][order],
            "ra": ra[keep][order],
            "dec": dec[keep][order],
        },
        schema=UPLOAD_SCHEMA,
    )


def nearest(
    matches: pa.Table, ra: np.ndarray, dec: np.ndarray, radius: float = MATCH_RADIUS
) -> pa.Table:
    """The match of each galaxy: its nearest source within `radius`, when it
    is the source's nearest galaxy. `ra`, `dec` are the galaxies' positions
    by row `n`. Adds the separation in arcsec (`separation`)."""
    n = matches["n"].to_numpy()
    names = matches["designation"].to_numpy(zero_copy_only=False)
    sep = sky.separation(ra[n], dec[n], floats(matches, "ra"), floats(matches, "dec"))
    inside = np.flatnonzero(sep <= radius)
    own = _nearest_of(inside, n, sep)
    kept = np.intersect1d(own, _nearest_of(inside, names, sep))
    if own.size > kept.size:
        logger.info(
            "AllWISE: %d galaxies have a nearest source that is nearer another"
            " galaxy, so they take no W1",
            own.size - kept.size,
        )
    return matches.take(pa.array(kept)).append_column("separation", pa.array(sep[kept]))


def _nearest_of(at: np.ndarray, keys: np.ndarray, sep: np.ndarray) -> np.ndarray:
    """The row of `at` with the smallest `sep` of each value of `keys`."""
    order = at[np.lexsort((sep[at], keys[at]))]
    if not order.size:
        return order
    return order[np.r_[True, keys[order][1:] != keys[order][:-1]]]


def w1(matched: pa.Table) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The W1 in Vega mag, its error and whether it is partial; NaN where
    the source gives no W1 that counts."""
    mag, error = floats(matched, "w1mpro"), floats(matched, "w1sigmpro")
    ext = matched["ext_flg"].to_numpy(zero_copy_only=False)
    flags = matched["cc_flags"].to_pylist()
    artefact = np.array([bool(f) and f[0] in ARTEFACTS for f in flags], bool)
    faint = ~(floats(matched, "w1snr") >= MIN_SNR)
    counts = ~artefact & ~faint
    partial = (ext > 0) | (floats(matched, "w1rchi2") >= RESOLVED_RCHI2)
    logger.info(
        "AllWISE: of %d matched sources, %d give a W1, %d of them partial;"
        " left out: %d artefacts, %d under S/N %g",
        matched.num_rows,
        int(counts.sum()),
        int((counts & partial).sum()),
        int(artefact.sum()),
        int((~artefact & faint).sum()),
        MIN_SNR,
    )
    return np.where(counts, mag, np.nan), np.where(counts, error, np.nan), partial


@dataclass
class Allwise:
    """The W1 that AllWISE gives the galaxies of the upload list."""

    directory: Path = DIRECTORY
    source: Source = SOURCE
    families: frozenset[str] = GALAXY_FAMILIES

    def names(self) -> pa.Array:
        return pa.array([], pa.string())

    def batches(self, idents: Idents) -> list[pa.Table]:
        positions = pq.read_table(self.directory / POSITIONS_FILE)
        # Only whole batches: a `.part` file is one that the provider still writes.
        files = sorted((self.directory / MATCHES_DIR).glob("*.parquet"))
        metadata = self.directory / METADATA_FILE
        if not (metadata.exists() and json.loads(metadata.read_text()).get("complete")):
            logger.warning(
                "AllWISE: the download is not complete, so only %d batches of"
                " matches give a W1",
                len(files),
            )
        if not files:
            return []
        matched = nearest(
            pa.concat_tables(
                [pq.read_table(f, columns=list(MATCH_COLUMNS)) for f in files]
            ),
            floats(positions, "ra"),
            floats(positions, "dec"),
        )
        mag, error, partial = w1(matched)
        keep = np.isfinite(mag)
        matched = matched.filter(pa.array(keep))
        galaxy = positions.take(pa.array(matched["n"].to_numpy()))
        logger.info(
            "AllWISE: %d of %d uploaded galaxies take a W1",
            matched.num_rows,
            positions.num_rows,
        )
        count = matched.num_rows
        claims = pa.StructArray.from_arrays(
            [
                galaxy[name].combine_chunks()
                for name in ("catalogue", "release", "catalogue_id")
            ],
            fields=list(CROSS_ID),
        )
        return [
            rows.staged(
                self.source,
                {
                    "catalogue_id": matched["designation"],
                    "mint": np.zeros(count, bool),
                    "match_ra": galaxy["ra"],
                    "match_dec": galaxy["dec"],
                    "claims": pa.ListArray.from_arrays(
                        pa.array(np.arange(count + 1, dtype=np.int32)), claims
                    ),
                    "w1_mag": mag[keep],
                    "w1_mag_error": error[keep],
                    "w1_partial": partial[keep],
                },
                None,
                None,
            )
        ]

    def parents(self) -> list[Parents]:
        return []
