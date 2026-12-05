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
(`same_pulsar`), and then claims its J name. So does a GPPS pulsar that ATNF
lists, by J name, as `Jhhmm±ddmm_P` or by `same_pulsar`: ATNF 2.9.0 lists
most of them. A GPPS row takes YMW16's distance for its beam position and DM
(`catalogues.read_gpps_ymw16`), as ATNF's DIST_DM does.

The pulsars of the Magellanic Clouds wait for the galaxies: they are no rows.
They are ATNF's of an EXGAL:LMC or EXGAL:SMC association, McGill's of an LMC
or SMC one, and the ATNF twins of the latter.

A pulsar is a `pulsar`, a `magnetar` (a certain ATNF AXP code, or McGill) or
a `binary pulsar` (ATNF's PB, FB0 or BINARY): the object of a pulsar and its
companion that no catalogue resolves, which carries ATNF's binary values.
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
from space_map_data.extrasolar.engine import MATCH_FIELDS, IngestRun, Source
from space_map_data.extrasolar.pulsars import atnf, catalogues
from space_map_data.extrasolar.pulsars.atnf import Pulsar
from space_map_data.extrasolar.pulsars.catalogues import (
    Cluster,
    GppsPulsar,
    Magnetar,
    Parallax,
)
from space_map_data.extrasolar.pulsars.counterparts import Claim, counterparts
from space_map_data.extrasolar.pulsars.distance import (
    CLUSTER,
    INDEPENDENT,
    PC_PER_KPC,
    Measured,
    from_parallax,
    place,
)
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
AXP, XINS, NRAD = "AXP", "XINS", "NRAD"
GLOBULAR_CLUSTER, EXTRAGALACTIC = "GC:", "EXGAL:"
CLOUDS = frozenset({"LMC", "SMC"})
# The cross-match of another catalogue's pulsar to ATNF.
MATCH_ARCMIN = 5.0
PERIOD_TOLERANCE = 1e-3
# A magnetar spins down by about that much in a decade, so the periods of two
# epochs differ by more.
MAGNETAR_PERIOD_TOLERANCE = 1e-2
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


def same_pulsar(
    ra: np.ndarray,
    dec: np.ndarray,
    period: np.ndarray,
    dm: np.ndarray,
    found: tuple[float, float, float | None, float | None],
    tolerance: float = PERIOD_TOLERANCE,
) -> int | None:
    """The nearest of the pulsars (arrays, NaN where unknown) within
    MATCH_ARCMIN of `found` (ra, dec, P, DM) whose P agrees at a harmonic
    within `tolerance`, and whose DM agrees within the larger of DM_SHARE and
    DM_FLOOR where both have one."""
    at_ra, at_dec, at_period, at_dm = found
    if at_period is None:
        return None
    separation = sky.separation(ra, dec, at_ra, at_dec)
    ok = separation <= MATCH_ARCMIN * 60
    with np.errstate(invalid="ignore"):
        ok &= np.any(
            [np.abs(at_period * k - period) <= tolerance * period for k in HARMONICS],
            axis=0,
        )
        if at_dm is not None:
            limit = np.fmax(DM_SHARE * dm, DM_FLOOR)
            ok &= np.isnan(dm) | (np.abs(dm - at_dm) <= limit)
    if not ok.any():
        return None
    return int(np.flatnonzero(ok)[np.argmin(separation[ok])])


def _parallaxes(parallaxes: list[Parallax], names: Iterable[str]) -> list[Measured]:
    wanted = set(names)
    return [
        found
        for parallax in parallaxes
        if wanted & set(parallax.names)
        and (
            found := from_parallax(
                parallax.parallax, parallax.error, CORNELL, parallax.reference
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


def _atnf_measured(pulsar: Pulsar, parallaxes: list[Parallax]) -> list[Measured]:
    found = []
    distance = pulsar.number("DIST_A")
    if distance is not None:
        error = pulsar.error("DIST_A")
        found.append(
            Measured(
                distance,
                error,
                error,
                INDEPENDENT,
                ATNF_PSRCAT,
                pulsar.reference("DIST_A"),
            )
        )
    parallax, error = pulsar.number("PX"), pulsar.error("PX")
    if parallax is not None and error is not None:
        timing = from_parallax(parallax, error, ATNF_PSRCAT, pulsar.reference("PX"))
        if timing is not None:
            found.append(timing)
    return found + _parallaxes(parallaxes, pulsar.names)


def _atnf_record(
    pulsar: Pulsar,
    position: dict,
    found: Catalogues,
    measured: list[Measured],
    oid: int | None,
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
    placed = place(
        measured,
        ATNF_PSRCAT,
        cluster=None
        if cluster is None
        else Measured(
            cluster.distance,
            cluster.distance_error,
            cluster.distance_error,
            CLUSTER,
            BAUMGARDT,
            cluster.name,
        ),
        bounds=(pulsar.number("DIST_AMN"), pulsar.number("DIST_AMX")),
        ymw16=pulsar.number("DIST_DM"),
    )
    ymw16 = pulsar.number("DIST_DM")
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
    )


def _in_clouds(pulsar: Pulsar) -> bool:
    return any(
        a.startswith(EXTRAGALACTIC) and a.removeprefix(EXTRAGALACTIC) in CLOUDS
        for a in pulsar.associations
    )


def _atnf_records(
    found: Catalogues, counts: Counter[str]
) -> tuple[list[Record], dict[str, list[Measured]]]:
    """The ATNF rows, and the measured distances of each by J name."""
    oids = atnf.simbad_objects(found.pulsars, found.resolved)
    kept = [p for p in found.pulsars if not _in_clouds(p)]
    counts["atnf: in the Magellanic Clouds"] = len(found.pulsars) - len(kept)
    equatorial = [_position(p) for p in kept]
    ecliptic = iter(_ecliptic([p for p, at in zip(kept, equatorial) if not at]))
    records, measured_of = [], {}
    for pulsar, position in zip(kept, equatorial):
        position = position or next(ecliptic)
        measured = _atnf_measured(pulsar, found.parallaxes)
        measured_of[pulsar.psrj] = measured
        records.append(
            _atnf_record(pulsar, position, found, measured, oids.get(pulsar.psrj))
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
) -> tuple[list[Record], set[str]]:
    """The McGill rows, and the J names of the ATNF twins of its magnetars
    in the Magellanic Clouds, which ATNF may not place there."""
    ra, dec, period, dm = _arrays(atnf_rows, "ra", "dec", "period", "dm")
    records, in_clouds = [], set()
    for magnetar in found.magnetars:
        at = same_pulsar(
            ra,
            dec,
            period,
            dm,
            (magnetar.ra, magnetar.dec, magnetar.period, None),
            MAGNETAR_PERIOD_TOLERANCE,
        )
        twin = None if at is None else atnf_rows[at]
        if magnetar.clouds:
            counts["mcgill: in the Magellanic Clouds"] += 1
            if twin is not None:
                in_clouds.add(twin.catalogue_id)
            continue
        measured = []
        if magnetar.distance is not None:
            measured.append(
                Measured(
                    magnetar.distance,
                    magnetar.distance_minus,
                    magnetar.distance_plus,
                    INDEPENDENT,
                    MCGILL_MAGNETARS,
                    magnetar.distance_reference,
                )
            )
        measured += _parallaxes(found.parallaxes, [magnetar.name])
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
        }
        record = Record(MCGILL, magnetar.name, magnetar.name, MAGNETAR, columns)
        if twin is not None:
            counts["mcgill: ATNF pulsars"] += 1
            record.claims.append((ATNF.catalogue, ATNF.release, twin.catalogue_id))
        records.append(record)
    return records, in_clouds


def _gpps_records(
    found: Catalogues, atnf_rows: list[Record], counts: Counter[str]
) -> list[Record]:
    """The GPPS rows. One that ATNF lists claims ATNF's J name, so the ID
    that it minted before ATNF listed it stays."""
    names = {r.catalogue_id for r in atnf_rows}
    ra, dec, period, dm = _arrays(atnf_rows, "ra", "dec", "period", "dm")
    records = []
    for pulsar in found.gpps:
        base = pulsar.name.removesuffix(GPPS_SUFFIX)
        named = sorted(names & {pulsar.name, base, base + BEAM_SUFFIX})
        twin = named[0] if named else None
        if twin is not None:
            counts["gpps: in ATNF by name"] += 1
        elif (
            at := same_pulsar(
                ra, dec, period, dm, (pulsar.ra, pulsar.dec, pulsar.period, pulsar.dm)
            )
        ) is not None:
            counts["gpps: in ATNF by position"] += 1
            twin = atnf_rows[at].catalogue_id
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
        if twin is not None:
            record.claims.append((ATNF.catalogue, ATNF.release, twin))
        records.append(record)
    return records


def build_records(
    found: Catalogues, simbad_list: SimbadList
) -> tuple[list[Record], Counter[str]]:
    """The rows of the three passes, in pass order, with their SIMBAD claims."""
    counts: Counter[str] = Counter()
    atnf_rows, measured_of = _atnf_records(found, counts)
    magnetars, in_clouds = _magnetar_records(found, atnf_rows, measured_of, counts)
    atnf_rows = [r for r in atnf_rows if r.catalogue_id not in in_clouds]
    counts["atnf: twins of McGill's magnetars in the Clouds"] = len(in_clouds)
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


def add_pulsars(
    run: IngestRun,
    simbad_list: SimbadList,
    found: Catalogues,
    ranges: list[tuple[int, int]] | None = None,
) -> Counter[str]:
    """Run the three pulsar passes; returns counts for the log. With `ranges`,
    the ingest is partial and keeps the pulsars in those pixel ranges."""
    records, counts = build_records(found, simbad_list)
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
    return counts
