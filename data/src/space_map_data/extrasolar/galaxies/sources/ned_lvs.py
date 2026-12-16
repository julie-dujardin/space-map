"""The NED Local Volume Sample (NED-LVS) as a galaxy source.

NED-LVS (Cook et al. 2023; version 2026-04-24) lists the 2.1 M objects of NED
within 1000 Mpc. Each row gives NED's name, the position, the object type,
NED's fiducial heliocentric redshift with its technique and a flag for an
unreliable value, the redshift-independent distance with its method, the
major-axis diameter with its axis ratio and angle, and the 2MASS and WISE
magnitudes. The redshift-independent distance is the weighted average of the
primary indicators, else of the secondary ones (`Wavg` when it averages two
or more methods).

A row is kept when it is a galaxy (type G) and has a spectroscopic redshift
that NED does not flag, or a redshift-independent distance. Pairs and
triples are groups, so they are left out, and so are photometric redshifts.
Two more redshifts count as flagged. A redshift of exactly 0 with no
uncertainty is no measurement (Cook et al. 2023, App. A.2.2, who flag those
that they inspected). A DESI redshift under `surveys.MIN_VELOCITY` is left
out as in the DESI reader: the 1,119 such rows are mostly Redrock's galaxy
fits of stars and of parts of near galaxies, which NED lists as galaxies.
A distance of Tully's Nearby Galaxies Catalog (`Tully est`) comes from the
velocity through a model, so it is no measurement. A distance error of 0
counts as none: the typical error of the method applies. The error is at
least the typical error of its indicator (INDICATOR_ERRORS): the stated
error of an average treats the measurements as independent, and a single
secondary distance can state 2%.

Names link through SIMBAD. A row whose names reach no galaxy matches by its
centre and its redshift (MATCHER). Inside the ellipse of a galaxy at that
redshift, it is a part, and so is a row at the centre of a galaxy that
another row holds: NED lists some galaxies twice. A row that keeps its
SIMBAD links is a galaxy of its own, so it is never a part. The engine
matches no two rows of one pass, so of two rows of the catalogue at one
centre and redshift (`surveys.twins`, within the matcher's twin radius) one
is left out: the row with no SIMBAD object, or with the object of the other,
then the one with no distance, then the one with no diameter. The row that
stays lists the other as its twin, so the ID of an earlier ingest that the
other row held joins its own (`engine`).

A row far from where HECATE or Cosmicflows-4 and SIMBAD put each PGC number
of its SIMBAD object mints nothing, and a link to a PGC number that they put
far from the row is dropped (`places`). A row on a star spectrum loses its
redshift or mints nothing, as a HECATE row does (`rows.finish`). A redshift
that NED cites from an SDSS release (SDSS_JOURNAL) gives way to the DR17
galaxy spectrum on the row's centre when the two differ (`sdss.Dr17`): of
the 742,080 such redshifts, 1,032 do, against 213 of the 30,423 that cite
another work and have a DR17 spectrum there. The star rule and the twins go
by NED's own redshift, before that. A twin that stays takes the spectrum of
the twin left out when it has none of its own, so the two stay one galaxy.
Two rows that are twins only at DR17's redshift, NED's listing of one galaxy
under two names and two redshifts, are twins too, whatever their SIMBAD
objects when within SUPERSEDE_RADIUS: the spectrum there is the other row's
galaxy, so a claim of it would reach an object that holds a NED id.

The W1 is AllWISE's 22″ aperture or profile fit (`APER`), or the z0MGS total
in a large aperture (about 15,000 galaxies within 50 Mpc). An AllWISE W1
misses part of the light of a galaxy whose diameter is PARTIAL_W1 or more,
also a diameter that NED flags as uncertain, so such a W1 is `w1_partial`.
The median Ks − W1 of AllWISE W1 falls from 0.30 under 0.5′ to −0.02 at
1.5–2′ and −0.26 at 3–5′; that of z0MGS stays 0.26 to 0.33 at every size.
The Ks of the 2MASS Large Galaxy Atlas and Extended Source Catalog is a
total. The Point Source Catalog's is in a 4″ aperture, so it is left out.

The diameter is NED's fiducial one: the major axis at the isophote of
25 mag/arcsec² in r of the Siena Galaxy Atlas, else of SDSS, else 2MASS's
total diameter in Ks, else the isophote of 25 in B of photographic plates
(DIAMETER_DEFINITIONS). NED picks these as they agree: the median ratio to
the Atlas's is 0.9 for SDSS, 1.0 for 2MASS and 0.75 for the plates, with 10
to 30% scatter (the NED-LVS page, 2026). A diameter that NED flags as
uncertain gives no shape.

Licence: none stated. Cite Cook et al. 2023 (ApJS 268, 14) and the DOI
10.26132/NED8.
"""

import logging
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
from astropy.io import fits

from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.galaxies import batches, distance
from space_map_data.extrasolar.galaxies.idents import (
    GALAXY_FAMILIES,
    SIMBAD_OID,
    Idents,
)
from space_map_data.extrasolar.galaxies.sources import rows, surveys
from space_map_data.extrasolar.galaxies.sources.places import Places
from space_map_data.extrasolar.galaxies.sources.sdss import (
    SUPERSEDE_RADIUS,
    Dr17,
    Limits,
    Spectra,
    no_dr17,
    no_spectra,
)
from space_map_data.extrasolar.galaxies.sources.surveys import MIN_VELOCITY, too_slow
from space_map_data.extrasolar.galaxies.tree import HELIOCENTRIC, Parents
from space_map_data.extrasolar.match import GALAXY_KIND, Z_TOLERANCE, GalaxyMatcher
from space_map_data.extrasolar.tables import NED_LVS, REDSHIFT_TABLE
from space_map_data.utils.arrays import floats
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

logger = logging.getLogger(__name__)

PATH = SOURCES_CATALOGUES_DIR / "galaxies" / "ned-lvs" / "NEDLVS.fits"
NAME = "NED-LVS"
# arcsec. The position error of a row's centre. The rows that SIMBAD links
# to a HECATE galaxy sit 0.4″ (median) and 3.2″ (p95) from its centre, at
# 0.3σ of HECATE's error (p95). With the rows moved 1°, 77 chance pairs fall
# within 30″ and 300 km/s, against 134,065.
MATCH_ERROR = 1.0
MATCHER = GalaxyMatcher(
    n_sigma=3.0, reach=rows.MATCH_ERROR, blind_error=rows.BLIND_ERROR, find_parts=True
)
SOURCE = Source(
    name=NED_LVS,
    catalogue="ned-lvs",
    release="name",
    home=REDSHIFT_TABLE,
    matcher=MATCHER,
    kind=GALAXY_KIND,
)
# The columns that the reader takes.
COLUMNS = (
    "objname",
    "ra",
    "dec",
    "objtype",
    "z",
    "z_unc",
    "z_tech",
    "z_qual",
    "z_refcode",
    "ziDist",
    "ziDist_unc",
    "ziDist_method",
    "ziDist_indicator",
    "ziDist_refcode",
    "Diam",
    "Diam_ba",
    "Diam_pa",
    "Diam_qual",
    "Diam_survey",
    "m_W1",
    "m_W1_unc",
    "WISEphot",
    "m_Ks",
    "m_Ks_unc",
    "tMASSphot",
)
GALAXY = b"G"
SPECTROSCOPIC = "SPEC"
# NED's reference codes of DESI's redshifts: the Early Data Release.
DESI_REFCODES = (b"2023arXiv230606308D",)
# The journal of NED's reference codes of SDSS's data releases, after the
# year: `2004SDSS3.C...0000:` is DR3.
SDSS_JOURNAL = b"SDSS"
# Rows read at a time.
STEP = 250_000
# The catalogue's methods of a distance, as `measured_distance_method` names
# them. `Med` is the median of a mix of methods, `Wavg` the weighted average
# of those of one indicator (WEIGHTED). Others take the catalogue's name in
# lower case, with hyphens.
METHODS = {
    "FP": distance.FUNDAMENTAL_PLANE,
    "Tully-Fisher": distance.TULLY_FISHER,
    "Cepheids": distance.CEPHEID,
    "TRGB": distance.TRGB,
    "SBF": distance.SBF,
    "SNIa": distance.SN_IA,
    "SNIa SDSS": distance.SN_IA,
    "SNII optical": distance.SN_II,
    "SNII radio": distance.SN_II,
    "Maser": distance.MASER,
    "Brightest Stars": distance.BRIGHTEST_STARS,
    "Med": "median",
}
WEIGHTED = {"P": "primary-average", "S": "secondary-average"}
# The typical fractional error of a distance of a primary (P) or a secondary
# (S) indicator: 10% or less, and about 25% (Cook et al. 2023, Sect. 2.2.2).
INDICATOR_ERRORS = {b"P": 0.10, b"S": 0.25}
# Velocities through a model, no measurement.
MODEL_DISTANCES = (b"Tully est",)
# arcmin. The diameter from which an AllWISE W1 is partial.
PARTIAL_W1 = 1.5
# The 2MASS photometry with a total Ks: the Large Galaxy Atlas and the
# Extended Source Catalog.
TOTAL_KS = (b"LGA", b"XSC")
APERTURE_W1 = b"APER"
# What the diameter of each survey (`Diam_survey`) measures.
DIAMETER_DEFINITIONS = {
    b"SGA": rows.D25_R,
    b"SDSS": rows.D25_R,
    b"2MASS": rows.TOTAL_KS,
    b"PLATE": rows.D25,
}


def _method(name: bytes, indicator: bytes) -> str:
    text = name.decode()
    if text == "Wavg":
        return WEIGHTED[indicator.decode()]
    return METHODS.get(text) or text.lower().replace(" ", "-")


def _strings(values: np.ndarray) -> pa.Array:
    found = pa.array(np.char.decode(values, "utf-8"), pa.string())
    # pyarrow chunks a large numpy str array.
    return found.combine_chunks() if isinstance(found, pa.ChunkedArray) else found


def read(path: Path = PATH, step: int = STEP) -> dict[str, np.ndarray]:
    """The columns of the kept rows, read `step` rows at a time. Text
    columns are stripped bytes."""
    found: dict[str, list[np.ndarray]] = {name: [] for name in COLUMNS}
    counts = {
        "rows": 0,
        "not a galaxy": 0,
        "flagged z": 0,
        "placeholder z": 0,
        "slow DESI z": 0,
        "model distance": 0,
    }
    with fits.open(path, memmap=True) as hdul:
        data = hdul[1].data
        for start in range(0, len(data), step):
            part = data[start : start + step]
            column: dict[str, np.ndarray] = {}
            for name in COLUMNS:
                values = np.asarray(part[name])
                # Bytes take a quarter of the memory of str.
                column[name] = (
                    np.char.encode(np.char.strip(values), "utf-8")
                    if values.dtype.kind in "SU"
                    else values.astype(float if values.dtype.kind == "f" else bool)
                )
            galaxy = column["objtype"] == GALAXY
            spectrum = (column["z_tech"] == SPECTROSCOPIC.encode()) & np.isfinite(
                column["z"]
            )
            placeholder = (column["z"] == 0) & np.isnan(column["z_unc"])
            slow = np.isin(column["z_refcode"], DESI_REFCODES) & too_slow(column["z"])
            flagged = spectrum & (column["z_qual"] | placeholder | slow)
            model = np.isin(column["ziDist_method"], MODEL_DISTANCES)
            measured = np.isfinite(column["ziDist"]) & (column["ziDist"] > 0) & ~model
            keep = galaxy & ((spectrum & ~flagged) | measured)
            unflagged = galaxy & spectrum & ~column["z_qual"]
            counts["rows"] += len(part)
            counts["not a galaxy"] += int((~galaxy).sum())
            counts["flagged z"] += int((galaxy & flagged & ~measured).sum())
            counts["placeholder z"] += int((unflagged & placeholder).sum())
            counts["slow DESI z"] += int((unflagged & slow).sum())
            counts["model distance"] += int((galaxy & model).sum())
            column["z"] = np.where(spectrum & ~flagged, column["z"], np.nan)
            column["ziDist"] = np.where(measured, column["ziDist"], np.nan)
            for name in COLUMNS:
                found[name].append(column[name][keep])
    kept = {name: np.concatenate(values) for name, values in found.items()}
    logger.info(
        "NED-LVS: %d of %d rows kept; left out: %d not galaxies (pairs, triples,"
        " sources), %d galaxies whose only redshift is flagged, the rest with no"
        " spectroscopic redshift and no distance; of the redshifts that NED does"
        " not flag, %d are placeholders (0, no uncertainty) and %d are DESI's"
        " under %g km/s; %d model distances (`Tully est`) dropped",
        kept["objname"].size,
        counts["rows"],
        counts["not a galaxy"],
        counts["flagged z"],
        counts["placeholder z"],
        counts["slow DESI z"],
        MIN_VELOCITY,
        counts["model distance"],
    )
    return kept


@dataclass
class NedLvs:
    """The galaxies of the catalogue."""

    path: Path = PATH
    source: Source = SOURCE
    families: frozenset[str] = GALAXY_FAMILIES
    places: Places = field(default_factory=Places)
    dr17: Callable[[], Dr17] = no_dr17
    # The limits that the other catalogues give, which `prepare` sets.
    limits: Limits = field(default_factory=Limits)
    _columns: dict[str, np.ndarray] = field(default_factory=dict)
    _cited: Spectra | None = None

    def _read(self) -> dict[str, np.ndarray]:
        if not self._columns:
            self._columns = read(self.path)
        return self._columns

    def names(self) -> pa.Array:
        return _strings(self._read()["objname"])

    def _sdss(self) -> np.ndarray:
        """Whether NED cites an SDSS release for the redshift of each row."""
        c = self._read()
        return np.isfinite(c["z"]) & (np.char.find(c["z_refcode"], SDSS_JOURNAL) == 4)

    def cited(self) -> Spectra:
        """The redshifts that NED cites from an SDSS release, at their rows."""
        if self._cited is None:
            c = self._read()
            sdss = self._sdss()
            self._cited = Spectra(c["ra"][sdss], c["dec"][sdss], c["z"][sdss])
        return self._cited

    def staged(self) -> pa.Table:
        c = self._read()
        count = c["objname"].size
        modulus = 5 * np.log10(c["ziDist"]) + 25
        known = np.isfinite(modulus)
        methods = [
            _method(m, i) if k else None
            for m, i, k in zip(
                c["ziDist_method"].tolist(),
                c["ziDist_indicator"].tolist(),
                known.tolist(),
            )
        ]
        stated = np.where(c["ziDist_unc"] > 0, c["ziDist_unc"] / c["ziDist"], np.nan)
        typical = np.array(
            [distance.TYPICAL_ERRORS.get(m or "", np.nan) for m in methods]
        )
        given = np.where(np.isnan(stated), typical, stated)
        floor = np.array(
            [INDICATOR_ERRORS.get(i, np.nan) for i in c["ziDist_indicator"]]
        )
        logger.info(
            "NED-LVS: %d distances take the typical error of their indicator",
            int((known & np.isfinite(floor) & ~(given >= floor)).sum()),
        )
        # A dropped distance (`Tully est`) keeps its indicator, but has no error.
        error = np.where(known, 5 / np.log(10) * np.fmax(given, floor), np.nan)
        shaped = ~c["Diam_qual"] & (c["Diam"] > 0)
        logger.info(
            "NED-LVS: %d diameters flagged as uncertain give no shape",
            int((c["Diam_qual"] & (c["Diam"] > 0)).sum()),
        )
        diameter = np.where(shaped, c["Diam"] / 60, np.nan)
        surveys = c["Diam_survey"]
        unknown = set(surveys[shaped]) - set(DIAMETER_DEFINITIONS)
        if unknown:
            raise ValueError(f"NED-LVS: diameters of unknown surveys {sorted(unknown)}")
        definitions = np.array([DIAMETER_DEFINITIONS.get(s) for s in surveys], object)
        axis_ratio = np.where(shaped, c["Diam_ba"], np.nan)
        angle = np.where(shaped, c["Diam_pa"], np.nan)
        w1 = c["m_W1"]
        partial = (c["WISEphot"] == APERTURE_W1) & (c["Diam"] / 60 >= PARTIAL_W1)
        total = np.isin(c["tMASSphot"], TOTAL_KS)
        z = c["z"]
        spectrum = np.isfinite(z)
        logger.info(
            "NED-LVS: %d measured distances; %d W1 are partial; %d Ks of the"
            " point source catalogue left out",
            int(known.sum()),
            int((partial & np.isfinite(w1)).sum()),
            int((~total & np.isfinite(c["m_Ks"])).sum()),
        )
        names = _strings(c["objname"])
        return rows.staged(
            self.source,
            {
                "catalogue_id": names,
                "mint": np.ones(count, bool),
                "match_ra": c["ra"],
                "match_dec": c["dec"],
                "match_error": np.full(count, MATCH_ERROR),
                # The semi-major axis in arcsec.
                "match_size": 30 * diameter,
                "match_z": z,
                "match_axis_ratio": axis_ratio,
                "match_position_angle": angle,
                "class": [rows.GALAXY_CLASS] * count,
                "ra": c["ra"],
                "dec": c["dec"],
                "z": z,
                "z_error": np.where(spectrum, c["z_unc"], np.nan),
                "z_frame": pc.if_else(spectrum, HELIOCENTRIC, None),
                "z_technique": pc.if_else(spectrum, SPECTROSCOPIC, None),
                "distance_modulus": modulus,
                "distance_modulus_error": error,
                "measured_distance_method": methods,
                "measured_distance_reference": [
                    r.decode() if k and r not in (b"", b"Mix") else None
                    for r, k in zip(c["ziDist_refcode"].tolist(), known.tolist())
                ],
                "w1_mag": w1,
                "w1_mag_error": c["m_W1_unc"],
                "w1_partial": np.where(np.isnan(w1), None, partial),
                "ks_mag": np.where(total, c["m_Ks"], np.nan),
                "ks_mag_error": np.where(total, c["m_Ks_unc"], np.nan),
                **rows.diameter(diameter, definitions),
                "axis_ratio": axis_ratio,
                "position_angle": angle,
            },
            pa.ListArray.from_arrays(np.arange(count + 1, dtype=np.int32), names),
            names,
        )

    def batches(self, idents: Idents) -> Iterator[pa.Table]:
        """The rows by sky region. A row is left out when HECATE or
        Cosmicflows-4 and SIMBAD put each PGC number of its SIMBAD object far
        from it. A link to a PGC number that they put far from the row is
        dropped. Of two rows that are twins by their own redshifts, one is
        left out. Then a redshift of SDSS's gives way to DR17's, and of two
        rows that this makes twins, one is left out."""
        staged = self.staged()
        c = self._read()
        cited = staged["catalogue_id"].filter(pa.array(self._sdss()))
        # Free the columns for the passes that follow. HECATE, read after,
        # takes its cited redshifts from them.
        self.cited()
        self._columns = {}
        oid, _ = idents.objects(staged[rows.NAMES].combine_chunks())
        numbers = idents.pgc_of(oid)
        row = np.repeat(np.arange(len(numbers)), [len(n) for n in numbers])
        far = self.places.misplaced(
            NAME,
            np.array([p for n in numbers for p in n], np.int64),
            c["ra"][row],
            c["dec"][row],
            c["Diam"][row] / 2,
            idents,
        )
        # SIMBAD gives some objects the number of another galaxy too.
        wrong = np.zeros(len(numbers), bool)
        wrong[row[far]] = True
        wrong[row[~far]] = False
        kept = staged.filter(pa.array(~wrong))
        dr17 = self.dr17()
        star_z = dr17.stars.share_velocity(kept)
        table = rows.finish(self.source, kept, idents, star_z=star_z)
        links = self.places.near_links(
            NAME,
            floats(table, "match_ra"),
            floats(table, "match_dec"),
            floats(table, "match_size"),
            table["links"].combine_chunks(),
        )
        table = table.set_column(table.schema.get_field_index("links"), "links", links)
        partner = _twins(table)
        own_z = floats(table, "match_z")
        table = dr17.supersede(
            table,
            pc.is_in(table["catalogue_id"], value_set=cited).to_numpy(
                zero_copy_only=False
            ),
            no_spectra(),
            partner,
            self.limits.of(table, *idents.galaxy_keys(table)),
        )
        partner = _given_twins(table, partner, own_z)
        names = np.array(table["catalogue_id"].to_pylist(), object)
        twins: list[list[str] | None] = [None] * table.num_rows
        for drop in np.flatnonzero(partner >= 0).tolist():
            twins[partner[drop]] = [*(twins[partner[drop]] or []), names[drop]]
        at = table.schema.get_field_index("twins")
        table = table.set_column(at, "twins", pa.array(twins, pa.list_(pa.string())))
        table = table.filter(pa.array(partner < 0))
        yield from batches.by_region(
            table["match_ra"].to_numpy(), table["match_dec"].to_numpy(), table.take
        )

    def parents(self) -> list[Parents]:
        return []


def _given_twins(table: pa.Table, partner: np.ndarray, own_z: np.ndarray) -> np.ndarray:
    """`partner` with the twins at DR17's redshift: NED lists some galaxies
    twice, once at a redshift that gives way. Two rows that stay are twins
    when one of them gave way, so its galaxy joins the other's rather than
    claim an object that holds a NED id; within SUPERSEDE_RADIUS whatever
    their SIMBAD objects. A twin left out before follows its row."""
    z = floats(table, "match_z")
    given = np.isfinite(z) & (z != own_z)
    kept = np.flatnonzero(partner < 0)
    found = _twins(
        table.take(kept), log=False, near=SUPERSEDE_RADIUS, among=given[kept]
    )
    drop = np.flatnonzero(found >= 0)
    out = partner.copy()
    out[kept[drop]] = kept[found[drop]]
    before = partner >= 0
    out[before] = np.where(
        out[partner[before]] >= 0, out[partner[before]], partner[before]
    )
    logger.info(
        "%s: %d rows are twins of another row at the redshift that one of them"
        " takes from DR17, so they are left out",
        NAME,
        drop.size,
    )
    return out


def _twins(
    table: pa.Table,
    log: bool = True,
    near: float = 0.0,
    among: np.ndarray | None = None,
) -> np.ndarray:
    """The row that stays of which each pass row is the twin, -1 for none;
    rows of two SIMBAD objects only within `near` arcsec, and only pairs with
    a row of `among` (`surveys.twins`)."""
    links = table["links"].combine_chunks()
    flat = pc.list_flatten(links)
    is_oid = pc.and_(
        pc.equal(flat.field("catalogue"), SIMBAD_OID[0]),
        pc.equal(flat.field("release"), SIMBAD_OID[1]),
    ).to_numpy(zero_copy_only=False)
    oid = np.zeros(table.num_rows, np.int64)
    oid[pc.list_parent_indices(links).to_numpy()[is_oid]] = (
        flat.field("catalogue_id").filter(pa.array(is_oid)).cast(pa.int64()).to_numpy()
    )
    measured = np.isfinite(floats(table, "distance_modulus"))
    sized = np.isfinite(floats(table, "diameter"))
    partner = surveys.twins(
        floats(table, "match_ra"),
        floats(table, "match_dec"),
        floats(table, "match_z"),
        4 * (oid > 0) + 2 * measured + sized,
        radius=MATCHER.twin_radius,
        objects=oid,
        near=near,
        among=among,
    )
    twin = partner >= 0
    if not log:
        return partner
    logger.info(
        "%s: %d rows are twins of another row within %g″ and %g km/s, so they"
        " are left out: %d with its SIMBAD object, %d with a distance and %d"
        " with a diameter",
        NAME,
        int(twin.sum()),
        MATCHER.twin_radius,
        Z_TOLERANCE,
        int((twin & (oid > 0)).sum()),
        int((twin & measured).sum()),
        int((twin & sized).sum()),
    )
    return partner
