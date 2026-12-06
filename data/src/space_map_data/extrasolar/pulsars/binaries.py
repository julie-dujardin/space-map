"""The ATNF binary pulsars that the star systems hold.

A binary pulsar is resolved when ATNF gives the kind of its companion
(BINCOMP) with certainty, and all its codes agree: a helium (He) or a
carbon-oxygen (CO) white dwarf, a neutron star (NS) or a main-sequence star
(MS). Its point, the object that its ATNF row is, then holds the pulsar and
its companion (`systems.drawn.Drawer.match_pulsars`). When that row claims a
SIMBAD or Gaia star, such as the optical companion, the point is that star.
The timing gives the pair its period, its eccentricity and the companion's
mass (M2). Where it also gives the inclination, the pair has the timing orbit
(`systems.elements.timing_elements`), which draws; with no mass, its masses
are assumed. The others have no orbit: no inclination is assumed.

These stay a `binary pulsar` point with nothing inside:
- an ultra-light companion (UL), which can be a planet;
- a member of a triple (HeT, ULT);
- an uncertain code (`He(?)`), codes that disagree, or no code;
- a pulsar of an X-ray binary (`sources.xray_binaries`): a shared name, or
  a position within XRB_RADIUS. That binary's pair holds the pulsar as its
  compact object.
"""

import logging
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass

import numpy as np
import pyarrow as pa

from space_map_data.constants.stars.white_dwarfs import WHITE_DWARF
from space_map_data.extrasolar import sky
from space_map_data.extrasolar.pulsars.ingest import ATNF, BINARY_PULSAR, Record
from space_map_data.extrasolar.sources.xray_binaries import (
    NEUTRON_STAR,
    STAR,
    XrayBinary,
    name_key,
)
from space_map_data.extrasolar.systems.elements import Elements, timing_elements
from space_map_data.extrasolar.systems.pairs import PAIRS
from space_map_data.extrasolar.tables import ATNF_PSRCAT

logger = logging.getLogger(__name__)

# The Metadata class of a companion, by its ATNF BINCOMP code.
COMPANIONS = {
    "He": WHITE_DWARF,
    "CO": WHITE_DWARF,
    "NS": NEUTRON_STAR,
    "MS": STAR,
}
# The `known` word of a companion.
TIMING = "pulsar timing"
# The catalogue id of an ATNF row: its J name.
ATNF_ID = (ATNF.catalogue, ATNF.release)
# Arcsec: a binary pulsar this close to an X-ray binary is that binary.
# Fortin's binaries in globular clusters lie 1.4″ and more from the pulsars
# there that they are not.
XRB_RADIUS = 1.0
_REFERENCE = re.compile(r"\[[^\]]*\]")


@dataclass(frozen=True)
class BinaryPulsar:
    # The ATNF J name, which the ATNF row claims.
    psrj: str
    name: str
    # The Metadata class of the companion (COMPANIONS).
    companion: str
    # d, and solar masses.
    period: float | None
    eccentricity: float | None
    companion_mass: float | None
    # The timing orbit, None without an inclination or a mass.
    elements: Elements | None = None


def companion_class(text: str | None) -> str | None:
    """The class of the companion of a BINCOMP value, None when it is not
    certain or the codes disagree."""
    if not text:
        return None
    codes = {code.strip() for code in _REFERENCE.sub("", text).split(",")}
    codes.discard("")
    if len(codes) != 1:
        return None
    return COMPANIONS.get(codes.pop())


def _number(record: Record, name: str) -> float | None:
    value = record.columns.get(name)
    return float(value) if isinstance(value, int | float) else None


def _in_xray_binary(
    record: Record, names: set[str], ra: np.ndarray, dec: np.ndarray
) -> bool:
    own = {name_key(record.name), name_key(f"PSR {record.catalogue_id}")}
    if own & names:
        return True
    at_ra, at_dec = _number(record, "ra"), _number(record, "dec")
    if at_ra is None or at_dec is None or not ra.size:
        return False
    apart = sky.separation(at_ra, at_dec, ra, dec)
    return bool((apart <= XRB_RADIUS).any())


def binary_pulsars(
    records: Iterable[Record], xray: Iterable[XrayBinary]
) -> list[BinaryPulsar]:
    """The resolved binary pulsars of the ATNF `records`, but those that are
    one of the X-ray binaries `xray`."""
    xray = list(xray)
    names = {name_key(name) for item in xray for name in (item.main_id, item.name)}
    ra = np.array([item.ra for item in xray], np.float64)
    dec = np.array([item.dec for item in xray], np.float64)
    counts: Counter = Counter()
    found = []
    for record in records:
        if record.source is not ATNF or record.cls != BINARY_PULSAR:
            continue
        text = record.columns.get("companion_type")
        companion = companion_class(text if isinstance(text, str) else None)
        if companion is None:
            counts["unresolved: no certain companion"] += 1
            continue
        if _in_xray_binary(record, names, ra, dec):
            counts["in a Fortin X-ray binary"] += 1
            continue
        counts[f"resolved, with a {companion}"] += 1
        elements = (
            None if record.entry is None else timing_elements(record.entry, len(found))
        )
        counts[f"resolved, {'with' if elements else 'without'} a timing orbit"] += 1
        found.append(
            BinaryPulsar(
                record.catalogue_id,
                record.name,
                companion,
                _number(record, "binary_period"),
                _number(record, "eccentricity"),
                _number(record, "companion_mass"),
                elements,
            )
        )
    for name, value in sorted(counts.items()):
        logger.info("binary pulsars: %s: %d", name, value)
    return found


def pulsar_pairs(items: list[BinaryPulsar]) -> pa.Table:
    """PAIRS rows of `items`, the pulsar first, on the point of its ATNF row
    (`systems.prepare.point_keys`)."""
    n = len(items)
    table = pa.table(
        {
            "source": pa.array([ATNF_PSRCAT] * n, pa.string()),
            "system": pa.array([item.psrj for item in items], pa.string()),
            "key1": pa.array(np.zeros(n, np.int64)),
            "key2": pa.array(np.zeros(n, np.int64)),
            "point": pa.array(np.ones(n, bool)),
            "mass2": pa.array([item.companion_mass for item in items], pa.float32()),
            "period": pa.array([item.period for item in items], pa.float64()),
            "eccentricity": pa.array(
                [item.eccentricity for item in items], pa.float32()
            ),
            "known": pa.array([TIMING] * n, pa.string()),
        }
    )
    columns = {
        name: table[name] if name in table.column_names else pa.nulls(n, kind)
        for name, kind in zip(PAIRS.names, PAIRS.types)
    }
    return pa.table(columns, schema=PAIRS)
