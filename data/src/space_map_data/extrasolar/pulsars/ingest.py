"""The pulsar passes of the star ingest: ATNF, then McGill, then GPPS.

Each catalogue mints its pulsars in the Pulsar timing table, so a pulsar that
no earlier pass holds has its home there. A pulsar links to an object of an
earlier pass by its claims, and that object keeps its home:
- the SIMBAD object of its names (`atnf.simbad_objects`), and the Gaia DR3
  id that SIMBAD gives that object;
- else what `counterparts` finds at its position: a SIMBAD row of a neutron
  star, or one Gaia star.
Every pulsar with a position mints, also one that no distance places, as a
SIMBAD or Hipparcos star does: placement decides what renders.

A McGill magnetar is the ATNF pulsar of the same position and period
(`same_pulsar`), and then claims its J name. A GPPS pulsar claims the J name
of its ATNF twin: the same J name, the J name as `Jhhmm±ddmm_P`, or
`same_pulsar`. ATNF 2.9.0 lists most GPPS pulsars. The P of an RRAT from
single pulses is no test of a GPPS twin, and the GPPS P replaces it
(`_loose_periods`). A GPPS row takes the YMW16 distance of its beam position
and DM (`catalogues.read_gpps_ymw16`), as ATNF's DIST_DM does.

A pulsar of a Magellanic Cloud is ATNF's of an EXGAL:LMC or EXGAL:SMC
association, or McGill's of an LMC or SMC one. It takes the Cloud's distance
(`distance.in_cloud`), and the Cloud's galaxy is its parent
(`place_parents`). The catalogues' own distances of Cloud members are older
distances of the Cloud: ATNF's DIST_A cites Walker 2012 (LMC) or Storm et
al. 2004 (SMC), and McGill measures its two to the Cloud (its Table 7). So they are
left out, as is YMW16's DM distance: its Galaxy holds no Cloud member. The
ATNF twin of a McGill magnetar is the same object, which McGill places. The
twin of a McGill Cloud magnetar is in that Cloud, also when ATNF names no
Cloud (J0525-6607).

A pulsar in a globular cluster is ATNF's of a GC: association, or of a J name
of Freire's list. It takes the distance of the cluster of Baumgardt's
catalogue whose centre is nearest, within its tidal radius (`_cluster`), and
that cluster is its parent (`place_parents`), by the id of the cluster pass.

A pulsar is a `pulsar`, a `magnetar` (a certain ATNF AXP code, or McGill) or
a `binary pulsar` (ATNF's PB, FB0 or BINARY): the object of a pulsar and its
companion that no catalogue resolves, which carries ATNF's binary values.

The ATNF and McGill rows also carry the mass, the radius and the surface
temperature of the neutron star (`neutron_stars`).
"""

import logging
import math
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import astropy.units as u
import numpy as np
import pyarrow as pa
from astropy.coordinates import ICRS, BarycentricMeanEcliptic, SkyCoord

from space_map_data.extrasolar import sky
from space_map_data.extrasolar.clusters import baumgardt
from space_map_data.extrasolar.clusters.rows import cloud_links
from space_map_data.extrasolar.engine import MATCH_FIELDS, IngestRun, Source
from space_map_data.extrasolar.galaxies.tree import Parents, parent_links
from space_map_data.extrasolar.pulsars import atnf, catalogues, neutron_stars
from space_map_data.extrasolar.pulsars.atnf import Pulsar
from space_map_data.extrasolar.pulsars.catalogues import (
    Cluster,
    Cooling,
    GppsPulsar,
    Magnetar,
    Parallax,
    SystemMasses,
)
from space_map_data.extrasolar.pulsars.counterparts import Claim, counterparts
from space_map_data.extrasolar.pulsars.distance import (
    CLUSTER,
    CLUSTER_MEMBER,
    INDEPENDENT,
    OWN,
    PC_PER_KPC,
    TIMING,
    Measured,
    from_parallax,
    in_cloud,
    list_rank,
    place,
)
from space_map_data.extrasolar.registry import Registry
from space_map_data.extrasolar.sources import distances
from space_map_data.extrasolar.sources.distances import Cloud
from space_map_data.extrasolar.sources.gaia import in_ranges
from space_map_data.extrasolar.sources.simbad import SIMBAD, UNSEEN, SimbadList
from space_map_data.extrasolar.tables import (
    ATNF_PSRCAT,
    FAST_GPPS,
    MCGILL_MAGNETARS,
    METADATA,
    PULSAR_TABLE,
    PULSAR_TIMING,
)

logger = logging.getLogger(__name__)

ATNF = Source(
    name=ATNF_PSRCAT, catalogue="atnf", release="psrcat", home=PULSAR_TABLE, kind=UNSEEN
)
MCGILL = Source(
    name=MCGILL_MAGNETARS,
    catalogue="mcgill",
    release="magnetar",
    home=PULSAR_TABLE,
    kind=UNSEEN,
)
GPPS = Source(
    name=FAST_GPPS, catalogue="gpps", release="number", home=PULSAR_TABLE, kind=UNSEEN
)
PASSES = (ATNF, MCGILL, GPPS)
# Catalogue keys of the distances that no pass of their own brings.
CORNELL = "cornell-pulsar-parallaxes"
BAUMGARDT = "baumgardt-globular-clusters"

PULSAR, BINARY_PULSAR, MAGNETAR = "pulsar", "binary pulsar", "magnetar"
# ATNF's type codes and associations.
AXP, XINS, NRAD, RRAT = "AXP", "XINS", "NRAD", "RRAT"
GLOBULAR_CLUSTER, EXTRAGALACTIC = "GC:", "EXGAL:"
# McGill's designation of a soft gamma repeater, from its bursts.
SOFT_GAMMA_REPEATER = "SGR "
# By the names of ATNF's and McGill's associations.
CLOUDS = {cloud.name: cloud for cloud in distances.CLOUDS}
# The cross-match of another catalogue's pulsar to ATNF.
MATCH_ARCMIN = 5.0
PERIOD_TOLERANCE = 1e-3
# A magnetar spins down by about that much in a decade, so the periods of two
# epochs differ by more.
MAGNETAR_PERIOD_TOLERANCE = 1e-2
# ATNF rounds the period of a beam position to as few as three digits.
NAME_PERIOD_TOLERANCE = 1e-2
DM_SHARE, DM_FLOOR = 0.05, 3.0
# A pulsar can be found at twice or half its period.
HARMONICS = (1.0, 2.0, 0.5)
# The GPPS suffix of a name of the survey, and ATNF's of a beam position.
GPPS_SUFFIX, BEAM_SUFFIX = "g", "_P"
# ATNF's moment of inertia, g cm².
INERTIA = 1e45
SECONDS_PER_YEAR = 365.25 * 86400
MAS_PER_DEG = 3.6e6
MAS_PER_ARCSEC = 1e3

_MATCH = {column.name: column for column in MATCH_FIELDS}
SCHEMA = pa.schema(
    [
        *(
            _MATCH[name]
            for name in (
                "catalogue_id",
                "mint",
                "match_ra",
                "match_dec",
                "match_pmra",
                "match_pmdec",
                "match_error",
                "claims",
                "match_exclude",
            )
        ),
        *dict.fromkeys(
            column
            for table in (METADATA, PULSAR_TIMING)
            for source in PASSES
            for group in table.groups_of(source.name)
            for column in group.columns
        ),
    ]
)


@dataclass(frozen=True)
class Inputs:
    psrcat: Path = atnf.ATNF_FILE
    simbad_names: Path = atnf.SIMBAD_FILE
    magnetars: Path = catalogues.MCGILL_FILE
    gpps: Path = catalogues.GPPS_FILE
    parallaxes: Path = catalogues.PARALLAX_FILE
    clusters: Path = catalogues.BAUMGARDT_FILE
    cluster_pulsars: Path = catalogues.FREIRE_FILE
    gamma_ray: Path = catalogues.FERMI_FILE
    gpps_ymw16: Path = catalogues.GPPS_YMW16_FILE
    masses: Path = catalogues.MASSES_FILE
    cooling: Path = catalogues.COOLING_FILE

    @property
    def paths(self) -> tuple[Path, ...]:
        return tuple(vars(self).values())


DOWNLOADED = Inputs()


@dataclass
class Record:
    """A pass row: Pulsar timing columns in `columns`, a SIMBAD oid that the
    pulsar takes, its claims, and whether a SIMBAD Gaia id links it."""

    source: Source
    catalogue_id: str
    name: str
    cls: str
    columns: dict[str, object]
    oid: int | None = None
    claims: list[Claim] = field(default_factory=list)
    gaia_linked: bool = False
    # The ATNF J names of other pulsars that the pulsar's name matches.
    others: list[str] = field(default_factory=list)
    # The registry IDs of `others`: the pulsar never keeps one by its id.
    exclude: list[int] = field(default_factory=list)
    # The ATNF entry of an ATNF row.
    entry: Pulsar | None = None
    # The name of the Magellanic Cloud that holds the pulsar.
    cloud: str | None = None
    # The Baumgardt id of the globular cluster that holds the pulsar.
    cluster: str | None = None

    def number(self, name: str) -> float | None:
        """The column `name` as a float, None when it holds no number."""
        value = self.columns.get(name)
        return float(value) if isinstance(value, int | float) else None


@dataclass
class Catalogues:
    pulsars: list[Pulsar]
    resolved: dict[str, int]
    magnetars: list[Magnetar]
    gpps: list[GppsPulsar]
    gpps_distances: dict[str, float]
    parallaxes: list[Parallax]
    clusters: list[Cluster]
    cluster_pulsars: frozenset[str]
    gamma_ray: frozenset[str]
    masses: list[SystemMasses]
    cooling: list[Cooling]

    @classmethod
    def read(cls, inputs: Inputs = DOWNLOADED) -> Catalogues:
        missing = [path for path in inputs.paths if not path.exists()]
        if missing:
            derived = inputs.gpps_ymw16 in missing
            raise FileNotFoundError(
                f"pulsar inputs missing: {missing}"
                + (f"; run {catalogues.YMW16_COMMAND}" if derived else "")
            )
        gpps = catalogues.read_gpps(inputs.gpps)
        return cls(
            atnf.read_pulsars(inputs.psrcat),
            atnf.read_simbad(inputs.simbad_names),
            catalogues.read_magnetars(inputs.magnetars),
            gpps,
            catalogues.read_gpps_ymw16(inputs.gpps_ymw16, gpps),
            catalogues.read_parallaxes(inputs.parallaxes),
            catalogues.read_clusters(inputs.clusters),
            catalogues.read_cluster_pulsars(inputs.cluster_pulsars),
            catalogues.read_gamma_ray(inputs.gamma_ray),
            catalogues.read_masses(inputs.masses),
            catalogues.read_cooling(inputs.cooling),
        )


# The Pulsar timing columns of `_position` and `_ecliptic`.
POSITION = (
    "ra",
    "dec",
    "ra_error",
    "dec_error",
    "pmra",
    "pmra_error",
    "pmdec",
    "pmdec_error",
)


def _position(pulsar: Pulsar) -> dict[str, float | None]:
    """The ICRS position of RAJ and DECJ, with errors and proper motion, in
    the Pulsar timing units. None for an ecliptic one."""
    ra_text, dec_text = pulsar.text("RAJ"), pulsar.text("DECJ")
    if ra_text is None or dec_text is None:
        return {}
    dec = atnf.sexagesimal(dec_text)
    ra_error = pulsar.sexagesimal_error("RAJ")
    dec_error = pulsar.sexagesimal_error("DECJ")
    return {
        "ra": 15 * atnf.sexagesimal(ra_text),
        "dec": dec,
        # Seconds of time, on ra·cos dec.
        "ra_error": None
        if ra_error is None
        else ra_error * 15 * math.cos(math.radians(dec)) * MAS_PER_ARCSEC,
        "dec_error": None if dec_error is None else dec_error * MAS_PER_ARCSEC,
        "pmra": pulsar.number("PMRA"),
        "pmra_error": pulsar.error("PMRA"),
        "pmdec": pulsar.number("PMDEC"),
        "pmdec_error": pulsar.error("PMDEC"),
    }


def _ecliptic(found: list[Pulsar]) -> list[dict[str, float | None]]:
    """The ICRS positions of ecliptic ones (ELONG, ELAT, PMELONG, PMELAT).
    Each error is the larger of the two ecliptic errors: they do not turn into
    errors in ra and dec."""
    if not found:
        return []

    def numbers(key: str) -> np.ndarray:
        return np.array(
            [np.nan if (v := p.number(key)) is None else v for p in found], np.float64
        )

    lon, lat = numbers("ELONG"), numbers("ELAT")
    pm_lon, pm_lat = numbers("PMELONG"), numbers("PMELAT")
    moving = np.isfinite(pm_lon) & np.isfinite(pm_lat)
    coord = SkyCoord(
        lon * u.deg,
        lat * u.deg,
        pm_lon_coslat=np.where(moving, pm_lon, 0) * u.mas / u.yr,
        pm_lat=np.where(moving, pm_lat, 0) * u.mas / u.yr,
        frame=BarycentricMeanEcliptic(equinox="J2000"),
    ).transform_to(ICRS())
    out = []
    for at, pulsar in enumerate(found):
        lon_error = pulsar.error("ELONG")
        lat_error = pulsar.error("ELAT")
        errors = [
            error * MAS_PER_DEG * scale
            for error, scale in (
                (lon_error, math.cos(math.radians(lat[at]))),
                (lat_error, 1.0),
            )
            if error is not None
        ]
        pm_errors = [
            error
            for error in (pulsar.error("PMELONG"), pulsar.error("PMELAT"))
            if error is not None
        ]
        error = max(errors) if errors else None
        pm_error = max(pm_errors) if pm_errors and moving[at] else None
        out.append(
            {
                "ra": float(coord.ra.deg[at]),
                "dec": float(coord.dec.deg[at]),
                "ra_error": error,
                "dec_error": error,
                "pmra": float(coord.pm_ra_cosdec.value[at]) if moving[at] else None,
                "pmra_error": pm_error,
                "pmdec": float(coord.pm_dec.value[at]) if moving[at] else None,
                "pmdec_error": pm_error,
            }
        )
    return out


def spin_down(period: float | None, derivative: float | None) -> dict[str, float]:
    """ATNF's characteristic age (yr), surface field (G) and spin-down
    luminosity (erg/s), for Ṗ > 0."""
    if period is None or derivative is None or derivative <= 0:
        return {}
    return {
        "age": period / (2 * derivative) / SECONDS_PER_YEAR,
        "b_surface": 3.2e19 * math.sqrt(period * derivative),
        "edot": 4 * math.pi**2 * INERTIA * derivative / period**3,
    }


def _agrees(period: np.ndarray, at_period: float, tolerance: float) -> np.ndarray:
    """Whether `at_period` agrees with each of `period` within `tolerance`: at
    a harmonic, or as its inverse. A catalogue can give the frequency as the
    period (GPPS's J1935+2200). False where `period` is NaN."""
    with np.errstate(invalid="ignore"):
        return np.any(
            [np.abs(at_period * k - period) <= tolerance * period for k in HARMONICS]
            + [np.abs(at_period * period - 1) <= tolerance],
            axis=0,
        )


def same_pulsar(
    ra: np.ndarray,
    dec: np.ndarray,
    period: np.ndarray,
    dm: np.ndarray,
    found: tuple[float, float, float | None, float | None],
    tolerance: float = PERIOD_TOLERANCE,
    loose: np.ndarray | None = None,
    eligible: np.ndarray | None = None,
) -> int | None:
    """The nearest of the pulsars (arrays, NaN where unknown) within
    MATCH_ARCMIN of `found` (ra, dec, P, DM) that is that pulsar: its P
    agrees (`_agrees`), or one of the two has no P and their DMs agree within
    the larger of DM_SHARE and DM_FLOOR. Two P that disagree are two pulsars,
    unless the pulsar's P is `loose` (`_loose_periods`). A DM is no test
    beside two P that agree: GPPS revises DMs by more."""
    at_ra, at_dec, at_period, at_dm = found
    separation = sky.separation(ra, dec, at_ra, at_dec)
    with np.errstate(invalid="ignore"):
        dm_agrees = (
            np.abs(dm - at_dm) <= np.fmax(DM_SHARE * dm, DM_FLOOR)
            if at_dm is not None
            else np.zeros(dm.size, bool)
        )
    untimed = np.isnan(period) if at_period is not None else np.ones(period.size, bool)
    if loose is not None:
        untimed |= loose
    same = untimed & dm_agrees
    if at_period is not None:
        same |= _agrees(period, at_period, tolerance)
    ok = (separation <= MATCH_ARCMIN * 60) & same
    if eligible is not None:
        ok &= eligible
    if not ok.any():
        return None
    return int(np.flatnonzero(ok)[np.argmin(separation[ok])])


def _loose_periods(records: Sequence[Record]) -> np.ndarray:
    """Whether the P of each ATNF row is no test of a match: an RRAT's with
    no Ṗ, which rests on the intervals of a few single pulses and can be an
    alias of any period that divides them (J1753-12: 3 pulses, Burke-Spolaor
    & Bailes 2010; GPPS times it at 0.358 s, not 0.405 s)."""
    return np.array(
        [
            r.entry is not None
            and RRAT in r.entry.codes
            and r.columns.get("period_derivative") is None
            for r in records
        ],
        bool,
    )


def _parallaxes(parallaxes: list[Parallax], names: Iterable[str]) -> list[Measured]:
    wanted = set(names)
    return [
        found
        for parallax in parallaxes
        if wanted & set(parallax.names)
        and (
            found := from_parallax(
                parallax.parallax,
                parallax.error,
                list_rank(parallax.method),
                CORNELL,
                parallax.reference,
            )
        )
        is not None
    ]


def _cluster(pulsar: Pulsar, position: dict, clusters: list[Cluster]) -> Cluster | None:
    """The cluster whose centre is nearest, within its tidal radius."""
    if not clusters:
        return None
    ra = np.array([c.ra for c in clusters])
    dec = np.array([c.dec for c in clusters])
    separation = sky.separation(ra, dec, position["ra"], position["dec"])
    tidal = np.array([c.tidal_radius / (c.distance * PC_PER_KPC) for c in clusters])
    inside = np.flatnonzero(separation <= np.degrees(tidal) * 3600)
    if not inside.size:
        logger.info("ATNF: %s is in no cluster of Baumgardt", pulsar.psrj)
        return None
    return clusters[int(inside[np.argmin(separation[inside])])]


def _atnf_measured(
    pulsar: Pulsar, parallaxes: list[Parallax], cloud: Cloud | None
) -> list[Measured]:
    """ATNF's measured distances of a pulsar, and those of Chatterjee's list.
    A Cloud member has the Cloud's distance in place of DIST_A. A DIST_A from
    the paper of PX is that paper's distance from its parallax, with priors
    or a bias correction. It takes the place and the rank of PX."""
    found = [] if cloud is None else [in_cloud(cloud)]
    parallax, error = pulsar.number("PX"), pulsar.error("PX")
    timing = None
    if parallax is not None and error is not None:
        timing = from_parallax(
            parallax, error, TIMING, ATNF_PSRCAT, pulsar.reference("PX")
        )
    distance, reference = pulsar.number("DIST_A"), pulsar.reference("DIST_A")
    if cloud is None and distance is not None:
        rank = OWN
        if (
            timing is not None
            and reference is not None
            and timing.reference == reference
        ):
            rank, timing = TIMING, None
        error = pulsar.error("DIST_A")
        found.append(
            Measured(distance, error, error, INDEPENDENT, rank, ATNF_PSRCAT, reference)
        )
    if timing is not None:
        found.append(timing)
    return found + _parallaxes(parallaxes, pulsar.names)


def _atnf_record(
    pulsar: Pulsar,
    position: dict,
    found: Catalogues,
    measured: list[Measured],
    oid: int | None,
    cloud: Cloud | None,
) -> Record:
    period, period_error = pulsar.period
    derivative, derivative_error = pulsar.period_derivative
    codes = pulsar.codes
    member = any(a.startswith(GLOBULAR_CLUSTER) for a in pulsar.associations)
    cluster = (
        _cluster(pulsar, position, found.clusters)
        if member or pulsar.psrj in found.cluster_pulsars
        else None
    )
    if cluster is not None:
        error = cluster.distance_error
        measured = [
            *measured,
            Measured(
                cluster.distance,
                error,
                error,
                CLUSTER,
                CLUSTER_MEMBER,
                BAUMGARDT,
                cluster.name,
            ),
        ]
    # YMW16's Galaxy holds no Cloud member.
    ymw16 = None if cloud is not None else pulsar.number("DIST_DM")
    placed = place(
        measured,
        ATNF_PSRCAT,
        bounds=(pulsar.number("DIST_AMN"), pulsar.number("DIST_AMX")),
        ymw16=ymw16,
    )
    cls = MAGNETAR if AXP in codes else BINARY_PULSAR if pulsar.binary else PULSAR
    columns = {
        "pulsar_name": pulsar.psrj,
        "pulsar_b_name": pulsar.psrb,
        **position,
        "epoch": pulsar.epoch("POSEPOCH") or pulsar.epoch("PEPOCH"),
        "period": period,
        "period_error": period_error,
        "period_derivative": derivative,
        "period_derivative_error": derivative_error,
        **spin_down(period, derivative),
        "dm": pulsar.number("DM"),
        "dm_error": pulsar.error("DM"),
        "distance_ymw16": None if ymw16 is None else ymw16 * PC_PER_KPC,
        "binary_model": pulsar.text("BINARY"),
        "binary_period": pulsar.binary_period,
        "projected_semi_major_axis": pulsar.number("A1"),
        "eccentricity": pulsar.eccentricity,
        "companion_mass": pulsar.number("M2"),
        "companion_type": pulsar.text("BINCOMP"),
        **placed.columns,
        "type_atnf": pulsar.type,
        "radio": NRAD not in codes,
        "gamma_ray": pulsar.psrj in found.gamma_ray,
        "x_ray": bool(codes & {AXP, XINS}),
        "axp": AXP in codes,
    }
    return Record(
        ATNF,
        pulsar.psrj,
        f"PSR {pulsar.psrb or pulsar.psrj}",
        cls,
        columns,
        oid,
        entry=pulsar,
        cloud=None if cloud is None else cloud.name,
        cluster=None if cluster is None else cluster.name,
    )


def _cloud(pulsar: Pulsar) -> Cloud | None:
    for association in pulsar.associations:
        if association.startswith(EXTRAGALACTIC):
            found = CLOUDS.get(association.removeprefix(EXTRAGALACTIC))
            if found is not None:
                return found
    return None


def _atnf_records(
    found: Catalogues, counts: Counter[str]
) -> tuple[list[Record], dict[str, list[Measured]]]:
    """The ATNF rows, and the measured distances of each by J name."""
    oids = atnf.simbad_objects(found.pulsars, found.resolved)
    equatorial = [_position(p) for p in found.pulsars]
    ecliptic = iter(
        _ecliptic([p for p, at in zip(found.pulsars, equatorial) if not at])
    )
    records, measured_of = [], {}
    for pulsar, position in zip(found.pulsars, equatorial):
        position = position or next(ecliptic)
        cloud = _cloud(pulsar)
        if cloud is not None:
            counts[f"atnf: in the {cloud.name}"] += 1
        measured = _atnf_measured(pulsar, found.parallaxes, cloud)
        measured_of[pulsar.psrj] = measured
        records.append(
            _atnf_record(
                pulsar, position, found, measured, oids.get(pulsar.psrj), cloud
            )
        )
    return records, measured_of


def _arrays(records: Sequence[Record], *names: str) -> list[np.ndarray]:
    return [
        np.array(
            [np.nan if (v := r.columns.get(name)) is None else v for r in records],
            np.float64,
        )
        for name in names
    ]


def _magnetar_records(
    found: Catalogues,
    atnf_rows: list[Record],
    measured_of: dict[str, list[Measured]],
    counts: Counter[str],
) -> list[Record]:
    """The McGill rows. The ATNF twin of a Cloud magnetar is in that Cloud
    too: its row in `atnf_rows` and its `measured_of` are made again with
    the Cloud."""
    ra, dec, period, dm = _arrays(atnf_rows, "ra", "dec", "period", "dm")
    records = []
    for magnetar in found.magnetars:
        at = same_pulsar(
            ra,
            dec,
            period,
            dm,
            (magnetar.ra, magnetar.dec, magnetar.period, None),
            MAGNETAR_PERIOD_TOLERANCE,
        )
        measured = []
        if magnetar.cloud is not None:
            counts[f"mcgill: in the {magnetar.cloud}"] += 1
            measured.append(in_cloud(CLOUDS[magnetar.cloud]))
        elif magnetar.distance is not None:
            measured.append(
                Measured(
                    magnetar.distance,
                    magnetar.distance_minus,
                    magnetar.distance_plus,
                    INDEPENDENT,
                    OWN,
                    MCGILL_MAGNETARS,
                    magnetar.distance_reference,
                )
            )
        measured += _parallaxes(found.parallaxes, [magnetar.name])
        if at is not None and magnetar.cloud is not None and not atnf_rows[at].cloud:
            counts[f"atnf: in the {magnetar.cloud}, by McGill"] += 1
            pulsar = atnf_rows[at].entry
            assert pulsar is not None  # every ATNF row has its entry
            cloud = CLOUDS[magnetar.cloud]
            own = _atnf_measured(pulsar, found.parallaxes, cloud)
            position = {key: atnf_rows[at].columns[key] for key in POSITION}
            oid = atnf_rows[at].oid
            atnf_rows[at] = _atnf_record(pulsar, position, found, own, oid, cloud)
            measured_of[pulsar.psrj] = own
        twin = None if at is None else atnf_rows[at]
        if twin is not None:
            measured += measured_of[twin.catalogue_id]
        placed = place(measured, MCGILL_MAGNETARS)
        spin = {
            "age": magnetar.age,
            "b_surface": magnetar.b_surface,
            "edot": magnetar.edot,
        }
        columns = {
            "pulsar_name": magnetar.name,
            "ra": magnetar.ra,
            "dec": magnetar.dec,
            "ra_error": None
            if magnetar.ra_error is None
            else magnetar.ra_error * MAS_PER_ARCSEC,
            "dec_error": None
            if magnetar.dec_error is None
            else magnetar.dec_error * MAS_PER_ARCSEC,
            "period": magnetar.period,
            "period_error": magnetar.period_error,
            "period_derivative": magnetar.period_derivative,
            "period_derivative_error": magnetar.period_derivative_error,
            **spin,
            **placed.columns,
            "radio": magnetar.radio,
            "x_ray": True,
            "axp": True,
            "soft_gamma_repeater": magnetar.name.startswith(SOFT_GAMMA_REPEATER),
        }
        record = Record(
            MCGILL,
            magnetar.name,
            magnetar.name,
            MAGNETAR,
            columns,
            cloud=magnetar.cloud,
        )
        if twin is not None:
            counts["mcgill: ATNF pulsars"] += 1
            record.claims.append((ATNF.catalogue, ATNF.release, twin.catalogue_id))
        records.append(record)
    return records


def _gpps_records(
    found: Catalogues, atnf_rows: list[Record], counts: Counter[str]
) -> list[Record]:
    """Keep earlier GPPS IDs when ATNF adds those pulsars. Reserve a shared
    name for the matching period because distinct GPPS pulsars can share it."""
    names = {r.catalogue_id: at for at, r in enumerate(atnf_rows)}
    ra, dec, period, dm = _arrays(atnf_rows, "ra", "dec", "period", "dm")
    loose = _loose_periods(atnf_rows)

    def candidates_of(pulsar: GppsPulsar) -> list[str]:
        base = pulsar.name.removesuffix(GPPS_SUFFIX)
        return sorted(names.keys() & {pulsar.name, base, base + BEAM_SUFFIX})

    def agrees(name: str, pulsar: GppsPulsar) -> bool:
        found = period[names[name]]
        return bool(
            pulsar.period is not None
            and np.isfinite(found)
            and _agrees(found, pulsar.period, NAME_PERIOD_TOLERANCE)
        )

    preferred = {
        pulsar.number: [name for name in candidates_of(pulsar) if agrees(name, pulsar)]
        for pulsar in found.gpps
    }
    reserved = {name for matched in preferred.values() for name in matched}
    available = np.array([name not in reserved for name in names], dtype=bool)
    records = []
    for pulsar in found.gpps:
        candidates = candidates_of(pulsar)
        matching = preferred[pulsar.number]
        named = matching or [
            name
            for name in candidates
            if name not in reserved
            and (
                pulsar.period is None
                or not np.isfinite(period[names[name]])
                or loose[names[name]]
            )
        ]
        counts["gpps: ATNF names of another period"] += len(candidates) - len(named)
        at = names[named[0]] if named else None
        if at is not None:
            counts["gpps: in ATNF by name"] += 1
        elif (
            at := same_pulsar(
                ra,
                dec,
                period,
                dm,
                (pulsar.ra, pulsar.dec, pulsar.period, pulsar.dm),
                loose=loose,
                eligible=available,
            )
        ) is not None:
            counts["gpps: in ATNF by position"] += 1
        if at is not None and loose[at] and pulsar.period is not None:
            atnf_rows[at].columns["period"] = None
            atnf_rows[at].columns["period_error"] = None
            counts["gpps: periods that replace a loose ATNF one"] += 1
        ymw16 = found.gpps_distances.get(pulsar.number)
        columns: dict[str, object] = {
            "pulsar_name": pulsar.name,
            "ra": pulsar.ra,
            "dec": pulsar.dec,
            "period": pulsar.period,
            "dm": pulsar.dm,
            "distance_ymw16": None if ymw16 is None else ymw16 * PC_PER_KPC,
            **place([], FAST_GPPS, ymw16=ymw16).columns,
            "radio": True,
        }
        record = Record(GPPS, pulsar.number, f"PSR {pulsar.name}", PULSAR, columns)
        record.others = [name for name in candidates if name not in named]
        if at is not None:
            record.claims.append(
                (ATNF.catalogue, ATNF.release, atnf_rows[at].catalogue_id)
            )
        records.append(record)
    return records


def _add_neutron_star_values(
    found: Catalogues,
    atnf_rows: list[Record],
    magnetars: list[Record],
    counts: Counter[str],
) -> None:
    """Add the columns of `neutron_stars` to the ATNF and McGill rows. The
    McGill rows are in the order of `found.magnetars`."""
    twins = {
        claim[2]
        for record in magnetars
        for claim in record.claims
        if claim[:2] == (ATNF.catalogue, ATNF.release)
    }

    def row(record: Record, magnetar: Magnetar | None) -> neutron_stars.Row:
        b_name = record.columns.get("pulsar_b_name")
        return neutron_stars.Row(
            record.source.name,
            (record.catalogue_id, *([b_name] if isinstance(b_name, str) else [])),
            record.cls == MAGNETAR,
            record.number("period"),
            record.number("age"),
            record.number("b_surface"),
            magnetar,
        )

    rows = [row(r, None) for r in atnf_rows]
    rows += [row(r, m) for r, m in zip(magnetars, found.magnetars, strict=True)]
    values = neutron_stars.neutron_star_values(
        rows,
        found.masses,
        found.cooling,
        frozenset(at for at, r in enumerate(atnf_rows) if r.catalogue_id in twins),
        counts,
    )
    for record, columns in zip([*atnf_rows, *magnetars], values, strict=True):
        record.columns.update(columns)


def build_records(
    found: Catalogues, simbad_list: SimbadList
) -> tuple[list[Record], Counter[str]]:
    """The rows of the three passes, in pass order, with their SIMBAD claims."""
    counts: Counter[str] = Counter()
    atnf_rows, measured_of = _atnf_records(found, counts)
    magnetars = _magnetar_records(found, atnf_rows, measured_of, counts)
    _add_neutron_star_values(found, atnf_rows, magnetars, counts)
    records = [*atnf_rows, *magnetars, *_gpps_records(found, atnf_rows, counts)]
    for record in records:
        if record.oid is None:
            continue
        record.claims.append((SIMBAD.catalogue, SIMBAD.release, str(record.oid)))
        listed = simbad_list.objects.get(record.oid)
        if listed is not None and listed.gaia is not None:
            record.claims.append(("gaia", "dr3", str(listed.gaia)))
            record.gaia_linked = True
    return records, counts


def _match(records: Sequence[Record]) -> dict[str, np.ndarray]:
    """The match columns: the position at the Gaia epoch and its error in
    arcsec, the position error and the proper motion carried over the years."""
    ra, dec, pmra, pmdec, epoch = _arrays(
        records, "ra", "dec", "pmra", "pmdec", "epoch"
    )
    ra_error, dec_error, pmra_error, pmdec_error = _arrays(
        records, "ra_error", "dec_error", "pmra_error", "pmdec_error"
    )
    dated = np.isfinite(epoch)
    pmra, pmdec = np.where(dated, pmra, np.nan), np.where(dated, pmdec, np.nan)
    match_ra, match_dec = sky.to_gaia_epoch(ra, dec, pmra, pmdec, np.nan_to_num(epoch))
    years = np.abs(sky.GAIA_EPOCH - epoch)
    drift = np.fmax(pmra_error, pmdec_error) * years
    error = np.hypot(np.fmax(ra_error, dec_error), np.nan_to_num(drift))
    return {
        "match_ra": match_ra,
        "match_dec": match_dec,
        "match_pmra": pmra,
        "match_pmdec": pmdec,
        "match_error": error / MAS_PER_ARCSEC,
    }


def engine_rows(records: Sequence[Record]) -> pa.Table:
    """The pass rows of `records`."""
    match = _match(records)
    rows = []
    for at, record in enumerate(records):
        row = {name: values[at] for name, values in match.items()}
        rows.append(
            {
                **{k: None if math.isnan(v) else v for k, v in row.items()},
                **record.columns,
                "catalogue_id": record.catalogue_id,
                "mint": True,
                "match_exclude": record.exclude,
                "claims": [
                    dict(zip(("catalogue", "release", "catalogue_id"), claim))
                    for claim in record.claims
                ],
                "name": record.name,
                "class": record.cls,
            }
        )
    return pa.Table.from_pylist(rows, SCHEMA)


def add_claims(
    records: list[Record], simbad_list: SimbadList, run: IngestRun
) -> Counter[str]:
    """Add the claims that `counterparts` finds. A pulsar with its own SIMBAD
    row looks for a Gaia star only; one found at another SIMBAD row claims that
    row's oid in place of its unlisted object."""
    match = _match(records)
    on_row = np.array(
        [
            r.oid is not None
            and r.oid in simbad_list.objects
            and simbad_list.is_row(r.oid)
            for r in records
        ],
        bool,
    )
    error = np.where([r.gaia_linked for r in records], np.nan, match["match_error"])
    found = counterparts(
        run,
        match["match_ra"],
        match["match_dec"],
        error,
        on_row,
        np.isfinite(match["match_pmra"]) & np.isfinite(match["match_pmdec"]),
        frozenset(str(r.oid) for r in records if r.oid is not None),
    )
    counts: Counter[str] = Counter()
    for record, claim in zip(records, found):
        if claim is None:
            continue
        if claim[0] == SIMBAD.catalogue:
            record.claims = [c for c in record.claims if c[0] != SIMBAD.catalogue]
            counts["simbad rows by position"] += 1
        else:
            counts["gaia by position"] += 1
        record.claims.append(claim)
    counts["simbad gaia links"] = sum(r.gaia_linked for r in records)
    counts["simbad objects"] = sum(r.oid is not None for r in records)
    return counts


def exclude_others(registry: Registry, records: list[Record]) -> None:
    """Set the `exclude` of each record to the registry IDs of its `others`,
    so that its id keeps none of them."""
    position = {
        r.catalogue_id: (r.columns["ra"], r.columns["dec"])
        for r in records
        if r.source is ATNF
    }
    names = sorted({name for r in records for name in r.others} & position.keys())
    if not names:
        return
    ra, dec = np.array([position[name] for name in names], np.float64).T
    regions = {
        near
        for region in sky.region_of(sky.cells(ra, dec)).tolist()
        for near in (region, *sky.neighbour_regions(region))
    }
    found = registry.lookup(ATNF.catalogue, ATNF.release, names, sorted(regions))
    ids = {name: id_ for name, id_ in zip(names, found.tolist()) if id_}
    for record in records:
        record.exclude = [ids[name] for name in record.others if name in ids]


def add_pulsars(
    run: IngestRun,
    simbad_list: SimbadList,
    found: Catalogues,
    ranges: list[tuple[int, int]] | None = None,
) -> list[Record]:
    """Run the three pulsar passes; returns their rows, which the star systems
    read (`binaries`). With `ranges`, the ingest is partial and keeps the
    pulsars in those pixel ranges."""
    records, counts = build_records(found, simbad_list)
    exclude_others(run.registry, records)
    if ranges is not None:
        match = _match(records)
        inside = in_ranges(match["match_ra"], match["match_dec"], ranges)
        records = [r for r, keep in zip(records, inside, strict=True) if keep]
    counts += add_claims(records, simbad_list, run)
    for source in PASSES:
        mine = [r for r in records if r.source is source]
        counts[f"{source.name}: rows"] = len(mine)
        run.add(source, [engine_rows(mine)], ranges is None)
    for record in records:
        counts[f"class: {record.cls}"] += 1
        method = record.columns.get("distance_method")
        placed = record.columns.get("distance") is not None
        counts[f"distance: {method or 'none'}{'' if placed else ' (not placed)'}"] += 1
    logger.info("pulsars: %s", dict(sorted(counts.items())))
    return records


def place_parents(records: Sequence[Record]) -> list[Parents]:
    """The Cloud and the globular cluster of each pulsar in one, by pass."""
    clusters = (baumgardt.SOURCE.catalogue, baumgardt.SOURCE.release)
    found = []
    for source in PASSES:
        own = (source.catalogue, source.release)
        mine = [r for r in records if r.source is source]
        clouds = {r.catalogue_id: r.cloud for r in mine if r.cloud is not None}
        if clouds:
            links = cloud_links(own, list(clouds), list(clouds.values()))
            found.append(Parents(f"{source.name} Magellanic Clouds", links))
        held = {r.catalogue_id: r.cluster for r in mine if r.cluster is not None}
        if held:
            links = parent_links(own, list(held), clusters, list(held.values()))
            found.append(Parents(f"{source.name} globular clusters", links))
    return found
