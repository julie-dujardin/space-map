"""The orbit of a pair in each orbit source, as the secondary's about the
primary.

`Elements` hold that relative orbit on the plane of the sky (`frame`): P in
d, a in AU or arcsec, angles in degrees, epochs as JD. ω is the secondary's.
Ω is the ascending node when `node_ascending` is true, else either node:
(Ω, ω) and (Ω + 180°, ω + 180°) give the same track on the sky.

Whose ω each source gives:
- ORB6 and the visual orbits of the MSC: the secondary's, from the node as
  listed. The last WDS measures test it: 2,708 ORB6 orbits put the secondary
  at the measured position angle, 158 at 180° from it. The MSC's `known`
  tells its visual orbits (`orbits.msc_orbits`).
- the other orbits of the MSC, from velocities, eclipses or light time, and
  SBX and the spectroscopic orbits of Gaia: the primary's.
- a paper: as its `arg_periastron_of` says. A paper that does not say gives
  the primary's: Kepler-34 and -35 then have their primary eclipse at
  ω + ν = 90°, and Kepler-16 has the ω of its Gaia orbit.
- OEC: the secondary's with a node (a visual orbit), else the primary's.
- ATNF: the pulsar's, the primary's (`timing_elements`).
- an X-ray binary: the compact object's, the secondary's (`xray_elements`).
- a Gaia astrometric orbit: the photocentre's. The photocentre is at
  −(B − β) times the secondary's offset, with B = m2 / (m1 + m2) and β the
  secondary's share of the light. Its i and Ω are the secondary's. Its ω
  and a give the secondary's only with both masses and the flux ratio. An
  AstroSpectroSB1 or SB2 orbit has the primary's ω from its velocities,
  which also fix the ascending node. Gaia DR4 gives the Campbell elements a,
  i, Ω and ω. A VIMO orbit's a is the variable star's, so its ω and a stay
  unknown.

The secondary's ω is the primary's + 180°. A secondary in front of the
primary, at the primary eclipse, is at ω + ν = 270°. The mean anomaly at the
epoch says where the pair is: 0 at periastron, from ω + ν = 270° at a primary
eclipse, λ − ω at the osculating epoch of a fit that gives the mean
longitude λ.
"""

import math
import statistics
from collections import defaultdict
from collections.abc import Iterable
from typing import TYPE_CHECKING, NamedTuple

from space_map_data.constants.stars import binaries
from space_map_data.constants.stars.families import NEUTRON_STAR
from space_map_data.constants.stars.xray_ephemerides import (
    EPHEMERIDES,
    Ephemeris,
    Event,
)
from space_map_data.download.providers.stars import orb6
from space_map_data.extrasolar import frame
from space_map_data.extrasolar.exoplanets.catalogues import OEC
from space_map_data.extrasolar.frame import mean_anomaly_from_true
from space_map_data.extrasolar.pulsars.atnf import MJD_J2000, Pulsar
from space_map_data.extrasolar.sources.gaia_orbits import (
    ASTRO_SPECTRO,
    ASTROMETRIC,
    ECLIPSING,
    REFERENCE_JD,
    VIMO,
)
from space_map_data.extrasolar.sources.xray_orbits import (
    disk_node,
    donor_mass,
    orbit_inclination,
)
from space_map_data.extrasolar.systems.nodes import GAIA_ORBITS, VISUAL_ORBIT
from space_map_data.extrasolar.systems.orbits import (
    LITERATURE,
    MSC,
    ORB6,
    SBX,
    TRANSIT,
)
from space_map_data.extrasolar.systems.parallax import KMS
from space_map_data.extrasolar.tables import ATNF_PSRCAT

if TYPE_CHECKING:
    # A cycle: xray_binaries reads the pairs, which read these elements.
    from space_map_data.extrasolar.sources.xray_binaries import XrayBinary

# Where the mean anomaly at the epoch comes from.
PERIASTRON, ECLIPSE, OSCULATING = "periastron", "eclipse", "osculating"
CONJUNCTION = "conjunction"
# An ephemeris fixes the phase while its error stays under this share of an
# orbit at PHASE_CHECK (JD of 2030.0), a fixed date, so that an export does
# not depend on the day it runs.
PHASE_TOLERANCE = 0.1
PHASE_CHECK = 2462502.5
# A secondary in front of the primary is at this ω + ν.
IN_FRONT = 270.0
# How far the e of a measured orbit can be from the measured e of an X-ray
# model: a larger difference is an older solution of the binary.
SAME_ECCENTRICITY = 0.05
# ω of a circular orbit, which draws the same for any value.
CIRCULAR_OMEGA = 90.0
# G M☉ / c³ in s, and the AU in light-seconds.
SOLAR_MASS_SECONDS = 4.925490947641267e-6
AU_LIGHT_SECONDS = 499.00478383615643
SECONDS_PER_DAY = 86_400.0
DAYS_PER_YEAR = 365.25
# M☉: the pulsar of a timing orbit with no mass, the mean of the
# double-neutron-star masses (Thorsett & Chakrabarty 1999, ApJ 512, 288).
# The orbit then names ASSUMED_MASSES in `assumed`.
ASSUMED_PULSAR_MASS = 1.35
ASSUMED_MASSES = "masses"
ECLIPSE_EVENTS = frozenset({binaries.PRIMARY_ECLIPSE, binaries.CONJUNCTION, TRANSIT})
# The columns of a Gaia orbit that `gaia_elements` reads.
GAIA_ELEMENTS = (
    "solution_id",
    "nss_solution_type",
    "period",
    "t_periastron",
    "eccentricity",
    "arg_periastron",
    "esinw",
    "ecosw",
    "inclination",
    "pos_ascending_node",
    "semi_major_axis",
    "parallax_nss",
    "semi_amplitude_primary",
    "semi_amplitude_secondary",
    "m1",
    "m2",
    "fluxratio",
)


class Elements(NamedTuple):
    source: str
    # The row of the source's table, for the order and the report.
    row: int
    # The source's keys of the works that give its values.
    references: tuple[str, ...]
    period: float | None
    a_au: float | None
    a_arcsec: float | None
    eccentricity: float | None
    inclination: float | None
    node: float | None
    node_ascending: bool
    arg_periastron: float | None
    # ω tells which side of the sky plane is near: it comes from velocities,
    # an eclipse or an identified node. An assumed ω is never fixed.
    omega_fixed: bool
    epoch: float | None
    mean_anomaly: float | None
    phase: str | None
    # In the order of the orbit's own primary and secondary.
    k1: float | None = None
    k2: float | None = None
    mass1: float | None = None
    mass2: float | None = None
    # ORB6 grade, 1 best; 0 where the source has none.
    grade: int = 0
    # Values that the row fills itself: an e or ω of a circular orbit.
    assumed: frozenset[str] = frozenset()

    def flipped(self) -> Elements:
        """The same orbit as the first star's about the second."""
        return self._replace(
            arg_periastron=_turn(self.arg_periastron),
            k1=self.k2,
            k2=self.k1,
            mass1=self.mass2,
            mass2=self.mass1,
        )

    def drawn_elements(self) -> int:
        """How many of P, a, e, i, Ω, ω and the epoch it has."""
        return sum(
            value is not None
            for value in (
                self.period,
                self.a_au if self.a_au is not None else self.a_arcsec,
                self.eccentricity,
                self.inclination,
                self.node,
                self.arg_periastron,
                self.epoch,
            )
        )


def _turn(angle: float | None) -> float | None:
    return None if angle is None else (angle + 180.0) % 360.0


def _circular(
    e: float | None, omega: float | None
) -> tuple[float, float | None, frozenset[str]]:
    """e and ω, with those of a circular orbit filled: an e of none is 0, and
    a circular orbit with no ω takes CIRCULAR_OMEGA."""
    assumed = set()
    if e is None:
        e = 0.0
        assumed.add("eccentricity")
    if e == 0 and omega is None:
        omega = CIRCULAR_OMEGA
        assumed.add("arg_periastron")
    return e, omega, frozenset(assumed)


def eclipse_anomaly(omega: float, e: float) -> float:
    """The mean anomaly at the primary eclipse, from the secondary's ω."""
    return mean_anomaly_from_true(IN_FRONT - omega, e)


def _epoch(
    row: dict, omega: float | None, e: float | None
) -> tuple[float | None, float | None, str | None]:
    """The epoch, the mean anomaly then and its phase, from an ORBITS row."""
    if row["mean_longitude"] is not None and row["osculating_epoch"] is not None:
        if row["arg_periastron"] is None:
            return None, None, None
        anomaly = (row["mean_longitude"] - row["arg_periastron"]) % 360.0
        return row["osculating_epoch"], anomaly, OSCULATING
    epoch, event = row["epoch"], row["epoch_event"]
    if epoch is None:
        return None, None, None
    if event == binaries.PERIASTRON:
        return epoch, 0.0, PERIASTRON
    if event in ECLIPSE_EVENTS and omega is not None and e is not None and e < 1:
        return epoch, eclipse_anomaly(omega, e), ECLIPSE
    return None, None, None


def catalogue_elements(row: dict) -> Elements | None:
    """The relative orbit of an ORBITS row, None without a period."""
    if not row["period"]:
        return None
    source = row["source"]
    omega = row["arg_periastron"]
    node, ascending = row["node"], bool(row["node_ascending"])
    a_au, a_arcsec = row["semi_major_axis_au"], row["semi_major_axis"]
    fixed = False
    grade = 0
    if source == LITERATURE:
        if row["arg_periastron_of"] != binaries.SECONDARY:
            omega = _turn(omega)
        fixed = True
    elif source == MSC:
        if VISUAL_ORBIT not in (row["known"] or ()):
            omega, fixed = _turn(omega), True
        if row["k1"] is not None and node is not None:
            # Velocities tell which node is ascending.
            ascending = fixed = True
    elif source == ORB6:
        grade = int(row["grade"]) if row["grade"] else 0
        fixed = ascending
        if grade == orb6.ASTROMETRIC_GRADE:
            # The photocentre's, with no flux ratio to give the secondary's.
            omega, a_arcsec, fixed = None, None, False
    elif source == SBX:
        omega, fixed = _turn(omega), True
    elif source == OEC:
        if node is None:
            omega = _turn(omega)
        fixed = node is None or ascending
    # An ω that `_circular` fills is no evidence of the near side.
    fixed = fixed and omega is not None
    e, omega, assumed = _circular(row["eccentricity"], omega)
    epoch, anomaly, phase = _epoch(row, omega, e)
    return Elements(
        source=source,
        row=row["row"],
        references=tuple(filter(None, [row["reference"]])),
        period=row["period"],
        a_au=a_au,
        a_arcsec=a_arcsec,
        eccentricity=e,
        inclination=row["inclination"],
        node=None if node is None else node % 360.0,
        node_ascending=ascending and node is not None,
        arg_periastron=omega,
        omega_fixed=fixed,
        epoch=epoch,
        mean_anomaly=anomaly,
        phase=phase,
        k1=row["k1"],
        k2=row["k2"],
        grade=grade,
        assumed=assumed,
    )


def campbell(row: dict) -> tuple[float, float, float, float, bool] | None:
    """a0, i, Ω and ω of a Gaia astrometric orbit row, and whether Ω is the
    ascending node; None when an element is missing. Without velocities Ω is
    the node in [0°, 180°)."""
    values = (
        row["semi_major_axis"],
        row["inclination"],
        row["pos_ascending_node"],
        row["arg_periastron"],
    )
    if None in values:
        return None
    a0, inclination, node, omega = values
    ascending = row["nss_solution_type"] in ASTRO_SPECTRO
    if not ascending and not 0 <= node % 360 < 180:
        node, omega = node + 180, omega + 180
    return a0, inclination, node % 360, omega % 360, ascending


def gaia_elements(row: dict, at: int) -> Elements | None:
    """The relative orbit of a Gaia orbit row (GAIA_ELEMENTS), None without
    a period. `at` is its row."""
    kind = row["nss_solution_type"]
    if not row["period"]:
        return None
    row = _e_omega(row)
    m1, m2 = row["m1"], row["m2"]
    both = m1 is not None and m2 is not None and m1 + m2 > 0
    t_periastron = row["t_periastron"]
    epoch = None if t_periastron is None else REFERENCE_JD + t_periastron
    item = Elements(
        source=GAIA_ORBITS,
        row=at,
        references=(str(row["solution_id"]),) if row["solution_id"] else (),
        period=row["period"],
        a_au=None,
        a_arcsec=None,
        eccentricity=None,
        inclination=None,
        node=None,
        node_ascending=False,
        arg_periastron=None,
        omega_fixed=False,
        epoch=epoch,
        mean_anomaly=None if epoch is None else 0.0,
        phase=None if epoch is None else PERIASTRON,
        k1=row["semi_amplitude_primary"],
        k2=row["semi_amplitude_secondary"],
        mass1=m1 if both else None,
        mass2=m2 if both else None,
    )
    if kind in ASTROMETRIC:
        elements = campbell(row)
        if elements is None:
            return None
        a0, inclination, node, omega, ascending = elements
        item = item._replace(inclination=inclination, node=node)
        if ascending:
            item = item._replace(
                node_ascending=True, arg_periastron=_turn(omega), omega_fixed=True
            )
        flux = row["fluxratio"]
        if both and flux is not None and kind != VIMO:
            share, light = m2 / (m1 + m2), flux / (1 + flux)
            if share != light and kind not in ASTRO_SPECTRO:
                item = item._replace(
                    arg_periastron=omega if light > share else _turn(omega)
                )
            parallax = row["parallax_nss"]
            if share != light and parallax and parallax > 0:
                item = item._replace(a_au=a0 / abs(share - light) / parallax)
    else:
        omega = row["arg_periastron"]
        item = item._replace(
            arg_periastron=_turn(omega),
            omega_fixed=omega is not None,
            inclination=row["inclination"] if kind in ECLIPSING else None,
        )
    e, omega, assumed = _circular(row["eccentricity"], item.arg_periastron)
    return item._replace(eccentricity=e, arg_periastron=omega, assumed=assumed)


def _e_omega(row: dict) -> dict:
    """`row` with e and ω from esinw and ecosw where they are null. DR4
    eclipsing models fit those."""
    sin, cos = row["esinw"], row["ecosw"]
    if sin is None or cos is None:
        return row
    derived = {
        "eccentricity": math.hypot(sin, cos),
        "arg_periastron": math.degrees(math.atan2(sin, cos)) % 360,
    }
    return row | {name: value for name, value in derived.items() if row[name] is None}


def _timing_epoch(
    pulsar: Pulsar, period: float, e: float, omega: float
) -> float | None:
    """The JD of periastron: T0, else from TASC, when the pulsar is at its
    ascending node, so ω + ν = 0. `omega` is the pulsar's ω."""
    t0, tasc = pulsar.number("T0"), pulsar.number("TASC")
    if t0 is None and tasc is not None:
        t0 = tasc - mean_anomaly_from_true(-omega, e) / 360.0 * period
    return None if t0 is None else frame.J2000 + t0 - MJD_J2000


def timing_elements(pulsar: Pulsar, at: int) -> Elements | None:
    """The orbit of the companion about the pulsar of an ATNF entry, None
    without Pb, A1 (x = a₁ sin i in light-seconds) and the inclination (KIN,
    else SINI).

    The mass function f = (M₂ sin i)³ / M² = 4π² x³ / (T☉ Pb²) gives the total
    mass M from the companion's mass (M2, else the ratio MASS_Q = M₁/M₂), so
    Kepler's third law gives a. With neither, the pulsar has
    ASSUMED_PULSAR_MASS and f gives M₂. The node is unknown: KOM follows
    another convention. ω is from OM, else from EPS1 and EPS2 of ELL1. `at`
    is its row.
    """
    period, x = pulsar.binary_period, pulsar.number("A1")
    kin, sini = pulsar.number("KIN"), pulsar.number("SINI")
    if kin is not None:
        inclination, key = kin, "KIN"
    elif sini is not None and 0 < sini <= 1:
        inclination, key = math.degrees(math.asin(sini)), "SINI"
    else:
        return None
    sin_i = math.sin(math.radians(inclination))
    if not period or not x or sin_i <= 0:
        return None
    seconds = period * SECONDS_PER_DAY
    f = 4 * math.pi**2 * x**3 / (SOLAR_MASS_SECONDS * seconds**2)
    m2, q = pulsar.number("M2"), pulsar.number("MASS_Q")
    masses = frozenset()
    if m2 is not None and m2 > 0:
        total = math.sqrt((m2 * sin_i) ** 3 / f)
    elif q is not None and q > 0:
        m2 = f * (1 + q) ** 2 / sin_i**3
        total = m2 * (1 + q)
    else:
        m2 = companion_mass(f, sin_i, ASSUMED_PULSAR_MASS)
        total, masses = ASSUMED_PULSAR_MASS + m2, frozenset({ASSUMED_MASSES})
    if total <= m2:
        return None
    if (ecc := pulsar.number("ECC")) is not None:
        e, omega = ecc, pulsar.number("OM")
    else:
        eps1, eps2 = pulsar.number("EPS1"), pulsar.number("EPS2")
        e = omega = None
        if eps1 is not None and eps2 is not None:
            e = math.hypot(eps1, eps2)
            omega = math.degrees(math.atan2(eps1, eps2)) % 360 if e else None
    e, secondary, assumed = _circular(e, _turn(omega))
    pulsar_omega = _turn(secondary)
    epoch = (
        None if pulsar_omega is None else _timing_epoch(pulsar, period, e, pulsar_omega)
    )
    years = period / DAYS_PER_YEAR
    return Elements(
        source=ATNF_PSRCAT,
        row=at,
        references=tuple(filter(None, [pulsar.reference(key)])),
        period=period,
        a_au=(total * years * years) ** (1 / 3),
        a_arcsec=None,
        eccentricity=e,
        inclination=inclination,
        node=None,
        node_ascending=False,
        arg_periastron=secondary,
        omega_fixed=omega is not None,
        epoch=epoch,
        mean_anomaly=None if epoch is None else 0.0,
        phase=None if epoch is None else PERIASTRON,
        mass1=total - m2,
        mass2=m2,
        assumed=assumed | masses,
    )


class Typical(NamedTuple):
    """Medians of the measured periods and masses, from papers and catalogues,
    for X-ray binaries that lack one."""

    period: dict[str | None, float]
    donor: dict[str | None, float]
    compact: dict[str, float]


def typical_xray(binaries: Iterable[XrayBinary]) -> Typical:
    """The `Typical` values of `binaries`, from values that no model assumes."""
    periods: dict[str | None, list[float]] = defaultdict(list)
    donors: dict[str | None, list[float]] = defaultdict(list)
    compacts: dict[str, list[float]] = defaultdict(list)
    for binary in binaries:
        facts, kind = binary.facts, binary.facts.get("kind")
        period, donor = facts.get("orbital_period"), facts.get("donor_mass")
        if period and period > 0 and not facts.get("orbital_period_assumed"):
            if kind is not None:
                periods[kind].append(period)
            periods[None].append(period)
        if donor and donor > 0 and not facts.get("donor_mass_assumed"):
            if kind is not None:
                donors[kind].append(donor)
            donors[None].append(donor)
        compact = binary.compact_mass
        if compact and compact > 0 and not binary.mass_from_range:
            compacts[binary.compact.kind].append(compact)

    def medians[K](found: dict[K, list[float]]) -> dict[K, float]:
        return {key: statistics.median(values) for key, values in found.items()}

    return Typical(medians(periods), medians(donors), medians(compacts))


def phase_known(ephemeris: Ephemeris) -> bool:
    """Whether the linear orbit stays within the phase tolerance."""
    epoch, period = ephemeris.epoch, ephemeris.period
    if epoch.upper is None or period.upper is None or period.value <= 0:
        return False
    cycles = abs(PHASE_CHECK - epoch.value) / period.value
    error = math.hypot(epoch.upper, cycles * period.upper)
    error += abs(ephemeris.quadratic) * cycles**2
    return error < PHASE_TOLERANCE * period.value


def xray_elements(binary: XrayBinary, at: int, typical: Typical) -> Elements | None:
    """Model the compact object's orbit in its disk's plane. It cites the
    papers of its period, its masses and its inclination."""
    facts, kind = binary.facts, binary.facts.get("kind")
    e, omega, shape = _circular(facts["eccentricity"], None)
    if omega is None:
        omega, shape = CIRCULAR_OMEGA, shape | {"arg_periastron"}
    paper = EPHEMERIDES.get(binary.key)
    ephemeris = (
        paper
        if paper is not None
        and phase_known(paper)
        and (e == 0 or paper.event == Event.DONOR_IN_FRONT)
        else None
    )
    assumed = set()
    period = facts["orbital_period"]
    if not period or period <= 0:
        period = typical.period.get(kind) or typical.period.get(None)
        if period is None:
            return None
        assumed.add("period")
    elif facts["orbital_period_assumed"]:
        assumed.add("period")
    compact = binary.compact_mass
    works = [facts.get("orbital_period_reference")]
    if binary.mass_from_range:
        assumed.add(ASSUMED_MASSES)
    if compact is None or compact <= 0:
        compact = (
            ASSUMED_PULSAR_MASS
            if binary.compact.kind == NEUTRON_STAR
            else typical.compact.get(binary.compact.kind)
        )
        if compact is None:
            return None
        assumed.add(ASSUMED_MASSES)
    else:
        works.append(facts.get("compact_mass_reference"))
    donor, donor_assumed = donor_mass({**facts, "orbital_period": period})
    if donor is None:
        donor = typical.donor.get(kind) or typical.donor.get(None)
        if donor is None:
            return None
    if donor_assumed:
        assumed.add(ASSUMED_MASSES)
    else:
        works.append(facts.get("donor_mass_reference"))
    inclination, guessed = orbit_inclination(facts)
    node, unoriented = disk_node(facts)
    if guessed:
        assumed.add("inclination")
    else:
        works.append(facts.get("inclination_reference"))
    if unoriented:
        assumed.add("node")
    epoch = anomaly = None
    if ephemeris is not None:
        # The compact object, the secondary, is behind the donor.
        anomaly = eclipse_anomaly((omega + 180.0) % 360.0, e)
        if ephemeris.event == Event.DONOR_RECEDING:
            anomaly = (anomaly + 90.0) % 360.0
        epoch = ephemeris.epoch.value
    return Elements(
        source=binary.source,
        row=at,
        references=tuple(dict.fromkeys(filter(None, works))),
        period=period,
        a_au=None,
        a_arcsec=None,
        eccentricity=e,
        inclination=inclination,
        node=node,
        node_ascending=True,
        arg_periastron=omega,
        omega_fixed=False,
        epoch=epoch,
        mean_anomaly=anomaly,
        phase=None if epoch is None else CONJUNCTION,
        mass1=donor,
        mass2=compact,
        assumed=frozenset(assumed) | shape,
    )


def with_model(
    orbits: Iterable[Elements], model: Elements, binary: XrayBinary
) -> list[Elements]:
    """The usable `orbits`, each at the period of `binary`, then the plane and
    the masses of its X-ray `model`. Empty when no orbit is usable.

    P, e, ω and the epoch are one solution, so a usable orbit measures all four:
    a circular orbit has no ω. Its e is also the one that the binary's catalogue
    measures: with none there, an old eccentric solution of a circular orbit
    would pass. An orbit of the compact object's own velocities is turned round
    (`_of_compact`).
    """
    if "eccentricity" in model.assumed or model.eccentricity is None:
        return []
    found = []
    for item in orbits:
        if (
            not item.eccentricity
            or item.arg_periastron is None
            or item.epoch is None
            or item.assumed & {"eccentricity", "arg_periastron"}
        ):
            continue
        if abs(item.eccentricity - model.eccentricity) > SAME_ECCENTRICITY:
            continue
        found.append(item.flipped() if _of_compact(item, model) else item)
    if not found:
        return []
    # The model's references name the works of its period too.
    period_work = binary.facts.get("orbital_period_reference")
    others = {
        binary.facts.get(f"{name}_reference")
        for name in ("compact_mass", "donor_mass", "inclination")
    }
    plane = model._replace(
        period=None,
        eccentricity=None,
        arg_periastron=None,
        epoch=None,
        mean_anomaly=None,
        phase=None,
        references=tuple(
            work for work in model.references if work != period_work or work in others
        ),
        assumed=model.assumed - {"period", "eccentricity", "arg_periastron"},
    )
    return [*found, plane]


def _of_compact(item: Elements, model: Elements) -> bool:
    """Whether the first star of a velocity orbit is the compact object, the
    second star of `model`: K1 is nearer to the speed that the model's masses
    and plane give the compact object than to the donor's."""
    m1, m2, inclination = model.mass1, model.mass2, model.inclination
    if not item.k1 or not item.period or not m1 or not m2 or inclination is None:
        return False
    if item.k2:
        speed = item.k1 + item.k2
    else:
        years = item.period / DAYS_PER_YEAR
        a = ((m1 + m2) * years * years) ** (1 / 3)
        e = item.eccentricity or 0.0
        speed = 2 * math.pi * a / years * KMS
        speed *= math.sin(math.radians(inclination)) / math.sqrt(1 - e * e)
    if speed <= 0:
        return False
    donor, compact = (speed * m / (m1 + m2) for m in (m2, m1))
    return abs(math.log(item.k1 / compact)) < abs(math.log(item.k1 / donor))


def companion_mass(f: float, sin_i: float, mass1: float) -> float:
    """M₂ (M☉) of the mass function f = (M₂ sin i)³ / (M₁ + M₂)²: the one
    positive root of sin³i M₂³ − f M₂² − 2 f M₁ M₂ − f M₁² = 0."""
    low, high = 0.0, 1.0
    while _excess(high, f, sin_i, mass1) < 0:
        high *= 2
    for _ in range(100):
        middle = (low + high) / 2
        if _excess(middle, f, sin_i, mass1) < 0:
            low = middle
        else:
            high = middle
    return (low + high) / 2


def _excess(m2: float, f: float, sin_i: float, mass1: float) -> float:
    return (m2 * sin_i) ** 3 - f * (mass1 + m2) ** 2
