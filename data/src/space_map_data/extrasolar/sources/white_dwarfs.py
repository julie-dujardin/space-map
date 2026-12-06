"""The white-dwarf catalogues as ingest sources of the White-dwarf fit table.

A pass per catalogue. A row claims the Gaia DR3 id of its star, which the
star's DR4 row claims, and goes by that claim only. A row whose star the
ingest does not store is left out (`distances.StoredGaia`), and so is every
row of a star that is neither a confirmed nor a candidate white dwarf
(`constants.stars.white_dwarfs`). Each catalogue keys its stars by Gaia DR3
id (EDR3 ids are the same); a row's position is the centre of the Gaia pixel
that the id holds, good to a region for the claim.

The row that confirms a white dwarf by a spectrum mints, so its star gets an
ID also when its DR4 row never mints: the row fails the cut against spurious
stars, or has no 5σ parallax. Such a row has its DR3 id as a label
(`Source.labels`), and sets `white_dwarf_spectrum` of Point source: the star
is real, so a 5σ parallax places it also when its astrometry fails the cut
(`placement`). The other rows mint nothing and have no catalogue id.

- GENTILE_FUSILLO: Gentile Fusillo et al. 2021 (MNRAS 508, 3877; VizieR
  J/MNRAS/508/3877). The main catalogue gives each star its probability of
  being a white dwarf and its fits with pure-H and pure-He atmospheres. The
  SDSS spectra give a class by eye, also to stars of the reduced proper
  motion extension, which have no fit. A star with several spectra takes the
  class of the one with the best S/N among those that classify it.
- OBRIEN: the spectral types of the 40 pc sample (O'Brien et al. 2024, MNRAS
  527, 8687, Table A1), each from a paper on the star. The download is the one
  that `literature` reads.
- DESI: the DESI DR1 white dwarfs (Swan et al. 2026), the class of each
  primary spectrum. A star that the catalogue designates by its Gaia DR2 id
  takes the nearest DR3 source of `dr2_neighbourhood` (download
  desi_white_dwarf_gaia), and is left out without one.
- VINCENT: the classes that Vincent et al. 2024 (A&A 682, A5) give from Gaia XP
  spectra by machine learning. They come after every class of a spectrum.
"""

import logging
from collections.abc import Iterable
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as pcsv

from space_map_data.constants.stars.class_basis import CANDIDATE, CONFIRMED
from space_map_data.constants.stars.white_dwarfs import (
    MIN_PWD,
    UNCLASSIFIED,
    WHITE_DWARF,
    alone,
)
from space_map_data.download.cds import README, read_fixed_width
from space_map_data.download.providers.stars import obrien_white_dwarfs
from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.exoplanets.hosts import read_neighbours
from space_map_data.extrasolar.sources.distances import StoredGaia
from space_map_data.extrasolar.sources.gaia import DR3, id_claims
from space_map_data.extrasolar.sources.wikidata import gaia_position
from space_map_data.extrasolar.tables import (
    DESI_DR1_WHITE_DWARFS,
    GENTILE_FUSILLO_2021,
    OBRIEN_2024,
    VINCENT_2024,
    WHITE_DWARF_FIT,
)
from space_map_data.utils.arrays import find_sorted
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR, SOURCES_STARS_DIR

logger = logging.getLogger(__name__)

GENTILE_FUSILLO = Source(
    name=GENTILE_FUSILLO_2021,
    catalogue="gentile-fusillo",
    release="2021",
    home=1,
    labels=True,
)
OBRIEN = Source(
    name=OBRIEN_2024, catalogue="obrien", release="2024", home=1, labels=True
)
DESI = Source(
    name=DESI_DR1_WHITE_DWARFS,
    catalogue="desi-white-dwarfs",
    release="dr1",
    home=1,
    labels=True,
)
VINCENT = Source(name=VINCENT_2024, catalogue="vincent", release="2024", home=1)
# In the source order of the spectral class.
SOURCES = (OBRIEN, GENTILE_FUSILLO, DESI, VINCENT)
SPECTRA = SOURCES[:3]

REMNANTS_DIR = SOURCES_CATALOGUES_DIR / "stellar-remnants"
GENTILE_FUSILLO_DIR = REMNANTS_DIR / "gentile-fusillo-2021"
MAIN_FILE, SPECTRA_FILE = "maincat.dat.gz", "sdssspec.dat.gz"
OBRIEN_FILE = obrien_white_dwarfs.OUT_DIR / obrien_white_dwarfs.TABLE_FILE
DESI_FILE = REMNANTS_DIR / "desi-dr1-white-dwarfs" / "DESI_DR1_catalogue_1.0.csv.gz"
DESI_NEIGHBOURHOOD = (
    SOURCES_STARS_DIR / "desi-white-dwarf-gaia" / "dr2_neighbourhood.csv"
)
DESI_DR3, DESI_DR2 = "Gaia DR3 ", "Gaia DR2 "
VINCENT_DIR = REMNANTS_DIR / "vincent-2024"
VINCENT_FILE = "catalog.dat.gz"
INPUT_FILES = (
    GENTILE_FUSILLO_DIR / README,
    GENTILE_FUSILLO_DIR / MAIN_FILE,
    GENTILE_FUSILLO_DIR / SPECTRA_FILE,
    OBRIEN_FILE,
    DESI_FILE,
    DESI_NEIGHBOURHOOD,
    VINCENT_DIR / README,
    VINCENT_DIR / VINCENT_FILE,
)

FIT_COLUMNS = tuple(WHITE_DWARF_FIT.group("fit").names)
# The label of each fit column in the ReadMe: TeffH, e_TeffH, … MassHe.
FIT_LABELS = {"GaiaEDR3": "source_id", "Pwd": "pwd"} | {
    f"{prefix}{label}{atmosphere.title()}": f"{name}_{atmosphere}{suffix}"
    for atmosphere in ("h", "he")
    for name, label in (("teff", "Teff"), ("logg", "logg"), ("mass", "Mass"))
    for prefix, suffix in (("", ""), ("e_", "_error"))
}
CLASS = "spectral_class"
# What Gentile Fusillo et al. 2021 print for no value.
NULLS = ("---",)


def _classified(
    name: str, ids: pa.Array, classes: pa.Array, rank: pa.Array | None = None
) -> pa.Table:
    """`source_id` and `spectral_class`, sorted by id: one row per star, of
    the rows whose class classifies it the one with the highest `rank`, else
    the first."""
    # `is_in` is false for null, so a null class needs its own test.
    kept = pc.and_(
        pc.is_valid(classes),
        pc.invert(pc.is_in(classes, pa.array(sorted(UNCLASSIFIED)))),
    )
    logger.info(
        "%s: %d of %d classes classify nothing, left out",
        name,
        len(kept) - (pc.sum(kept).as_py() or 0),
        len(kept),
    )
    source_id = ids.filter(kept).to_numpy()
    worst = np.zeros(source_id.size)
    if rank is not None:
        worst = -np.nan_to_num(
            rank.filter(kept).to_numpy(zero_copy_only=False), nan=-np.inf
        )
    order = np.lexsort((worst, source_id))
    first = np.ones(order.size, bool)
    first[1:] = source_id[order][1:] != source_id[order][:-1]
    at = order[first]
    return pa.table(
        {"source_id": source_id[at], CLASS: classes.filter(kept).take(pa.array(at))}
    )


def check_inputs(paths: Iterable[Path] = INPUT_FILES) -> None:
    """Fail before the ingest starts when a white-dwarf download is missing."""
    missing = [str(path) for path in paths if not path.exists()]
    if missing:
        raise FileNotFoundError(
            f"no white-dwarf download {', '.join(missing)}: run"
            " space-map-download --sources stellar_remnant_catalogues"
            " desi_white_dwarf_gaia obrien_white_dwarfs"
        )


def read_fits(directory: Path = GENTILE_FUSILLO_DIR) -> pa.Table:
    """The main catalogue of Gentile Fusillo et al. 2021: `source_id` and
    FIT_COLUMNS, sorted by id."""
    readme = (directory / README).read_text(encoding="latin-1")
    rows = read_fixed_width(directory / MAIN_FILE, readme, FIT_LABELS, NULLS)
    rows = rows.take(pc.sort_indices(rows["source_id"]))
    return pa.table(
        {"source_id": rows["source_id"]}
        | {name: rows[name].cast(pa.float32()) for name in FIT_COLUMNS}
    )


def read_sdss(directory: Path = GENTILE_FUSILLO_DIR) -> pa.Table:
    """The SDSS class of each star of Gentile Fusillo et al. 2021 with one."""
    readme = (directory / README).read_text(encoding="latin-1")
    rows = read_fixed_width(
        directory / SPECTRA_FILE,
        readme,
        {"GaiaEDR3": "source_id", "S/N": "snr", "specClass": CLASS},
        NULLS,
    )
    return _classified(
        GENTILE_FUSILLO.name,
        rows["source_id"].combine_chunks(),
        rows[CLASS].combine_chunks(),
        rows["snr"].combine_chunks(),
    )


def read_obrien(path: Path = OBRIEN_FILE) -> pa.Table:
    """The spectral type of each white dwarf of the 40 pc sample."""
    id_column = obrien_white_dwarfs.ID_COLUMN
    class_column = obrien_white_dwarfs.CLASS_COLUMN
    rows = pcsv.read_csv(
        path,
        convert_options=pcsv.ConvertOptions(
            include_columns=[id_column, class_column],
            column_types={id_column: pa.int64(), class_column: pa.string()},
        ),
    )
    return _classified(
        OBRIEN.name,
        rows[id_column].combine_chunks(),
        pc.utf8_trim_whitespace(rows[class_column]).combine_chunks(),
    )


def _desi_primary(path: Path) -> pa.Table:
    """`designation` and `specType` of each primary spectrum."""
    rows = pcsv.read_csv(
        path,
        convert_options=pcsv.ConvertOptions(
            include_columns=["designation", "specType", "primary"],
            column_types={
                "designation": pa.string(),
                "specType": pa.string(),
                "primary": pa.bool_(),
            },
        ),
    )
    return rows.filter(rows["primary"].fill_null(False))


def _designated(rows: pa.Table, prefix: str) -> np.ndarray:
    """The Gaia id of each row designated with `prefix`, else 0."""
    designation = rows["designation"].combine_chunks()
    found = pc.starts_with(designation, prefix).fill_null(False)
    ids = pc.utf8_slice_codeunits(designation, len(prefix))
    ids = pc.if_else(found, ids, "0").cast(pa.int64())
    return ids.to_numpy(zero_copy_only=False)


def desi_dr2_ids(path: Path = DESI_FILE) -> list[int]:
    """The Gaia DR2 ids that designate stars of primary DESI spectra."""
    dr2 = _designated(_desi_primary(path), DESI_DR2)
    return sorted({int(i) for i in dr2[dr2 > 0]})


def read_desi(
    path: Path = DESI_FILE, neighbourhood: Path = DESI_NEIGHBOURHOOD
) -> pa.Table:
    """The class of the primary spectrum of each DESI DR1 white dwarf, by its
    Gaia DR3 id, or by the nearest DR3 source of its Gaia DR2 id."""
    rows = _desi_primary(path)
    dr3, dr2 = _designated(rows, DESI_DR3), _designated(rows, DESI_DR2)
    nearest = read_neighbours(neighbourhood)
    mapped = np.array([nearest.get(int(i), 0) for i in dr2], np.int64)
    ids = np.where(dr3 > 0, dr3, mapped)
    logger.info(
        "%s: %d of %d primary spectra designated by a Gaia DR2 id, %d of them"
        " with a DR3 neighbour; %d with no Gaia DR3 source, left out",
        DESI.name,
        int((dr2 > 0).sum()),
        rows.num_rows,
        int(((dr2 > 0) & (mapped > 0)).sum()),
        int((ids == 0).sum()),
    )
    found = ids > 0
    return _classified(
        DESI.name,
        pa.array(ids[found]),
        rows["specType"].combine_chunks().filter(pa.array(found)),
    )


def read_vincent(directory: Path = VINCENT_DIR) -> pa.Table:
    """The class that Vincent et al. 2024 give each white dwarf."""
    readme = (directory / README).read_text(encoding="latin-1")
    rows = read_fixed_width(
        directory / VINCENT_FILE, readme, {"GaiaDR3": "source_id", "SpType": CLASS}
    )
    return _classified(
        VINCENT.name,
        rows["source_id"].combine_chunks(),
        rows[CLASS].combine_chunks(),
    )


def _stored(rows: pa.Table, stored: StoredGaia, name: str) -> pa.Table:
    keep = stored.holds(rows["source_id"].to_numpy())
    logger.info(
        "%s: %d of %d stars are not stored, left out",
        name,
        int((~keep).sum()),
        keep.size,
    )
    return rows.filter(pa.array(keep))


def _aligned(rows: pa.Table, ids: np.ndarray, column: str) -> pa.Array:
    """`column` of `rows` (sorted by `source_id`) at each of `ids`; null where
    a star has no row."""
    at = find_sorted(rows["source_id"].to_numpy(), ids)
    return rows[column].combine_chunks().take(pa.array(at, mask=at < 0))


def _pass_rows(
    ids: np.ndarray, columns: dict[str, pa.Array], mint: np.ndarray
) -> pa.Table:
    """Pass rows of the stars `ids`. A row that mints has its id as a label."""
    ra, dec = gaia_position(ids)
    labels = pc.if_else(pa.array(mint), pa.array(ids).cast(pa.string()), None)
    return pa.table(
        {
            "catalogue_id": labels,
            "mint": pa.array(mint),
            "match_ra": pa.array(ra),
            "match_dec": pa.array(dec),
            "claims": id_claims([(*DR3, ids)]),
            **columns,
        }
    )


def engine_rows(
    stored: StoredGaia,
    gentile_fusillo: Path = GENTILE_FUSILLO_DIR,
    obrien: Path = OBRIEN_FILE,
    desi: Path = DESI_FILE,
    desi_neighbourhood: Path = DESI_NEIGHBOURHOOD,
    vincent: Path = VINCENT_DIR,
) -> list[tuple[Source, pa.Table]]:
    """The pass rows of each source of SOURCES, in that order, for the stored
    confirmed and candidate white dwarfs."""
    fits = _stored(read_fits(gentile_fusillo), stored, "Gentile Fusillo fits")
    classes = {
        OBRIEN: read_obrien(obrien),
        GENTILE_FUSILLO: read_sdss(gentile_fusillo),
        DESI: read_desi(desi, desi_neighbourhood),
        VINCENT: read_vincent(vincent),
    }
    classes = {
        source: _stored(rows, stored, source.name) for source, rows in classes.items()
    }
    ids = np.unique(
        np.concatenate(
            [fits["source_id"].to_numpy()]
            + [rows["source_id"].to_numpy() for rows in classes.values()]
        )
    )
    spectra = [_aligned(classes[source], ids, CLASS) for source in SPECTRA]
    first = np.full(ids.size, -1)
    for at, found in enumerate(spectra):
        first[(first < 0) & found.is_valid().to_numpy(zero_copy_only=False)] = at
    confirmed = alone(pc.coalesce(*spectra))
    pwd = _aligned(fits, ids, "pwd").to_numpy(zero_copy_only=False)
    candidate = (first < 0) & (np.nan_to_num(pwd, nan=0.0) > MIN_PWD)
    vincent = _aligned(classes[VINCENT], ids, CLASS).is_valid()
    keep = confirmed | candidate
    logger.info(
        "white dwarfs: %d stored stars, %d confirmed by a spectrum (%s), %d"
        " candidates (%d classed by Vincent et al. 2024), %d others left out",
        ids.size,
        int(confirmed.sum()),
        ", ".join(
            f"{source.name} {int((confirmed & (first == at)).sum())}"
            for at, source in enumerate(SPECTRA)
        ),
        int(candidate.sum()),
        int((candidate & vincent.to_numpy(zero_copy_only=False)).sum()),
        int((~keep).sum()),
    )
    logger.info(
        "white dwarfs: %d confirmed ones whose DR4 row fails the cut against"
        " spurious stars, and %d whose DR4 row has no 5σ parallax, mint by"
        " their spectrum",
        int((confirmed & stored.flagged(ids)).sum()),
        int((confirmed & stored.weak(ids)).sum()),
    )
    ids, first, confirmed, candidate = (
        ids[keep],
        first[keep],
        confirmed[keep],
        candidate[keep],
    )

    out = []
    for at, source in enumerate(SOURCES):
        own = classes[source]
        own_ids = own["source_id"].to_numpy()
        if source is GENTILE_FUSILLO:
            own_ids = np.union1d(own_ids, fits["source_id"].to_numpy())
        own_ids = np.intersect1d(own_ids, ids)
        columns = {CLASS: _aligned(own, own_ids, CLASS)}
        mine = np.zeros(own_ids.size, bool)
        if source in SPECTRA:
            index = find_sorted(ids, own_ids)
            mine = confirmed[index] & (first[index] == at)
            basis = np.full(own_ids.size, None, object)
            white_dwarf = basis.copy()
            basis[mine], white_dwarf[mine] = CONFIRMED, WHITE_DWARF
            if source is GENTILE_FUSILLO:
                basis[candidate[index]] = CANDIDATE
                white_dwarf[candidate[index]] = WHITE_DWARF
                columns |= {name: _aligned(fits, own_ids, name) for name in FIT_COLUMNS}
            columns["class_basis"] = pa.array(basis, pa.string())
            columns["class"] = pa.array(white_dwarf, pa.string())
            columns["white_dwarf_spectrum"] = pa.array(mine, mask=~mine)
        out.append((source, _pass_rows(own_ids, columns, mine)))
    return out
