"""The galaxies of the SDSS DR17 spectroscopic catalogue as a galaxy source.

`specObj-dr17.fits` lists the 5.8 M optical spectra of SDSS-I to IV (SDSS,
BOSS, eBOSS, SEGUE). Each row gives the SPECOBJID, the plug position (the
target's position), the redshift with its error, the class (GALAXY, QSO,
STAR) and the warning bits. A row is kept when its class is GALAXY, it has
no warning (ZWARNING = 0), its fit is valid (the data model gives an invalid
fit a negative Z_ERR), it is the best spectrum of its object (SPECPRIMARY)
and its cz is `surveys.MIN_VELOCITY` or more, so no blueshift.

A row matches by its centre and its redshift, as a DESI row does. The
SPECOBJID is the row's cross id. The row is named from its position in the
form of SDSS's names (`SDSS JHHMMSS.ss+DDMMSS.s`, truncated).

`dr17` gives the spectra that the redshifts of NED-LVS and HECATE meet. The
stars are the spectra of class STAR with no warning, for the star rule of
`rows.finish`. The galaxies are the rows of the pass. A catalogue's
redshift that is SDSS's gives way to the galaxy spectrum on its centre when
the two differ (`Dr17.supersede`). NED-LVS cites an early SDSS release for
the redshifts of some galaxies that DR17's spectra put far behind, as at
VPC 0555 (0.0034 against 0.0892). The redshift gate keeps the DR17 row
apart from such a galaxy, which is then in the map twice. Only the other
spectra show that a redshift is SDSS's. A galaxy spectrum of the pass that
agrees with it is the redshift of a second galaxy in a blend. A star
spectrum counts: HECATE gives PGC 3387903 the star fit of a repeat
spectrum (0.0022), where the primary spectrum is a galaxy at 0.2867. A row
that the star rule keeps has no redshift by then. A galaxy or other spectrum
whose Z_ERR is negative (a failed fit) or not smaller than its Z is no
evidence either way: some DR17 fits at z 0.01-0.9 give an error of 3 to 100.
A spectrum that does not disprove the row's redshift (`DISPROOF`) still
joins the row's galaxy but leaves it its redshift: a fit at S/N 1 gives
VCC 0461 0.56 ± 0.51 against NED's 0.0047 ± 0.0004, 1.3σ apart. The
catalogue's own error cannot decide: VPC 0555's 0.0034 ± 0.00001 is as
tight as DR17's 0.0892 ± 0.00002.

Licence: public domain.
"""

import logging
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
from scipy.spatial import KDTree

from space_map_data.constants.galaxies.cosmology import C
from space_map_data.extrasolar import sky
from space_map_data.extrasolar.engine import Source
from space_map_data.extrasolar.galaxies.batches import RegionBatches
from space_map_data.extrasolar.galaxies.cosmology import unit_vectors
from space_map_data.extrasolar.galaxies.idents import GALAXY_FAMILIES, Idents
from space_map_data.extrasolar.galaxies.sources import rows
from space_map_data.extrasolar.galaxies.sources.desi import MATCH_ERROR, MATCHER
from space_map_data.extrasolar.galaxies.sources.surveys import (
    MIN_VELOCITY,
    SCRATCH_DIR,
    STEP,
    TWIN_RADIUS,
    FitsTable,
    Layout,
    Survey,
    too_slow,
    twins,
)
from space_map_data.extrasolar.galaxies.tree import HELIOCENTRIC, Parents
from space_map_data.extrasolar.match import GALAXY_KIND, Z_TOLERANCE
from space_map_data.extrasolar.tables import CROSS_ID, REDSHIFT_TABLE, SDSS_DR17
from space_map_data.utils.arrays import floats, map_sorted
from space_map_data.utils.paths import SOURCES_CATALOGUES_DIR

logger = logging.getLogger(__name__)

PATH = SOURCES_CATALOGUES_DIR / "galaxies" / "sdss-dr17" / "specObj-dr17.fits"
NAME = "SDSS DR17"
SOURCE = Source(
    name=SDSS_DR17,
    catalogue="sdss",
    release="specobjid",
    home=REDSHIFT_TABLE,
    matcher=MATCHER,
    kind=GALAXY_KIND,
)
# The position, the redshift and the rank of a twin.
LAYOUT = Layout("PLUG_RA", "PLUG_DEC", "Z", "SN_MEDIAN_ALL")
GALAXY = b"GALAXY"
STAR = b"STAR"
SPECTROSCOPIC = "SPEC"
# arcsec. NED-LVS rows whose redshift gives way sit 0.1-0.4″ from DR17's
# spectrum (Saulder et al. 2016's galaxies). A fibre is 2-3″ across.
SUPERSEDE_RADIUS = 1.0
# A spectrum disproves a redshift that is more than this many of its errors
# from its own. DR17 fits with errors of thousands of km/s sit 1-5 of them
# off bright catalogue galaxies (MCG +09-15-009 at 3.1); the real give-ways
# are 23 or more.
DISPROOF = 10.0


class Spectra(NamedTuple):
    """Spectra: their centres in deg and redshifts."""

    ra: np.ndarray
    dec: np.ndarray
    z: np.ndarray

    def agree(
        self, ra: np.ndarray, dec: np.ndarray, z: np.ndarray, radius: float
    ) -> np.ndarray:
        """Whether a spectrum within `radius` arcsec of each place has its
        velocity within Z_TOLERANCE of `z`."""
        found = np.zeros(ra.size, bool)
        if not self.z.size or not ra.size:
            return found
        near = KDTree(unit_vectors(self.ra, self.dec)).query_ball_point(
            unit_vectors(ra, dec), _chord(radius)
        )
        found[:] = [
            bool(np.any(np.abs(C * self.z[at] - C * v) <= Z_TOLERANCE))
            for at, v in zip(near, np.asarray(z, float).tolist())
        ]
        return found

    def share_velocity(self, staged: pa.Table) -> np.ndarray:
        """Whether each staged row is slower than MIN_VELOCITY (|cz|) and a
        spectrum within TWIN_RADIUS has its velocity within Z_TOLERANCE."""
        ra, dec = floats(staged, "match_ra"), floats(staged, "match_dec")
        z = floats(staged, "match_z")
        found = np.zeros(ra.size, bool)
        slow = np.flatnonzero(np.abs(C * z) < MIN_VELOCITY)
        found[slow] = self.agree(ra[slow], dec[slow], z[slow], TWIN_RADIUS)
        return found


def no_spectra() -> Spectra:
    return Spectra(np.zeros(0), np.zeros(0), np.zeros(0))


def _chord(arcsec: float) -> float:
    return 2 * np.sin(np.radians(arcsec / 3600) / 2)


@dataclass(frozen=True)
class Dr17:
    """The spectra of DR17 that a catalogue's redshifts meet: the galaxy
    spectra of the pass with their SPECOBJIDs and Z_ERRs, the other spectra
    with a redshift, and the spectra of stars with no warning."""

    galaxies: Spectra = field(default_factory=no_spectra)
    specobjids: np.ndarray = field(default_factory=lambda: np.zeros(0, np.uint64))
    errors: np.ndarray = field(default_factory=lambda: np.zeros(0))
    others: Spectra = field(default_factory=no_spectra)
    stars: Spectra = field(default_factory=no_spectra)

    def supersede(
        self,
        table: pa.Table,
        cited: np.ndarray,
        known: Spectra,
        partner: np.ndarray | None = None,
        limit: np.ndarray | None = None,
    ) -> pa.Table:
        """The pass rows of `rows.finish`, with the redshift of the nearest
        galaxy spectrum within SUPERSEDE_RADIUS where the row's is SDSS's and
        is more than Z_TOLERANCE from it. Such a row gives no redshift to
        Redshift and matches at the spectrum's. It claims the spectrum's
        SPECOBJID, so the SDSS row and the twin that it made before join its
        galaxy.

        A spectrum that does not disprove the row's redshift (within DISPROOF
        of its error) is claimed the same way, but the row keeps its
        redshift, which Redshift takes before the SDSS row's. Such a row
        holds its own redshift, so it can host a spectrum (below), and pairs
        with no twin at the spectrum's. Another row within SUPERSEDE_RADIUS
        that has the spectrum's redshift backs it: the row then gives way.
        A DESI spectrum at the claimed spectrum's redshift would stay apart
        from it: none lies within 3″ of the eight such spectra of DR17, and
        the two DESI spectra there have the row's redshift.

        A redshift is SDSS's when `cited` marks it, or when one of `others`
        or of `known` within SUPERSEDE_RADIUS has it. A row keeps its own
        redshift when a galaxy spectrum within SUPERSEDE_RADIUS agrees with
        it (a blended pair), or when the spectrum is above `limit`, the
        redshift limit of the row's galaxy (`Limits.of`), by default its own
        `match_z_limit`. A row on a star spectrum has no redshift after
        `rows.finish`, so it keeps none.

        `partner` gives the twin that stays of each row that the caller
        leaves out (`surveys.twins`), -1 for none. Such a row changes
        nothing, and its spectrum goes to its partner when the partner's
        nearest galaxy spectrum within SUPERSEDE_RADIUS, if any, has its z
        (the same spectrum, or a second fibre on the galaxy). Another row within
        SUPERSEDE_RADIUS that has the spectrum's redshift is the spectrum's
        galaxy, and its object holds an id of the catalogue, which a claim
        cannot join: with `partner`, the caller makes the two rows twins;
        without, the row keeps its redshift.

        A row also keeps its redshift when another row holds the spectrum in
        its ellipse, with a redshift within Z_TOLERANCE of both (`_hosted`):
        the two redshifts are of one galaxy's disc, as at a knot that NED
        lists inside UGC 10063, and the spectrum is that galaxy's. A row
        that the caller leaves out (`partner`), or whose own redshift would
        give way but for a host of its own, holds no spectrum: a host's
        redshift must stand on its own evidence."""
        z = floats(table, "match_z")
        with_z = np.flatnonzero(np.isfinite(z))
        if not self.galaxies.z.size or not with_z.size:
            return table
        ra, dec = floats(table, "match_ra"), floats(table, "match_dec")
        distance, nearest = KDTree(
            unit_vectors(self.galaxies.ra, self.galaxies.dec)
        ).query(
            unit_vectors(ra[with_z], dec[with_z]),
            distance_upper_bound=_chord(SUPERSEDE_RADIUS),
        )
        found = np.isfinite(distance)
        own = np.full(table.num_rows, -1, np.int64)
        own[with_z[found]] = nearest[found]
        at, theirs = with_z[found], nearest[found]
        differ = (
            C
            * np.abs(z[at] - self.galaxies.z[theirs])
            / (1 + (z[at] + self.galaxies.z[theirs]) / 2)
            > Z_TOLERANCE
        )
        at, theirs = at[differ], theirs[differ]
        sdss = cited[at].copy()
        for spectra in (self.others, known):
            sdss |= spectra.agree(ra[at], dec[at], z[at], SUPERSEDE_RADIUS)
        spectrum = np.full(table.num_rows, -1, np.int64)
        spectrum[at[sdss]] = theirs[sdss]
        if partner is not None:
            dropped = np.flatnonzero((partner >= 0) & (spectrum >= 0))
            theirs = own[partner[dropped]]
            given_z = self.galaxies.z[spectrum[dropped]]
            free = (theirs < 0) | (
                C
                * np.abs(self.galaxies.z[theirs] - given_z)
                / (1 + (self.galaxies.z[theirs] + given_z) / 2)
                <= Z_TOLERANCE
            )
            spectrum[partner[dropped[free]]] = spectrum[dropped[free]]
            spectrum[partner >= 0] = -1
        at = np.flatnonzero(spectrum >= 0)
        confirmed = self.galaxies.agree(ra[at], dec[at], z[at], SUPERSEDE_RADIUS)
        if limit is None:
            limit = floats(table, "match_z_limit")
        limited = self.galaxies.z[spectrum[at]] > limit[at]
        spectrum_z = self.galaxies.z[spectrum[at]]
        backed = Spectra(ra, dec, z).agree(
            ra[at], dec[at], spectrum_z, SUPERSEDE_RADIUS
        )
        held = backed if partner is None else np.zeros(at.size, bool)
        vague = ~backed & (
            C * np.abs(z[at] - spectrum_z) / (1 + (z[at] + spectrum_z) / 2)
            <= DISPROOF * C * self.errors[spectrum[at]] / (1 + spectrum_z)
        )
        unable = np.zeros(table.num_rows, bool)
        unable[at[~confirmed & ~limited & ~held & ~vague]] = True
        if partner is not None:
            unable |= partner >= 0
        hosted = _hosted(
            table,
            at,
            self.galaxies.ra[spectrum[at]],
            self.galaxies.dec[spectrum[at]],
            self.galaxies.z[spectrum[at]],
            unable,
        )
        logger.info(
            "%s: %d redshifts of the catalogues give way to a galaxy spectrum"
            " on their centre. %d stay, as a second galaxy spectrum there has"
            " them. %d stay, as the spectrum is above the limit of their"
            " distance. %d stay, as another row there has the spectrum's. %d"
            " stay, as the galaxy whose ellipse holds the spectrum has both",
            NAME,
            int((~confirmed & ~limited & ~held & ~hosted).sum()),
            int(confirmed.sum()),
            int((limited & ~confirmed).sum()),
            int((held & ~limited & ~confirmed).sum()),
            int((hosted & ~held & ~limited & ~confirmed).sum()),
        )
        gives = ~confirmed & ~limited & ~held & ~hosted
        at, vague = at[gives], vague[gives]
        logger.info(
            "%s: %d of them keep their own redshift, as the spectrum is within"
            " %g of its errors of it",
            NAME,
            int(vague.sum()),
            DISPROOF,
        )
        if not at.size:
            return table
        taken = at[~vague]
        given = pa.array(np.isin(np.arange(table.num_rows), taken))
        for name in rows.REDSHIFT_COLUMNS[1:]:
            column = table[name].combine_chunks()
            table = table.set_column(
                table.schema.get_field_index(name),
                name,
                pc.if_else(given, pa.nulls(len(column), column.type), column),
            )
        new_z = z.copy()
        new_z[taken] = self.galaxies.z[spectrum[taken]]
        table = table.set_column(
            table.schema.get_field_index("match_z"),
            "match_z",
            pa.array(new_z, pa.float32(), from_pandas=True),
        )
        claims = table["claims"].to_pylist()
        for row, specobjid in zip(at.tolist(), self.specobjids[spectrum[at]].tolist()):
            claim = dict(zip(CROSS_ID.names, (SOURCE.catalogue, SOURCE.release)))
            claim["catalogue_id"] = str(specobjid)
            claims[row] = [*(claims[row] or []), claim]
        at_claims = table.schema.get_field_index("claims")
        return table.set_column(
            at_claims, "claims", pa.array(claims, table.schema.types[at_claims])
        )


def _hosted(
    table: pa.Table,
    at: np.ndarray,
    ra: np.ndarray,
    dec: np.ndarray,
    z: np.ndarray,
    unable: np.ndarray,
) -> np.ndarray:
    """Whether a row of `table` other than each row of `at`, and not
    `unable`, holds its place (`ra`, `dec`) in its ellipse, with a redshift
    within Z_TOLERANCE of both its `z` and the row's own."""
    found = np.zeros(at.size, bool)
    size = floats(table, "match_size")
    own_z = floats(table, "match_z")
    hosts = np.flatnonzero((size > 0) & np.isfinite(own_z) & ~unable)
    if not at.size or not hosts.size:
        return found
    host_ra = floats(table, "match_ra")[hosts]
    host_dec = floats(table, "match_dec")[hosts]
    near = KDTree(unit_vectors(ra, dec)).query_ball_point(
        unit_vectors(host_ra, host_dec), 2 * np.sin(np.radians(size[hosts] / 3600) / 2)
    )
    count = np.array([len(places) for places in near])
    place = np.fromiter(
        (p for places in near for p in places), np.int64, int(count.sum())
    )
    host = np.repeat(np.arange(hosts.size), count)
    row = hosts[host]
    ratio = floats(table, "match_axis_ratio")[row]
    angle = floats(table, "match_position_angle")[row]
    oriented = np.isfinite(ratio) & np.isfinite(angle)
    separation = sky.separation(host_ra[host], host_dec[host], ra[place], dec[place])
    turn = np.radians(
        np.where(
            oriented,
            sky.position_angle(host_ra[host], host_dec[host], ra[place], dec[place])
            - angle,
            0,
        )
    )
    along = separation * np.cos(turn) / size[row]
    across = separation * np.sin(turn) / (size[row] * np.where(oriented, ratio, 1))
    inside = (along**2 + across**2 <= 1) & (row != at[place])
    for other in (z[place], own_z[at[place]]):
        inside &= (
            C * np.abs(own_z[row] - other) / (1 + (own_z[row] + other) / 2)
            <= Z_TOLERANCE
        )
    found[place[inside]] = True
    return found


@dataclass(frozen=True)
class Limits:
    """The redshift limits of galaxies by key (`Idents.galaxy_keys`), each
    that of the best-ranked measured distance that a catalogue gives the
    galaxy (`engine.best_limits`), with the rank of that distance."""

    keys: np.ndarray = field(default_factory=lambda: np.zeros(0, np.int64))
    limit: np.ndarray = field(default_factory=lambda: np.zeros(0))
    rank: np.ndarray = field(default_factory=lambda: np.zeros(0))

    def of(self, table: pa.Table, rows: np.ndarray, keys: np.ndarray) -> np.ndarray:
        """The redshift limit of the galaxy of each row of `table`, whose
        (row, key) pairs are `rows` and `keys`: that of the best-ranked of the
        row's own distance and those of its keys here."""
        limit = floats(table, "match_z_limit").copy()
        rank = floats(table, "match_z_limit_rank")
        rank = np.where(np.isfinite(rank), rank, np.inf)
        theirs = map_sorted(self.keys, self.rank, keys, np.nan)
        known = np.flatnonzero(np.isfinite(theirs))
        best = known[np.lexsort((theirs[known], rows[known]))]
        at, first = np.unique(rows[best], return_index=True)
        best = best[first]
        better = theirs[best] < rank[at]
        limit[at[better]] = map_sorted(
            self.keys, self.limit, keys[best[better]], np.nan
        )
        return limit


def no_dr17() -> Dr17:
    return Dr17()


def specobjids(texts: np.ndarray) -> np.ndarray:
    """SPECOBJIDs from their decimal text."""
    return np.char.strip(texts).astype(np.uint64)


def names(ra: np.ndarray, dec: np.ndarray) -> list[str]:
    """SDSS's designation of each position: hours to 0.01 s and degrees to
    0.1″, truncated."""
    seconds = np.floor(np.mod(ra, 360) / 15 * 360_000).astype(np.int64)
    arcsec = np.floor(np.abs(dec) * 36_000).astype(np.int64)
    return [
        f"SDSS J{s // 360_000:02d}{s // 6_000 % 60:02d}{s % 6_000 // 100:02d}"
        f".{s % 100:02d}{'-' if d < 0 else '+'}{a // 36_000:02d}"
        f"{a // 600 % 60:02d}{a % 600 // 10:02d}.{a % 10}"
        for s, a, d in zip(seconds.tolist(), arcsec.tolist(), dec.tolist())
    ]


@dataclass
class Selection:
    """The rows that SDSS DR17 gives as good galaxy redshifts, and the count
    of each reason a row is left out."""

    counts: Counter = field(default_factory=Counter)

    def __call__(self, table: FitsTable, at: slice) -> np.ndarray:
        galaxy = table.read("CLASS", at) == GALAXY
        z = table.read("Z", at)
        good = (table.read("ZWARNING", at) == 0) & np.isfinite(z)
        good &= table.read("Z_ERR", at) >= 0
        primary = table.read("SPECPRIMARY", at) == 1
        slow = too_slow(z)
        self.counts["rows"] += galaxy.size
        self.counts["not a galaxy"] += int((good & primary & ~galaxy).sum())
        self.counts["flagged"] += int((galaxy & ~good).sum())
        self.counts["repeat"] += int((galaxy & good & ~primary).sum())
        self.counts["too slow"] += int((galaxy & good & primary & slow).sum())
        return galaxy & good & primary & ~slow

    def log(self) -> None:
        logger.info(
            "%s: of %d spectra, left out: %d good primary spectra that are not"
            " galaxies, %d galaxies with a warning or an invalid fit, %d repeat"
            " galaxy spectra,"
            " %d galaxies under %g km/s",
            NAME,
            self.counts["rows"],
            self.counts["not a galaxy"],
            self.counts["flagged"],
            self.counts["repeat"],
            self.counts["too slow"],
            MIN_VELOCITY,
        )


@dataclass
class Sdss:
    """The galaxies of the catalogue."""

    path: Path = PATH
    source: Source = SOURCE
    families: frozenset[str] = GALAXY_FAMILIES
    # Only these sky regions, for a scratch ingest; None for all.
    regions: frozenset[int] | None = None
    scratch: Path = SCRATCH_DIR
    _survey: Survey | None = field(default=None, repr=False)
    _dr17: Dr17 | None = field(default=None, repr=False)

    @property
    def survey(self) -> Survey:
        if self._survey is None:
            self._survey = Survey(
                NAME, self.path, Selection(), LAYOUT, self.regions, self.scratch
            )
        return self._survey

    def dr17(self) -> Dr17:
        """The spectra that the catalogues' redshifts meet, read in one pass.
        The galaxies are those of the pass, as `Survey.index` selects them,
        of every sky region, but for those whose Z_ERR is negative (a failed
        fit) or not smaller than their Z."""
        if self._dr17 is None:
            table = self.survey.table
            select = Selection()
            found: dict[str, list[np.ndarray]] = defaultdict(list)
            for start in range(0, len(table), STEP):
                at = slice(start, min(start + STEP, len(table)))
                place = {
                    "ra": table.read(LAYOUT.ra, at).astype(float),
                    "dec": table.read(LAYOUT.dec, at).astype(float),
                    "z": table.read("Z", at).astype(float),
                }
                star = (table.read("CLASS", at) == STAR) & (
                    table.read("ZWARNING", at) == 0
                )
                galaxy = select(table, at)
                error = table.read("Z_ERR", at)
                sound = (error >= 0) & (error < place["z"])
                other = np.isfinite(place["z"]) & ~galaxy & sound
                for key, values in place.items():
                    found[f"star_{key}"].append(values[star])
                    found[f"galaxy_{key}"].append(values[galaxy])
                    found[f"other_{key}"].append(values[other])
                found["rank"].append(table.read(LAYOUT.rank, at)[galaxy].astype(float))
                found["sound"].append(sound[galaxy])
                found["error"].append(error[galaxy].astype(float))
                found["specobjid"].append(
                    specobjids(table.read("SPECOBJID", at)[galaxy])
                )
            c = {key: np.concatenate(values) for key, values in found.items()}
            del found
            # After the twins, so that a spectrum stays that of a pass row.
            kept = twins(c["galaxy_ra"], c["galaxy_dec"], c["galaxy_z"], c["rank"]) < 0
            kept &= c["sound"]
            spectra = {
                kind: Spectra(*(c[f"{kind}_{key}"] for key in ("ra", "dec", "z")))
                for kind in ("star", "galaxy", "other")
            }
            galaxies = Spectra(*(values[kept] for values in spectra["galaxy"]))
            self._dr17 = Dr17(
                galaxies,
                c["specobjid"][kept],
                c["error"][kept],
                spectra["other"],
                spectra["star"],
            )
            logger.info(
                "%s: %d galaxy spectra of the pass, %d other spectra with a"
                " redshift and %d spectra of stars",
                NAME,
                galaxies.z.size,
                self._dr17.others.z.size,
                self._dr17.stars.z.size,
            )
        return self._dr17

    def names(self) -> pa.Array:
        return pa.array([], pa.string())

    def staged(self, at: np.ndarray) -> pa.Table:
        """The pass rows of the file rows `at`."""
        table = self.survey.table
        ra, dec = table.read(LAYOUT.ra, at), table.read(LAYOUT.dec, at)
        z = table.read("Z", at).astype(float)
        count = at.size
        return rows.staged(
            self.source,
            {
                "catalogue_id": specobjids(table.read("SPECOBJID", at)).astype(str),
                "mint": np.ones(count, bool),
                "match_ra": ra,
                "match_dec": dec,
                "match_error": np.full(count, MATCH_ERROR),
                "match_z": z,
                "name": names(ra, dec),
                "class": [rows.GALAXY_CLASS] * count,
                "ra": ra,
                "dec": dec,
                "z": z,
                "z_error": table.read("Z_ERR", at),
                "z_frame": [HELIOCENTRIC] * count,
                "z_technique": [SPECTROSCOPIC] * count,
            },
            None,
            None,
        )

    def batches(self, idents: Idents) -> RegionBatches:
        """The rows by sky region, read when the pass iterates them."""
        return self.survey.index.batches(self.staged)

    def parents(self) -> list[Parents]:
        return []
