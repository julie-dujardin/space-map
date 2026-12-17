"""The mass, the radius and the surface temperature of the pulsars' neutron
stars, on the ATNF and McGill rows of the pulsar passes (`tables.PULSAR_TIMING`).

A row of Freire's masses, of the Ioffe table or of NICER reaches a pulsar by
name: an ATNF J or B name, a McGill name, or the J name that a precise
designation gives (`name_keys`). A name that reaches two pulsars, or a pulsar
whose period disagrees, reaches none. A row that reaches no pulsar is counted
and named in the log, and mints nothing.

Mass: Freire's pulsar mass, else the NICER paper's (`constants.stars.nicer`).
The second pulsar of a double neutron star in ATNF (J0737-3039B) takes the
companion mass of its row. Radius: the NICER paper's.

Surface temperature, T∞ in K (1 eV is EV_KELVIN):
1. `measured`: a whole-surface fit of the Ioffe table. The sections of upper
   limits and of small hot spots are left out. The value is the mid value,
   else the middle of min and max in log: a range, or the coldest and the
   hottest of two components.
2. `measured`: McGill's blackbody kT of a magnetar. A blackbody of a hot part
   of the surface is hotter than the surface as a whole.
3. `age`: for a normal pulsar, not a millisecond pulsar (P under MILLISECOND),
   not a magnetar or its ATNF twin, B no more than MAX_FIELD, with a
   characteristic age t_c from AGE_RANGE. A CCO has t_c over 10⁸ yr, so it is
   out of the range. The estimate is a fit of log T∞ to log t_c over the
   Ioffe table's ordinary pulsars in the same range (`AgeFit`), at each
   ingest. On the table of 2026-12-03, 19 pulsars give log T∞ = 6.065 -
   0.0437 log t_c with an rms of 0.178 dex. So T∞ goes from 8.6·10⁵ K at
   10³ yr to 6.4·10⁵ K at 10⁶ yr, and the 1σ bounds are a factor of 1.5.
   t_c can be a few times the true age, and the envelope, the mass and the
   field spread the cooling curves, so the fit gives a typical value for the
   age, not this star's.
Else the row has none.
"""

import logging
import math
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

import numpy as np

from space_map_data.constants.stars import nicer
from space_map_data.constants.stars.binaries import Value
from space_map_data.extrasolar.pulsars.catalogues import (
    HOT_SPOTS,
    ORDINARY,
    UPPER_LIMITS,
    Bounded,
    Cooling,
    Magnetar,
    SystemMasses,
)
from space_map_data.extrasolar.sources.literature import LITERATURE
from space_map_data.extrasolar.tables import (
    ATNF_PSRCAT,
    FREIRE_NS_MASSES,
    IOFFE_COOLING,
    MCGILL_MAGNETARS,
)

logger = logging.getLogger(__name__)

# K per eV of kT.
EV_KELVIN = 11604.518
MILLISECOND = 0.03
# G.
MAX_FIELD = 1e13
# yr: over this range t_c tells the age to about a factor of 2.
AGE_RANGE = (1e3, 1e6)
MEASURED, AGE = "measured", "age"
# Agreement of two periods of one pulsar. Ioffe gives Calvera 0.0592 s, ATNF
# 0.0582 s.
PERIOD_TOLERANCE = 0.05
# The kind of a double neutron star in Freire's table.
DOUBLE_NEUTRON_STAR = "DNS"
# The names in the log: at most this many per kind.
EXAMPLES = 20

_PULSAR_NAME = re.compile(r"[JB]\d{4}[+-]\d{2,4}[A-Za-z]*")
# hhmmss.s±ddmmss or hhmm.m±ddmm after a J.
_DESIGNATION = re.compile(
    r"\bJ(?P<h>\d{2})(?P<m>\d{2})(?:(?P<s>\d{2}(?:\.\d*)?)|(?P<tenths>\.\d))?"
    r"(?P<sign>[+-])(?P<d>\d{2})(?P<dm>\d{2})"
)
_NEARBY = re.compile(
    r"J(?P<ra>\d{4})(?P<sign>[+-])(?P<d>\d{2})(?P<m>\d{2})(?P<suffix>[A-Za-z]*)"
)
# ATNF's suffix of a pulsar known by its beam position.
BEAM_SUFFIX = "_P"
# The ATNF name of a CCO that the Ioffe table names by its 1E (B1950) name.
ALIASES = {"1E 1207.4-5209": "J1210-5226"}


def nearby_names(name: str) -> list[str]:
    """The J names one arcmin north and south of a J name: a newer position
    can move a pulsar's name (J1910-5958A is now J1910-5959A)."""
    found = _NEARBY.fullmatch(name.strip().removeprefix("PSR ").strip())
    if found is None:
        return []
    sign = -1 if found["sign"] == "-" else 1
    arcmin = sign * (60 * int(found["d"]) + int(found["m"]))
    names = []
    for step in (-1, 1):
        moved = arcmin + step
        degrees, minutes = divmod(abs(moved), 60)
        sign_text = "-" if moved < 0 or (moved == 0 and sign < 0) else "+"
        names.append(
            f"J{found['ra']}{sign_text}{degrees:02d}{minutes:02d}{found['suffix']}"
        )
    return names


def name_keys(name: str) -> list[str]:
    """The names under which a pulsar of another catalogue can be listed:
    the name itself without "PSR ", its alias, and the ATNF J names that a
    designation gives. A J name truncates the RA to minutes and the
    declination to arcmin; a designation in tenths of a minute (RX
    J0822.0-4300) is rounded, so it gives the two minutes around it."""
    name = name.strip().removeprefix("PSR ").strip()
    keys = [name]
    if name in ALIASES:
        keys.append(ALIASES[name])
    if _PULSAR_NAME.fullmatch(name):
        return keys
    found = _DESIGNATION.search(name)
    if found is None:
        return keys
    hours, minutes = found["h"], int(found["m"])
    tenths = found["tenths"]
    spread = (0.0,) if tenths is None else (-0.05, 0.05)
    exact = minutes + (float(tenths) if tenths else 0.0)
    declination = f"{found['sign']}{found['d']}{found['dm']}"
    for offset in spread:
        at = math.floor(round(exact + offset, 6))
        key = f"J{hours}{at:02d}{declination}"
        if key not in keys:
            keys.append(key)
    return keys


def _bounds(name: str, value: float, lower: float, upper: float) -> dict:
    return {name: value, f"{name}_lower": lower, f"{name}_upper": upper}


def _reference(source: str, reference: str | None) -> dict[str, str | None]:
    return {"source": source, "reference": reference}


def _value(name: str, value: Bounded, source: str, reference: str | None) -> dict:
    return {
        **_bounds(
            name, value.value, value.value - value.minus, value.value + value.plus
        ),
        f"{name}_reference": _reference(source, reference),
    }


def _temperature(
    kelvin: tuple[float, float, float], basis: str, source: str, reference: str | None
) -> dict:
    return {
        **_bounds("surface_temperature", *kelvin),
        "surface_temperature_basis": basis,
        "surface_temperature_reference": _reference(source, reference),
    }


def _paper_value(name: str, value: Value, reference: str) -> dict:
    plus = value.upper or 0.0
    minus = plus if value.lower is None else value.lower
    return _value(name, Bounded(value.value, plus, minus), LITERATURE.name, reference)


@dataclass(frozen=True)
class AgeFit:
    """log10 T∞ (K) = intercept + slope · log10 t_c (yr), with the rms of
    its residuals in dex over `count` stars."""

    intercept: float
    slope: float
    spread: float
    count: int

    def temperature(self, age: float) -> tuple[float, float, float]:
        """T∞ in K at a characteristic age, with its 1σ bounds."""
        log = self.intercept + self.slope * math.log10(age)
        return 10**log, 10 ** (log - self.spread), 10 ** (log + self.spread)


def cooling_temperature(row: Cooling) -> tuple[float, float, float] | None:
    """T∞ in K with its bounds, None for no whole-surface fit."""
    if row.section in (UPPER_LIMITS, HOT_SPOTS):
        return None
    low, mid, high = row.t_min, row.t_mid, row.t_max
    if mid is None and low is not None and high is not None:
        mid = math.sqrt(low * high)
    if mid is None:
        return None
    low = mid if low is None else low
    high = mid if high is None else high
    return mid * EV_KELVIN, low * EV_KELVIN, high * EV_KELVIN


def age_in_range(age: float | None) -> float | None:
    """The characteristic age when it is in AGE_RANGE, else None."""
    return age if age is not None and AGE_RANGE[0] <= age <= AGE_RANGE[1] else None


def fit_age(rows: Iterable[Cooling]) -> AgeFit:
    """The fit of log T∞ to log t_c over the ordinary pulsars of the Ioffe
    table with a whole-surface fit, t_c in AGE_RANGE and B up to MAX_FIELD."""
    ages, temperatures = [], []
    for row in rows:
        found = cooling_temperature(row)
        age = age_in_range(row.age)
        if (
            found is None
            or age is None
            or row.section != ORDINARY
            or (row.b_surface is not None and row.b_surface > MAX_FIELD)
        ):
            continue
        ages.append(math.log10(age))
        temperatures.append(math.log10(found[0]))
    if len(ages) < 3:
        raise ValueError(f"the age fit needs 3 pulsars, {len(ages)} given")
    x, y = np.array(ages), np.array(temperatures)
    slope, intercept = np.polyfit(x, y, 1)
    residuals = y - (intercept + slope * x)
    spread = math.sqrt(float(residuals @ residuals) / (len(x) - 2))
    return AgeFit(float(intercept), float(slope), spread, len(x))


class NameIndex:
    """The ATNF and McGill rows by their names (`name_keys`)."""

    def __init__(self, rows: Sequence[tuple[Iterable[str], int, float | None]]):
        # Each row: its names, its place, its period in s.
        self.at: dict[str, set[int]] = defaultdict(set)
        self.period: dict[int, float | None] = {}
        for names, at, period in rows:
            self.period[at] = period
            for name in names:
                if name:
                    self.at[name.strip().removeprefix("PSR ").strip()].add(at)

    def _agrees(self, at: int, period: float | None) -> bool:
        own = self.period.get(at)
        if period is None or own is None:
            return True
        return abs(own - period) <= PERIOD_TOLERANCE * own

    def find(self, name: str, period: float | None = None) -> int | str:
        """The place of the one row of `name` that agrees with `period`,
        else why there is none: `no name`, `two pulsars`, or `period`. With
        no such row of the name, the row of its beam position (`_P`), then,
        with a period, the one row of a `nearby_names` name of that period."""
        own = name.strip().removeprefix("PSR ").strip()
        tiers = [name_keys(name), [own + BEAM_SUFFIX]]
        if period is not None:
            tiers.append(nearby_names(name))
        why = "no name"
        for keys in tiers:
            named = {at for key in keys for at in self.at.get(key, ())}
            found = {at for at in named if self._agrees(at, period)}
            if len(found) == 1:
                return found.pop()
            if found:
                return "two pulsars"
            if named:
                why = "period"
        return why


def _log_missed(source: str, missed: dict[str, list[str]], counts: Counter) -> None:
    for why, names in sorted(missed.items()):
        counts[f"{source}: no pulsar ({why})"] = len(names)
        logger.info(
            "%s: %d rows reach no pulsar (%s): %s",
            source,
            len(names),
            why,
            ", ".join(names[:EXAMPLES]),
        )


@dataclass(frozen=True)
class Row:
    """What `neutron_star_values` reads of a pulsar row."""

    source: str
    names: tuple[str, ...]
    magnetar: bool
    period: float | None
    age: float | None
    b_surface: float | None
    # The McGill row of a magnetar: its kT.
    magnetar_values: Magnetar | None = None


def neutron_star_values(
    rows: Sequence[Row],
    masses: Sequence[SystemMasses],
    cooling: Sequence[Cooling],
    twins: frozenset[int],
    counts: Counter,
) -> list[dict]:
    """The Pulsar timing columns of the mass, the radius and the surface
    temperature of each row. `twins` are the places of the ATNF twins of
    McGill magnetars."""
    found: list[dict] = [{} for _ in rows]
    atnf = NameIndex(
        [
            (r.names, at, r.period)
            for at, r in enumerate(rows)
            if r.source == ATNF_PSRCAT
        ]
    )
    every = NameIndex([(r.names, at, r.period) for at, r in enumerate(rows)])

    missed: dict[str, list[str]] = defaultdict(list)
    for item in masses:
        at = atnf.find(item.name, item.period)
        if isinstance(at, str):
            missed[at].append(item.name)
            continue
        found[at].update(_value("mass", item.mass, FREIRE_NS_MASSES, None))
        counts["mass: freire"] += 1
        if item.kind == DOUBLE_NEUTRON_STAR and item.companion is not None:
            second = item.name[:-1] + "B" if item.name.endswith("A") else None
            other = None if second is None else atnf.find(second, None)
            if isinstance(other, int):
                found[other].update(
                    _value("mass", item.companion, FREIRE_NS_MASSES, None)
                )
                counts["mass: freire, the second pulsar"] += 1
    _log_missed(FREIRE_NS_MASSES, missed, counts)

    missed = defaultdict(list)
    for name, item in nicer.MEASUREMENTS.items():
        at = atnf.find(name)
        if isinstance(at, str):
            missed[at].append(name)
            continue
        found[at].update(_paper_value("radius", item.radius, item.reference))
        counts["radius: nicer"] += 1
        if "mass" not in found[at]:
            found[at].update(_paper_value("mass", item.mass, item.reference))
            counts["mass: nicer"] += 1
    _log_missed("nicer", missed, counts)

    missed = defaultdict(list)
    for item in cooling:
        temperature = cooling_temperature(item)
        if temperature is None:
            counts[f"ioffe: {item.section}, left out"] += 1
            continue
        at = every.find(item.name, item.period)
        if isinstance(at, str):
            missed[at].append(item.name)
            continue
        reference = ", ".join(item.references) or None
        found[at].update(_temperature(temperature, MEASURED, IOFFE_COOLING, reference))
        counts[f"temperature: ioffe, {item.section}"] += 1
    _log_missed(IOFFE_COOLING, missed, counts)

    fit = fit_age(cooling)
    logger.info(
        "age fit: log T = %.3f %+.4f log t_c, rms %.3f dex over %d pulsars",
        fit.intercept,
        fit.slope,
        fit.spread,
        fit.count,
    )
    for at, row in enumerate(rows):
        if "surface_temperature" in found[at]:
            continue
        magnetar = row.magnetar_values
        if magnetar is not None and magnetar.kt is not None:
            kt, unit = magnetar.kt, 1e3 * EV_KELVIN
            kelvin = (
                unit * kt,
                unit * (kt - (magnetar.kt_minus or 0.0)),
                unit * (kt + (magnetar.kt_plus or 0.0)),
            )
            found[at].update(
                _temperature(kelvin, MEASURED, MCGILL_MAGNETARS, magnetar.kt_reference)
            )
            counts["temperature: mcgill"] += 1
        elif (
            row.source == ATNF_PSRCAT
            and not row.magnetar
            and at not in twins
            and row.period is not None
            and row.period >= MILLISECOND
            and row.b_surface is not None
            and row.b_surface <= MAX_FIELD
            and (age := age_in_range(row.age)) is not None
        ):
            found[at].update(
                _temperature(fit.temperature(age), AGE, IOFFE_COOLING, None)
            )
            counts["temperature: age"] += 1
    return found
